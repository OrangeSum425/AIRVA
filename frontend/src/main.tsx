import React from 'react';
import ReactDOM from 'react-dom/client';
import 'katex/dist/katex.min.css';
import './styles/workbench.css';
import App from './App';
import { I18nProvider } from './i18n';

class RootErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { error: Error | null }
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  render() {
    if (this.state.error) {
      return (
        <div
          style={{
            height: '100vh',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            background: '#141414',
            color: '#F1F0EE',
            padding: 32,
            fontFamily: '"Microsoft YaHei UI", "Segoe UI", sans-serif',
          }}
        >
          <div
            style={{
              maxWidth: 560,
              padding: 24,
              borderRadius: 12,
              background: '#1D1D1D',
              border: '1px solid #5E2C29',
              display: 'flex',
              flexDirection: 'column',
              gap: 10,
            }}
          >
            <strong style={{ fontSize: 16, color: '#F0847D' }}>AIRVA 界面渲染异常</strong>
            <div style={{ fontSize: 13, color: '#B4B3B0' }}>
              已捕获未处理的前端异常，本地数据与后台任务未受损。可尝试刷新界面恢复：
            </div>
            <pre
              style={{
                margin: 0,
                padding: 10,
                borderRadius: 7,
                background: '#141414',
                color: '#F1F0EE',
                fontSize: 12,
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
              }}
            >
              {this.state.error.message}
            </pre>
            <button
              type="button"
              onClick={() => window.location.reload()}
              style={{
                alignSelf: 'flex-start',
                padding: '6px 14px',
                borderRadius: 7,
                border: 'none',
                background: '#F1BC59',
                color: '#141414',
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              重新加载工作台
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <RootErrorBoundary>
      <I18nProvider>
        <App />
      </I18nProvider>
    </RootErrorBoundary>
  </React.StrictMode>
);
