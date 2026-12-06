import type { ReactNode } from 'react'
import { signOut, type AuthUser } from '../../services/auth'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Icon } from '../ui/Icon'
import { StatePanel } from '../ui/States'
import { RoleBadge } from './RoleBadge'

interface AccessDeniedStateProps {
  /** E.g. "You don’t have access to Patients". */
  title: string
  user: AuthUser | null
  /** Which roles may open it, and what to do next. */
  explanation: ReactNode
}

/**
 * Shown when the signed-in user may not see a page or a resource (the route guard, or a 403
 * from the API). It names the account and role, explains the requirement, and offers sign-out.
 */
export function AccessDeniedState({ title, user, explanation }: AccessDeniedStateProps) {
  return (
    <Card>
      <StatePanel
        icon="lock"
        tone="locked"
        headingLevel={2}
        title={title}
        description={
          <>
            {user ? (
              <p className="flex flex-wrap items-center justify-center gap-x-1.5 gap-y-1">
                Signed in as <strong className="font-medium text-ink">{user.username}</strong>
                <RoleBadge role={user.role} />
              </p>
            ) : (
              <p>Your account profile could not be loaded, so access cannot be confirmed.</p>
            )}
            <p className="mt-2">{explanation}</p>
          </>
        }
        action={
          <Button onClick={signOut}>
            <Icon name="logout" className="size-4" />
            Sign out
          </Button>
        }
      />
    </Card>
  )
}
