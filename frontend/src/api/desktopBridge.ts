/**
 * Unified Desktop Bridge supporting PyWebView (Edge WebView2) native Windows shell.
 * Exposes native OS directory picker, Save As dialogs, clipboard, DWM theme sync, tray notifications & exports folder.
 */

export interface DesktopBridge {
  isDesktop: boolean;
  setTheme: (theme: 'light' | 'dark' | 'system') => Promise<void>;
  copyText: (text: string) => Promise<boolean>;
  pickDirectory: (title?: string) => Promise<{ ok: boolean; canceled?: boolean; path?: string }>;
  saveRevisionImage: (
    revisionId: string,
    suggestedName?: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string; detail?: string }>;
  saveExportFile: (
    filename: string,
    content: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string }>;
  openExportsDir: () => Promise<void>;
  notify: (
    title: string,
    body: string,
    target?: { view?: string; item_id?: string; project_id?: string; task_id?: string; approval_id?: string }
  ) => Promise<void>;
  getInfo: () => Promise<Record<string, unknown>>;
}

interface PyWebViewApi {
  get_info: () => Promise<Record<string, unknown>>;
  set_theme: (theme: string) => Promise<Record<string, unknown>>;
  copy_text: (text: string) => Promise<{ ok: boolean }>;
  pick_directory?: (title?: string) => Promise<{ ok: boolean; canceled?: boolean; path?: string }>;
  save_revision_image: (
    revisionId: string,
    suggestedName?: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string; detail?: string }>;
  save_export_file: (
    filename: string,
    content: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string }>;
  open_exports_dir: () => Promise<Record<string, unknown>>;
  notify?: (title: string, body: string, targetJson?: string) => Promise<Record<string, unknown>>;
}

declare global {
  interface Window {
    pywebview?: {
      api?: PyWebViewApi;
    };
  }
}

export function getDesktopBridge(): DesktopBridge | null {
  const pyApi = window.pywebview?.api;
  if (pyApi) {
    return {
      isDesktop: true,
      async setTheme(theme) {
        await pyApi.set_theme(theme).catch(() => undefined);
      },
      async copyText(text) {
        const res = await pyApi.copy_text(text).catch(() => ({ ok: false }));
        return Boolean(res?.ok);
      },
      async pickDirectory(title = '选择本地科研项目目录') {
        if (pyApi.pick_directory) {
          return pyApi.pick_directory(title);
        }
        return { ok: false, canceled: true };
      },
      async saveRevisionImage(revisionId, suggestedName) {
        return pyApi.save_revision_image(revisionId, suggestedName);
      },
      async saveExportFile(filename, content) {
        return pyApi.save_export_file(filename, content);
      },
      async openExportsDir() {
        await pyApi.open_exports_dir().catch(() => undefined);
      },
      async notify(title, body, target) {
        if (pyApi.notify) {
          await pyApi.notify(title, body, target ? JSON.stringify(target) : '').catch(() => undefined);
        }
      },
      async getInfo() {
        return pyApi.get_info().catch(() => ({}));
      },
    };
  }
  return null;
}
