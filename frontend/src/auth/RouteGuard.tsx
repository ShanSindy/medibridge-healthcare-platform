import { Fragment, type ReactNode } from 'react'
import { SignInPanel } from '../components/auth/SignInPanel'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { EmptyState } from '../components/ui/States'
import { DATA_SOURCE, type DataSource } from '../config/api'
import { useAuthSession } from '../hooks/useAuthSession'
import type { AppRoute } from '../routes'
import { signOut, type AuthUser } from '../services/auth'
import { accessNote, decideAccess } from './access'

interface RouteGuardProps {
  route: AppRoute
  /** Defaults to the configured data source. */
  mode?: DataSource
  children: ReactNode
}

/**
 * Renders `children` only when the current user may open `route`. Otherwise the page
 * is not mounted at all (so it starts no request): a signed-out user sees the sign-in
 * form, with the route kept, and a signed-in user without access sees why.
 *
 * Children are keyed by session, so a new session always starts from a fresh page and
 * no state from an earlier session survives sign-out, expiry or a change of user.
 */
export function RouteGuard({ route, mode = DATA_SOURCE, children }: RouteGuardProps) {
  const { session, endedReason } = useAuthSession()
  const decision = decideAccess(route.access, mode, session)

  if (decision === 'sign_in') {
    return <SignInPanel endedReason={endedReason} resourceLabel={route.label} accessNote={accessNote(route.access)} />
  }
  if (decision === 'forbidden') return <AccessDenied route={route} user={session?.user ?? null} />
  return <Fragment key={session?.id ?? 'no-session'}>{children}</Fragment>
}

function AccessDenied({ route, user }: { route: AppRoute; user: AuthUser | null }) {
  return (
    <Card>
      <EmptyState
        icon="lock"
        headingLevel={2}
        title={`You don’t have access to ${route.label}`}
        description={
          <>
            {user ? (
              <>
                Signed in as <strong className="font-medium text-navy-800">{user.username}</strong> ({user.role}).{' '}
              </>
            ) : (
              <>Your account profile could not be loaded, so access cannot be confirmed. </>
            )}
            {accessNote(route.access)} Ask an administrator for access, or sign in with a different account.
          </>
        }
        action={<Button onClick={signOut}>Sign out</Button>}
      />
    </Card>
  )
}
