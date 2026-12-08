/**
 * The server's own CapabilityStatement (`GET /fhir/metadata`, public), summarised. Only what the
 * response states is shown. It is a report from the server, not a conformance claim.
 */
import { readCapabilityStatement } from '../../api/fhir'
import { useAsync } from '../../hooks/useAsync'
import { DataTable, type Column } from '../ui/DataTable'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'

type Resource = Awaited<ReturnType<typeof readCapabilityStatement>>['resources'][number]

const fetchCapabilities = (signal: AbortSignal) => readCapabilityStatement({ signal })

const COLUMNS: Column<Resource>[] = [
  { key: 'type', header: 'Resource type', cell: (row) => <span className="font-medium text-ink">{row.type}</span> },
  { key: 'interactions', header: 'Interactions', cell: (row) => row.interactions.join(', ') },
  { key: 'search', header: 'Search parameters', cell: (row) => row.searchParams.map((param) => param.name).join(', ') },
]

export function CapabilitySummary({ id }: { id: string }) {
  const { state, reload } = useAsync(fetchCapabilities)

  return (
    <section id={id} aria-label="Server capabilities" className="mt-4 space-y-4">
      {state.status === 'loading' && <LoadingState label="Loading the server capability statement" rows={3} />}
      {state.status === 'error' && (
        <ErrorState title="Unable to load the capability statement" message={state.error.message} onRetry={reload} />
      )}
      {state.status === 'success' && (
        <>
          <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
            {[
              ['Statement', state.data.title],
              ['FHIR version', state.data.fhirVersion],
              ['Software', state.data.software],
              ['Formats', state.data.formats.length ? state.data.formats.join(', ') : null],
            ].map(([label, value]) =>
              value ? (
                <div key={label} className="contents">
                  <dt className="font-medium text-ink-secondary">{label}</dt>
                  <dd className="text-ink">{value}</dd>
                </div>
              ) : null,
            )}
          </dl>
          <div className="overflow-hidden rounded-control border border-line">
            <DataTable
              caption="Resource types the server reports"
              columns={COLUMNS}
              rows={state.data.resources}
              getRowKey={(row) => row.type}
              minWidth="520px"
              emptyState={<EmptyState title="The server reported no resource types" />}
            />
          </div>
          <p className="text-sm text-ink-muted">
            This summarises what the server reports; it is not a conformance claim.
          </p>
        </>
      )}
    </section>
  )
}
