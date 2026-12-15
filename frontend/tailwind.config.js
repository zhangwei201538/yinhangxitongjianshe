/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{vue,ts}'],
  darkMode: [
    'variant',
    [
      '&:where(.dark:not([data-theme="light"]), .dark:not([data-theme="light"]) *)',
      '&:where([data-theme="dark"], [data-theme="dark"] *)',
    ],
  ],
  theme: {
    extend: {
      colors: {
        // Bank Ledger Pro v3.0 · Institutional Bank Cobalt primary scale
        brand: {
          50: '#eef4fb',
          100: '#d7e6f7',
          200: '#b7d4f3',
          300: '#7eb0e4',
          400: '#4b89cc',
          500: '#1b5da6',
          600: '#16528e',
          700: '#123e73',
          800: '#0f335e',
          900: '#0c2749',
          950: '#071a33',
        },
        // Restrained secondary bronze/copper anchor for charts & highlights
        copper: {
          300: '#e6b083',
          400: '#db9c69',
          500: '#d08a52',
          600: '#9a6332',
        },
        // CSS-variable backed semantic theme utilities (auto switch light <-> dark)
        surface: {
          DEFAULT: 'var(--color-surface)',
          raised: 'var(--color-surface-raised)',
          hover: 'var(--color-surface-hover)',
          sunken: 'var(--color-surface-sunken)',
          canvas: 'var(--color-bg)',
          soft: 'var(--color-bg-soft)',
        },
        ink: {
          DEFAULT: 'var(--color-text)',
          strong: 'var(--color-text-strong)',
          muted: 'var(--color-muted)',
          subtle: 'var(--color-subtle)',
          brand: 'var(--color-brand)',
          'brand-ink': 'var(--color-brand-ink)',
        },
        line: {
          DEFAULT: 'var(--color-border)',
          subtle: 'var(--color-border-subtle)',
          strong: 'var(--color-border-strong)',
        },
        status: {
          success: 'var(--color-success)',
          warning: 'var(--color-warning)',
          danger: 'var(--color-danger)',
          info: 'var(--color-info)',
        },
        env: {
          dev: 'var(--color-env-dev-fg)',
          preprod: 'var(--color-env-preprod-fg)',
          prod: 'var(--color-env-prod-fg)',
        },
      },
      fontFamily: {
        sans: [
          'Segoe UI Variable',
          'Segoe UI',
          'PingFang SC',
          'Hiragino Sans GB',
          'Microsoft YaHei',
          '-apple-system',
          'BlinkMacSystemFont',
          'sans-serif',
        ],
        mono: [
          'JetBrains Mono',
          'Cascadia Code',
          'Fira Code',
          'Consolas',
          'Courier New',
          'monospace',
        ],
      },
      borderRadius: {
        control: 'var(--radius-control)',
        card: 'var(--radius-card)',
        overlay: 'var(--radius-overlay)',
      },
      boxShadow: {
        card: 'var(--shadow-card)',
        overlay: 'var(--shadow-overlay)',
        focus: 'var(--focus-ring)',
      },
    },
  },
  plugins: [],
}
