import { useMemo } from 'react';
import katex from 'katex';

interface MathFormulaProps {
  tex: string;
  displayMode?: boolean;
  className?: string;
}

export function MathFormula({ tex, displayMode = true, className = '' }: MathFormulaProps) {
  const html = useMemo(() => {
    if (!tex.trim()) return '';
    try {
      return katex.renderToString(tex, {
        displayMode,
        throwOnError: false,
        strict: 'ignore',
        trust: false, // XSS-safe: disallow raw HTML / href macros
      });
    } catch {
      return '';
    }
  }, [tex, displayMode]);

  if (!html) {
    return <code className="mono">{tex}</code>;
  }

  return (
    <span
      className={className}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
