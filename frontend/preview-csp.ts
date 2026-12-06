/**
 * Content-Security-Policy for local `vite preview` checks of the production build.
 *
 * Applied only by `vite preview`; the development server sends no CSP, because Vite's
 * hot module replacement relies on inline scripts and a WebSocket connection. This is
 * not a production policy: the host that serves the built dashboard must send its own
 * CSP and other security headers (see frontend/README.md).
 *
 * The build has no inline scripts or styles, so neither needs 'unsafe-inline'. API
 * requests go to the page's own origin (the `/api` proxy) or, when VITE_API_BASE_URL is
 * an absolute http(s) URL, to that URL's origin only.
 */
export function previewContentSecurityPolicy(apiBaseUrl: string | undefined): string {
  const connect = ["'self'"]
  const apiOrigin = absoluteOrigin(apiBaseUrl)
  if (apiOrigin) connect.push(apiOrigin)

  return [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    `connect-src ${connect.join(' ')}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join('; ')
}

function absoluteOrigin(value: string | undefined): string | null {
  if (!value || !/^https?:\/\//i.test(value.trim())) return null
  try {
    return new URL(value.trim()).origin
  } catch {
    return null
  }
}
