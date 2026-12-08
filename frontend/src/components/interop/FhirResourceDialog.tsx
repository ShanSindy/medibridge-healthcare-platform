/**
 * Read-only view of one FHIR resource (`GET /fhir/<Type>/<id>`): the fields present, and the
 * resource as the server sent it. It is the resource the user may already read; nothing here edits it.
 */
import { useCallback } from 'react'
import { readFhir, type FhirResource, type FhirSearchType } from '../../api/fhir'
import { useAsync } from '../../hooks/useAsync'
import { describeResource } from '../../lib/fhirDisplay'
import { isApiError } from '../../services/http'
import { Dialog } from '../ui/Dialog'
import { CodeBlock } from '../ui/Misc'
import { ErrorState, LoadingState } from '../ui/States'

interface Props {
  type: FhirSearchType
  id: string
  title: string
  onClose: () => void
}

export function FhirResourceDialog({ type, id, title, onClose }: Props) {
  const fetchResource = useCallback((signal: AbortSignal) => readFhir(type, id, { signal }), [type, id])
  const { state, reload } = useAsync(fetchResource)

  return (
    <Dialog title={title} subtitle={`${type}/${id}`} closeLabel="Close resource" onClose={onClose}>
      {state.status === 'loading' && <LoadingState label={`Loading ${type} ${id}`} rows={3} />}
      {state.status === 'error' &&
        (isApiError(state.error, 'not_found') ? (
          <ErrorState title="Resource not found" message="That resource no longer exists." />
        ) : (
          <ErrorState title="Unable to load this resource" message={state.error.message} onRetry={reload} />
        ))}
      {state.status === 'success' && <ResourceBody resource={state.data} />}
    </Dialog>
  )
}

function ResourceBody({ resource }: { resource: FhirResource }) {
  const { fields } = describeResource(resource)
  return (
    <div className="space-y-4">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">Resource fields</caption>
        <thead className="sr-only">
          <tr>
            <th scope="col">Field</th>
            <th scope="col">Value</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line-subtle">
          {fields.map((field, index) => (
            <tr key={`${field.label}-${index}`}>
              <th scope="row" className="w-1/3 py-2 pr-3 align-top font-medium text-ink-secondary">
                {field.label}
              </th>
              <td className="py-2 break-words text-ink">{field.value}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <details className="rounded-control border border-line">
        <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-ink focus-visible:outline-2 focus-visible:outline-focus">
          Raw JSON (read-only)
        </summary>
        <div className="p-3">
          <CodeBlock label="FHIR resource as received" code={JSON.stringify(resource, null, 2)} />
        </div>
      </details>
    </div>
  )
}
