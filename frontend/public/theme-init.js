// MediBridge theme bootstrap. Runs before the first paint so the page never flashes the wrong theme.
// A separate same-origin file (not inline) so the Content-Security-Policy needs no 'unsafe-inline'.
// Mirrors readThemePreference and resolveTheme in src/theme/theme.ts; theme.test.ts checks that they agree.
;(function (window, document) {
  var preference = 'system'
  try {
    var stored = window.localStorage.getItem('medibridge.theme')
    if (stored === 'light' || stored === 'dark' || stored === 'system') preference = stored
  } catch (error) {
    // Storage unavailable: follow the operating system.
  }
  var dark = preference === 'dark'
  if (preference === 'system') {
    try {
      dark = window.matchMedia('(prefers-color-scheme: dark)').matches
    } catch (error) {
      dark = false
    }
  }
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light')
})(window, document)
