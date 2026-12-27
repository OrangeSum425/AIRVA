"""FastAPI application factory & loopback-only entry point."""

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
from .seed import seed_synthetic_workspace
from .services.review_engine import ReviewEngine


def create_app(runtime_paths: RuntimePaths | None = None, *, seed: bool = True) -> FastAPI:
    paths = runtime_paths or RuntimePaths()
    paths.ensure_dirs()

    db = Database(paths.db_path)
    snapshots = SnapshotStore(paths.snapshots_dir)
    if seed:
        seed_synthetic_workspace(db, snapshots)

    engine = ReviewEngine(db, snapshots)
    registry = AgentRegistry(db)
    mcp_facade = MCPToolFacade(engine)

    app = FastAPI(
        title="MIRA — Multi-agent Inspection for Research Artifacts (M0)",
        version="0.1.0",
        docs_url="/api/docs",
        redoc_url=None,
    )

    # Expose internals on app.state for tests and introspection
    app.state.paths = paths
    app.state.db = db
    app.state.snapshots = snapshots
    app.state.engine = engine
    app.state.registry = registry
    app.state.mcp_facade = mcp_facade

    # Strict loopback Host / Origin / local session middleware (Section 3)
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

        # Require local session token on all mutating /api requests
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

    app.include_router(build_router(db, engine, registry, mcp_facade, paths))

    # Serve built React frontend cleanly when frontend/dist exists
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


app = create_app()


def main() -> None:
    if HOST not in ALLOWED_BIND_HOSTS:
        raise RuntimeError(f"安全策略限制服务仅允许监听回环地址，禁止绑定 {HOST}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
