import { describe, expect, it } from 'vitest'
import { ROUTES, type RouteId } from '../routes'
import { accessNote, decideAccess, type AccessDecision } from './access'

type Viewer = 'admin' | 'clinician' | 'scheduler' | 'viewer' | 'unknown-role' | 'no-profile' | 'signed-out'

// The expected decision for every route and every kind of user in API mode. This table is
// written out by hand on purpose: a change to the route table or the permission mirror that
// alters who sees a page must also change this table.
const EXPECTED: Record<RouteId, Record<Viewer, AccessDecision>> = {
  overview: { admin: 'allow', clinician: 'allow', scheduler: 'allow', viewer: 'allow', 'unknown-role': 'allow', 'no-profile': 'allow', 'signed-out': 'sign_in' },
  patients: { admin: 'allow', clinician: 'allow', scheduler: 'allow', viewer: 'forbidden', 'unknown-role': 'forbidden', 'no-profile': 'forbidden', 'signed-out': 'sign_in' },
  providers: { admin: 'allow', clinician: 'allow', scheduler: 'allow', viewer: 'allow', 'unknown-role': 'forbidden', 'no-profile': 'forbidden', 'signed-out': 'sign_in' },
  appointments: { admin: 'allow', clinician: 'allow', scheduler: 'allow', viewer: 'forbidden', 'unknown-role': 'forbidden', 'no-profile': 'forbidden', 'signed-out': 'sign_in' },
  fhir: { admin: 'allow', clinician: 'allow', scheduler: 'allow', viewer: 'allow', 'unknown-role': 'forbidden', 'no-profile': 'forbidden', 'signed-out': 'sign_in' },
  hl7: { admin: 'allow', clinician: 'forbidden', scheduler: 'forbidden', viewer: 'forbidden', 'unknown-role': 'forbidden', 'no-profile': 'forbidden', 'signed-out': 'sign_in' },
  audit: { admin: 'allow', clinician: 'forbidden', scheduler: 'forbidden', viewer: 'forbidden', 'unknown-role': 'forbidden', 'no-profile': 'forbidden', 'signed-out': 'sign_in' },
  settings: { admin: 'allow', clinician: 'allow', scheduler: 'allow', viewer: 'allow', 'unknown-role': 'allow', 'no-profile': 'allow', 'signed-out': 'allow' },
}

function sessionFor(viewer: Viewer) {
  if (viewer === 'signed-out') return null
  if (viewer === 'no-profile') return { user: null }
  return { user: { id: 1, username: 'synthetic.user', role: viewer === 'unknown-role' ? 'superuser' : viewer } }
}

const VIEWERS = Object.keys(EXPECTED.overview) as Viewer[]

describe('route access in API mode', () => {
  it('covers every route in the route table', () => {
    expect(ROUTES.map((route) => route.id).sort()).toEqual(Object.keys(EXPECTED).sort())
  })

  it.each(ROUTES.flatMap((route) => VIEWERS.map((viewer) => [route.id, viewer] as const)))(
    '%s for %s',
    (routeId, viewer) => {
      const route = ROUTES.find((candidate) => candidate.id === routeId)!
      expect(decideAccess(route.access, 'api', sessionFor(viewer))).toBe(EXPECTED[routeId][viewer])
    },
  )
})

describe('route access in demo mode', () => {
  it.each(ROUTES.map((route) => route.id))('allows %s for everyone (synthetic data, no authenticated requests)', (routeId) => {
    const route = ROUTES.find((candidate) => candidate.id === routeId)!
    for (const viewer of VIEWERS) expect(decideAccess(route.access, 'demo', sessionFor(viewer))).toBe('allow')
  })
})

describe('accessNote', () => {
  it('names the roles that hold the permission', () => {
    expect(accessNote({ kind: 'permission', permission: 'patients:read' })).toBe(
      'Access requires the admin, clinician or scheduler role.',
    )
    expect(accessNote({ kind: 'permission', permission: 'audit:read' })).toBe('Access requires the admin role.')
    expect(accessNote({ kind: 'authenticated' })).toBe('Any active MediBridge account can sign in.')
  })
})
