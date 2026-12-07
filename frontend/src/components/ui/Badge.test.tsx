// @vitest-environment jsdom
/** Status is never colour alone: tone icons are distinct shapes, and the text carries the meaning. */
import { cleanup, render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { RoleBadge } from '../auth/RoleBadge'
import { Badge, type BadgeTone } from './Badge'

afterEach(cleanup)

const TONES: BadgeTone[] = ['neutral', 'info', 'success', 'warning', 'danger']

function iconMarkup(tone: BadgeTone): string {
  const { container } = render(
    <Badge tone={tone} icon>
      Label
    </Badge>,
  )
  const svg = container.querySelector('svg')
  if (!svg) throw new Error(`no icon for ${tone}`)
  const markup = svg.innerHTML
  cleanup()
  return markup
}

describe('Badge', () => {
  it('gives every status tone a different icon shape', () => {
    const shapes = TONES.map(iconMarkup)
    expect(new Set(shapes).size).toBe(TONES.length)
  })

  it('hides the icon from assistive technology and keeps the text label', () => {
    const { container } = render(
      <Badge tone="danger" icon>
        Failed
      </Badge>,
    )
    expect(container.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true')
    expect(container.textContent).toBe('Failed')
  })

  it('shows no icon unless asked, and the named icon instead of the tone icon when given one', () => {
    const { container } = render(
      <>
        <Badge tone="success">Plain</Badge>
        <Badge tone="success" icon>
          Default
        </Badge>
        <Badge tone="success" icon="shield">
          Named
        </Badge>
      </>,
    )
    const [plain, byTone, named] = Array.from(container.children)
    expect(plain.querySelector('svg')).toBeNull()
    expect(named.querySelector('svg')?.innerHTML).toBeTruthy()
    expect(named.querySelector('svg')?.innerHTML).not.toBe(byTone.querySelector('svg')?.innerHTML)
  })
})

describe('RoleBadge', () => {
  it.each([
    ['admin', 'Role: Administrator'],
    ['clinician', 'Role: Clinician'],
    ['scheduler', 'Role: Scheduler'],
    ['viewer', 'Role: Viewer'],
  ])('names the %s role in words', (role, text) => {
    const { container } = render(<RoleBadge role={role} />)
    expect(container.textContent).toBe(text)
  })

  it('marks an unrecognised role as a warning instead of presenting it as valid', () => {
    const { container } = render(<RoleBadge role="superuser" />)
    expect(container.textContent).toBe('Unrecognised role: superuser')
    expect(container.firstElementChild?.className).toContain('bg-warning-bg')
  })

  it('renders role text as text, not markup', () => {
    const { container } = render(<RoleBadge role={'<img src=x onerror=alert(1)>'} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.textContent).toContain('<img src=x onerror=alert(1)>')
  })
})
