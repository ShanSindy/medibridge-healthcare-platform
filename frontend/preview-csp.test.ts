import { describe, expect, it } from 'vitest'
import { previewContentSecurityPolicy } from './preview-csp.ts'

function directives(policy: string): Map<string, string> {
  return new Map(policy.split('; ').map((part) => [part.split(' ')[0], part.slice(part.indexOf(' ') + 1)]))
}

describe('previewContentSecurityPolicy', () => {
  it('allows only same-origin scripts, styles and connections when the API is proxied', () => {
    const policy = directives(previewContentSecurityPolicy('/api'))
    expect(policy.get('default-src')).toBe("'self'")
    expect(policy.get('script-src')).toBe("'self'")
    expect(policy.get('style-src')).toBe("'self'")
    expect(policy.get('connect-src')).toBe("'self'")
    expect(policy.get('object-src')).toBe("'none'")
    expect(policy.get('frame-ancestors')).toBe("'none'")
    expect(previewContentSecurityPolicy('/api')).not.toMatch(/unsafe-(inline|eval)|\*/)
  })

  it('adds only the origin of an absolute API base URL', () => {
    const policy = directives(previewContentSecurityPolicy('http://localhost:8000/v1/'))
    expect(policy.get('connect-src')).toBe("'self' http://localhost:8000")
  })

  it.each([undefined, '', 'javascript:alert(1)', 'ftp://example.org', 'http://'])(
    'ignores an unusable API base URL (%s)',
    (value) => {
      expect(directives(previewContentSecurityPolicy(value)).get('connect-src')).toBe("'self'")
    },
  )
})
