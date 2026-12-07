/**
 * Categorical chart colors, assigned in this fixed order and never cycled. Each is a theme token
 * (src/index.css) with a light and a dark value, both at least 3:1 against the card surface.
 * Used as inline style values, which follow the active theme without re-rendering.
 */
export const CHART_COLORS = {
  teal: 'var(--color-chart-1)',
  blue: 'var(--color-chart-2)',
  amber: 'var(--color-chart-3)',
  /** Reserved for failed / rejected counts; always paired with a text label. */
  critical: 'var(--color-chart-critical)',
} as const
