/**
 * Unified Desktop Bridge supporting both PyWebView (Edge WebView2) and Electron shells.
 * Exposes native OS Save As dialogs, native clipboard, native theme titlebar sync, and exports folder.
 */

export interface DesktopBridge {
  isDesktop: boolean;
  setTheme: (theme: 'light' | 'dark') => Promise<void>;
  copyText: (text: string) => Promise<boolean>;
  saveRevisionImage: (
    revisionId: string,
    suggestedName?: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string; detail?: string }>;
  saveExportFile: (
    filename: string,
    content: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string }>;
  openExportsDir: () => Promise<void>;
}

interface PyWebViewApi {
  get_info: () => Promise<Record<string, unknown>>;
  set_theme: (theme: string) => Promise<Record<string, unknown>>;
  copy_text: (text: string) => Promise<{ ok: boolean }>;
  save_revision_image: (
    revisionId: string,
    suggestedName?: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string; detail?: string }>;
  save_export_file: (
    filename: string,
    content: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string }>;
  open_exports_dir: () => Promise<Record<string, unknown>>;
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
      async saveRevisionImage(revisionId, suggestedName) {
        return pyApi.save_revision_image(revisionId, suggestedName);
      },
      async saveExportFile(filename, content) {
        return pyApi.save_export_file(filename, content);
      },
      async openExportsDir() {
        await pyApi.open_exports_dir().catch(() => undefined);
      },
    };
  }

  const elApi = window.workbenchDesktop;
  if (elApi?.isDesktop) {
    return {
      isDesktop: true,
      async setTheme(theme) {
        await elApi.setTheme(theme).catch(() => undefined);
      },
      async copyText(text) {
        const res = await elApi.copyText(text).catch(() => ({ ok: false }));
        return Boolean(res?.ok);
      },
      saveRevisionImage: (revisionId, suggestedName) =>
        elApi.saveRevisionImage(revisionId, suggestedName),
      saveExportFile: (filename, content) => elApi.saveExportFile(filename, content),
      async openExportsDir() {
        await elApi.openExportsDir().catch(() => undefined);
      },
    };
  }

  return null;
}
