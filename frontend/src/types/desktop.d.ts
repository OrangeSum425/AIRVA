export interface WorkbenchDesktopBridge {
  isDesktop: boolean;
  platform: string;
  getInfo: () => Promise<{
    isDesktop: boolean;
    platform: string;
    electronVersion: string;
    appVersion: string;
    apiBaseUrl: string;
    sessionToken: string;
  }>;
  setTheme: (theme: 'light' | 'dark') => Promise<{ ok: boolean; theme: string }>;
  copyText: (text: string) => Promise<{ ok: boolean }>;
  saveRevisionImage: (
    revisionId: string,
    suggestedName?: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string; bytes?: number; detail?: string }>;
  saveExportFile: (
    filename: string,
    content: string
  ) => Promise<{ ok: boolean; canceled?: boolean; filePath?: string }>;
  openExportsDir: () => Promise<{ ok: boolean; path: string }>;
  onMenuCommand: (handler: (command: string) => void) => () => void;
}

declare global {
  interface Window {
    workbenchDesktop?: WorkbenchDesktopBridge;
  }
}
