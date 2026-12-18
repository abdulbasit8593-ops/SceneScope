/// <reference types="vite/client" />
/// <reference types="mdui/jsx.en.d.ts" />
import type React from 'react';

type El = React.DetailedHTMLProps<React.HTMLAttributes<HTMLElement>, HTMLElement> & { slot?: string };

declare module 'react' {
  interface CSSProperties {
    // CSS custom properties (design tokens) in style={{ '--x': ... }}
    [key: `--${string}`]: string | number | undefined;
  }
}

declare global {
  namespace React {
    namespace JSX {
      interface IntrinsicElements {
        // @mdui/icons ships icon elements without React typings
        [icon: `mdui-icon-${string}`]: El;
        'm3-loading-indicator': El & { variant?: 'standard' | 'contained'; shape?: 'circle' | 'square' };
      }
    }
  }
}
