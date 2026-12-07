import type { IconName } from '../components/ui/Icon'
import type { ThemePreference } from './theme'

/** The theme choices, in display order, for Settings → Appearance. */
export const THEME_OPTIONS: Array<{ value: ThemePreference; label: string; hint: string; icon: IconName }> = [
  { value: 'light', label: 'Light', hint: 'Always light', icon: 'sun' },
  { value: 'dark', label: 'Dark', hint: 'Always dark', icon: 'moon' },
  { value: 'system', label: 'System', hint: 'Match this device', icon: 'monitor' },
]
