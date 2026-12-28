"""Workspace runtime manager + FastAPI application factory (M0 + Round 2 v0.3.1)."""

from __future__ import annotations

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .adapters.registry import AgentRegistry
from .api.routes import build_router
from .config import (
    ALLOWED_BIND_HOSTS,
    FRONTEND_DIST_DIR,
    HOST,
    LOCAL_SESSION_TOKEN,
    PORT,
    RuntimePaths,
)
from .db import Database
from .mcp.tools import MCPToolFacade
from .security import SnapshotStore, is_valid_loopback_host, is_valid_loopback_origin
from .seed import ensure_agent_profiles, seed_synthetic_workspace
from .services.dispatch_engine import DispatchEngine
from .services.inbox_records import InboxAndRecordsService
from .services.project_service import ProjectService
from .services.review_engine import ReviewEngine


class WorkspaceContext:
    """Holds physically isolated Real vs Demo workspace handles (zero cross-contamination)."""

    def __init__(self, base_paths: RuntimePaths, *, initial_mode: str = "real", seed_initial_demo: bool = False) -> None:
        self.base_paths = base_paths
        self.base_paths.ensure_dirs()
        self._handles: dict[str, dict] = {}
        self.current_mode = "demo" if (initial_mode == "demo" or seed_initial_demo) else "real"
        self._ensure_mode_loaded(self.current_mode, seed_demo=(self.current_mode == "demo"))

    def _ensure_mode_loaded(self, mode: str, *, seed_demo: bool = False) -> dict:
        if mode in self._handles:
            return self._handles[mode]
        paths = self.base_paths.for_mode(mode)
        paths.ensure_dirs()
        db = Database(paths.db_path)
        snapshots = SnapshotStore(paths.snapshots_dir)
        if mode == "demo" and seed_demo:
            seed_synthetic_workspace(db, snapshots)
        else:
            ensure_agent_profiles(db)

        engine = ReviewEngine(db, snapshots)
        registry = AgentRegistry(db)
        mcp_facade = MCPToolFacade(engine)
        projects = ProjectService(db)
        inbox_records = InboxAndRecordsService(db, workspace_mode=mode)
        dispatch = DispatchEngine(db, inbox_records, workspace_mode=mode)

        bundle = {
            "mode": mode,
            "paths": paths,
            "db": db,
            "snapshots": snapshots,
            "engine": engine,
            "registry": registry,
            "mcp_facade": mcp_facade,
            "projects": projects,
            "inbox_records": inbox_records,
            "dispatch": dispatch,
        }
        self._handles[mode] = bundle
        return bundle

    def switch_mode(self, mode: str) -> dict:
        target = "demo" if mode == "demo" else "real"
        self.current_mode = target
        return self._ensure_mode_loaded(target, seed_demo=(target == "demo"))

    @property
    def active(self) -> dict:
        return self._ensure_mode_loaded(self.current_mode, seed_demo=(self.current_mode == "demo"))


def create_app(
    runtime_paths: RuntimePaths | None = None,
    *,
    seed: bool = True,
    initial_mode: str | None = None,
) -> FastAPI:
    paths = runtime_paths or RuntimePaths()
    # Backward compatibility: create_app(seed=True) starts in 'demo' mode for existing M0 tests;
    # create_app(seed=False) or initial_mode='real' starts in clean Real Workspace with ZERO fake projects!
    mode = initial_mode or ("demo" if seed else "real")
    ctx = WorkspaceContext(paths, initial_mode=mode, seed_initial_demo=(mode == "demo" and seed))

    app = FastAPI(
        title="AIRVA — Agents Independently Reproduce & Verify Analyses (v0.2.0)",
        version="0.2.0",
        docs_url="/api/docs",
        redoc_url=None,
    )

    # Expose handles on app.state (both dynamic ctx and active shortcuts for tests/desktop bridge)
    app.state.ctx = ctx
    app.state.paths = ctx.active["paths"]
    app.state.db = ctx.active["db"]
    app.state.snapshots = ctx.active["snapshots"]
    app.state.engine = ctx.active["engine"]
    app.state.registry = ctx.active["registry"]
    app.state.mcp_facade = ctx.active["mcp_facade"]

    @app.middleware("http")
    async def loopback_security_middleware(request: Request, call_next):
        host_hdr = request.headers.get("host")
        if not is_valid_loopback_host(host_hdr):
            return JSONResponse(
                status_code=403,
                content={"ok": False, "detail": f"拒绝非回环 Host 访问: {host_hdr}"},
            )

        origin_hdr = request.headers.get("origin")
        if not is_valid_loopback_origin(origin_hdr):
            return JSONResponse(
                status_code=403,
                content={"ok": False, "detail": f"拒绝跨站 Origin 访问: {origin_hdr}"},
            )

        if request.url.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            header_tok = request.headers.get("x-workbench-session")
            cookie_tok = request.cookies.get("workbench_session")
            if header_tok != LOCAL_SESSION_TOKEN and cookie_tok != LOCAL_SESSION_TOKEN:
                return JSONResponse(
                    status_code=403,
                    content={"ok": False, "detail": "缺少或无效的本地会话令牌 (X-Workbench-Session)"},
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    app.include_router(build_router(ctx, app))

    if FRONTEND_DIST_DIR.exists() and (FRONTEND_DIST_DIR / "index.html").exists():
        assets_dir = FRONTEND_DIST_DIR / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse(status_code=404, content={"detail": "Not found"})
            candidate = FRONTEND_DIST_DIR / full_path
            if full_path and candidate.exists() and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(FRONTEND_DIST_DIR / "index.html"))

    return app


app = create_app(seed=False, initial_mode="real")


def main() -> None:
    if HOST not in ALLOWED_BIND_HOSTS:
        raise RuntimeError(f"安全策略限制服务仅允许监听回环地址，禁止绑定 {HOST}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
