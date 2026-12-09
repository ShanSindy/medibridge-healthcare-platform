import { hasPermission } from '../auth/permissions'
import { AccessDeniedState } from '../components/auth/AccessDeniedState'
import { FhirLiveExplorer } from '../components/interop/FhirLiveExplorer'
import { Badge } from '../components/ui/Badge'
import { Card } from '../components/ui/Card'
import { DataTable, type Column } from '../components/ui/DataTable'
import { Icon } from '../components/ui/Icon'
import { Callout, CodeBlock } from '../components/ui/Misc'
import { EmptyState } from '../components/ui/States'
import { DATA_SOURCE } from '../config/api'
import { FHIR_EXAMPLE_REQUEST, FHIR_EXAMPLE_RESPONSE } from '../content/examples'
import { useAuthSession } from '../hooks/useAuthSession'
import type { AuthUser } from '../services/auth'

interface FhirResource {
  resource: string
  interactions: string
  endpoints: string[]
  backend: 'available' | 'future'
}

const RESOURCES: FhirResource[] = [
  {
    resource: 'CapabilityStatement',
    interactions: 'capabilities',
    endpoints: ['GET /fhir/metadata'],
    backend: 'available',
  },
  {
    resource: 'Patient',
    interactions: 'read, search',
    endpoints: ['GET /fhir/Patient/{id}', 'GET /fhir/Patient'],
    backend: 'available',
  },
  {
    resource: 'Practitioner',
    interactions: 'read, search',
    endpoints: ['GET /fhir/Practitioner/{id}', 'GET /fhir/Practitioner'],
    backend: 'available',
  },
  {
    resource: 'PractitionerRole',
    interactions: 'read, search by specialty',
    endpoints: ['GET /fhir/PractitionerRole/{id}', 'GET /fhir/PractitionerRole?specialty=…'],
    backend: 'available',
  },
  {
    resource: 'Appointment',
    interactions: '—',
    endpoints: ['Not yet exposed as FHIR'],
    backend: 'future',
  },
]

function columns(live: boolean): Column<FhirResource>[] {
  return [
  {
    key: 'resource',
    header: 'Resource',
    cell: (row) => <span className="font-medium text-ink">{row.resource}</span>,
  },
  { key: 'interactions', header: 'Interactions', cell: (row) => row.interactions },
  {
    key: 'endpoints',
    header: 'Backend endpoint',
    cell: (row) => (
      <ul className="space-y-1">
        {row.endpoints.map((endpoint) => (
          <li key={endpoint}>
            <code className="rounded bg-surface-sunken px-1.5 py-0.5 font-mono text-xs text-ink-secondary">{endpoint}</code>
          </li>
        ))}
      </ul>
    ),
  },
  {
    key: 'status',
    header: 'Status',
    cell: (row) =>
      row.backend === 'available' ? (
        live ? (
          <Badge tone="success" icon>
            Available in the live explorer
          </Badge>
        ) : (
          <Badge tone="brand" icon>
            Backend ready · UI planned
          </Badge>
        )
      ) : (
        <Badge tone="neutral" icon>
          Future
        </Badge>
      ),
  },
]
}

const PLANNED_FEATURES = [
  'Resource picker with guided search parameters (name, birthdate, specialty).',
  'Formatted JSON viewer with copy-to-clipboard and Bundle pagination.',
  'OperationOutcome errors shown as readable validation messages.',
  'Requests authenticated with the signed-in user’s backend token.',
]

/** The static reference material: labelled as examples so it is never mistaken for a live result. */
function ExamplesSection({ live }: { live: boolean }) {
  return (
    <section aria-labelledby="fhir-examples-heading" className="space-y-6">
      <div>
        <h2 id="fhir-examples-heading" className="text-section font-semibold text-ink">
          Examples and reference (not live results)
        </h2>
        <p className="mt-0.5 text-sm text-ink-muted">
          Static documentation about the FHIR endpoints. Nothing in this section is returned by the server.
        </p>
      </div>

      <Card
        title="FHIR R4 resources"
        description="Resources implemented in the FastAPI backend and their dashboard status"
        bodyClassName="p-0"
      >
        <DataTable
          caption="FHIR R4 resources supported by the backend"
          columns={columns(live)}
          rows={RESOURCES}
          getRowKey={(row) => row.resource}
          minWidth="760px"
          emptyState={<EmptyState title="No resources" />}
        />
      </Card>

      <div className="grid gap-6 lg:grid-cols-5">
        <Card
          title="Example query"
          description="Illustrative only, using synthetic data. Not a live response."
          className={live ? 'lg:col-span-5' : 'lg:col-span-3'}
        >
          <div className="space-y-4">
            <CodeBlock label="Request" code={FHIR_EXAMPLE_REQUEST} />
            <CodeBlock label="Response (educational example)" code={FHIR_EXAMPLE_RESPONSE} />
          </div>
        </Card>

        {!live && (
          <Card title="Planned explorer capabilities" className="lg:col-span-2">
            <ul className="space-y-3">
              {PLANNED_FEATURES.map((feature) => (
                <li key={feature} className="flex gap-3 text-sm text-ink-secondary">
                  <Icon name="check" className="mt-0.5 size-4 shrink-0 text-accent" />
                  {feature}
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>
    </section>
  )
}

export function FhirExplorerPage() {
  return DATA_SOURCE === 'api' ? <ApiFhirView /> : <DemoFhirView />
}

function DemoFhirView() {
  return (
    <div className="space-y-6">
      <Callout title="Demo mode — no requests are sent" tone="info">
        The MediBridge backend serves several HL7® FHIR® R4 endpoints. In an API-mode build, this explorer queries
        them for signed-in users, within the resources their role may read. This demo build sends no requests; the
        examples below are static.
      </Callout>
      <ExamplesSection live={false} />
    </div>
  )
}

function ApiFhirView() {
  const { session } = useAuthSession()
  // The route guard shows sign-in while signed out; this only guards a render race.
  if (!session) return null
  // Keyed by session, so a new sign-in (even with an identical token) starts afresh.
  return <ApiFhir key={session.id} user={session.user} />
}

function ApiFhir({ user }: { user: AuthUser | null }) {
  // No request is made without providers:read; the backend still enforces it.
  if (!hasPermission(user?.role, 'providers:read')) {
    return (
      <AccessDeniedState
        title="You don’t have access to the FHIR Explorer"
        user={user}
        explanation="Your account does not have permission to read FHIR resources. Ask an administrator for access, or sign in with a different account."
      />
    )
  }
  return (
    <div className="space-y-8">
      <FhirLiveExplorer user={user} />
      <ExamplesSection live />
    </div>
  )
}
