/**
 * Chooses one patient or provider by searching the directory on the server (`GET /patients`,
 * `GET /providers`: prefix search, a few results at a time). Nothing is filtered in the browser, and
 * a superseded search is ignored. In `lazy` mode no request is made until the user asks to choose.
 */
import { useCallback, useEffect, useId, useState } from 'react'
import type { ListResult } from '../../api/pagination'
import { useAsync } from '../../hooks/useAsync'
import { SEARCH_DELAY_MS } from '../../hooks/useServerDirectory'
import { Button } from '../ui/Button'

export interface Chosen {
  id: number
  label: string
}

interface Props<T extends { id: number }> {
  /** Names the group, e.g. "Patient". */
  label: string
  searchLabel: string
  searchHint?: string
  /** Searches by a prefix of the name; an empty term lists the first records. */
  search: (term: string, signal: AbortSignal) => Promise<ListResult<T>>
  describe: (item: T) => { label: string; detail?: string | null }
  chosen: Chosen | null
  onChoose: (chosen: Chosen) => void
  onClear: () => void
  /** Label of the button that removes the choice, e.g. "Change patient". */
  clearLabel: string
  required?: boolean
  error?: string
  disabled?: boolean
  /** Collapsed behind a button of this label until the user wants to choose. */
  lazyLabel?: string
}

export function DirectoryPicker<T extends { id: number }>({
  label,
  searchLabel,
  searchHint,
  search,
  describe,
  chosen,
  onChoose,
  onClear,
  clearLabel,
  required,
  error,
  disabled,
  lazyLabel,
}: Props<T>) {
  const groupId = useId()
  const [open, setOpen] = useState(lazyLabel === undefined)
  const clear = () => {
    onClear()
    setOpen(lazyLabel === undefined)
  }

  return (
    <div role="group" aria-label={label} aria-describedby={error ? `${groupId}-error` : undefined}>
      <p className="mb-1.5 text-sm font-medium text-ink">
        {label}
        {required && (
          <span className="text-danger-fg" aria-hidden="true">
            {' '}
            *
          </span>
        )}
      </p>
      {chosen ? (
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-sm text-ink">Selected: {chosen.label}</p>
          <Button size="sm" onClick={clear} disabled={disabled}>
            {clearLabel}
          </Button>
        </div>
      ) : open ? (
        <Search
          searchLabel={searchLabel}
          hint={searchHint}
          search={search}
          describe={describe}
          onChoose={(item) => {
            onChoose(item)
            setOpen(lazyLabel === undefined)
          }}
          onCancel={lazyLabel === undefined ? undefined : () => setOpen(false)}
          disabled={disabled}
        />
      ) : (
        <Button onClick={() => setOpen(true)} disabled={disabled}>
          {lazyLabel}
        </Button>
      )}
      {error && (
        <p id={`${groupId}-error`} className="mt-1.5 text-xs font-medium text-danger-fg">
          {error}
        </p>
      )}
    </div>
  )
}

interface SearchProps<T extends { id: number }> {
  searchLabel: string
  hint?: string
  search: Props<T>['search']
  describe: Props<T>['describe']
  onChoose: (chosen: Chosen) => void
  onCancel?: () => void
  disabled?: boolean
}

function Search<T extends { id: number }>({ searchLabel, hint, search, describe, onChoose, onCancel, disabled }: SearchProps<T>) {
  const id = useId()
  const [draft, setDraft] = useState('')
  const [applied, setApplied] = useState('')
  useEffect(() => {
    if (draft.trim() === applied) return
    const timer = setTimeout(() => setApplied(draft.trim()), SEARCH_DELAY_MS)
    return () => clearTimeout(timer)
  }, [draft, applied])

  const fetchResults = useCallback((signal: AbortSignal) => search(applied, signal), [search, applied])
  const { state, reload } = useAsync(fetchResults)

  return (
    <div className="space-y-2">
      <div>
        <label htmlFor={id} className="sr-only">
          {searchLabel}
        </label>
        <input
          id={id}
          type="search"
          value={draft}
          placeholder={searchLabel}
          autoComplete="off"
          spellCheck={false}
          disabled={disabled}
          aria-describedby={hint ? `${id}-hint` : undefined}
          onChange={(event) => setDraft(event.target.value)}
          className="block w-full rounded-control border-0 bg-surface px-3 py-2 text-sm text-ink shadow-panel ring-1 ring-inset ring-line-control placeholder:text-ink-muted focus:ring-2 focus:ring-inset focus:ring-focus focus:outline-hidden disabled:bg-surface-sunken"
        />
        {hint && (
          <p id={`${id}-hint`} className="mt-1.5 text-xs text-ink-muted">
            {hint}
          </p>
        )}
      </div>
      {state.status === 'loading' && <p className="text-sm text-ink-muted">Searching…</p>}
      {state.status === 'error' && (
        <p className="text-sm text-ink-secondary">
          The search did not complete.{' '}
          <button type="button" onClick={reload} className="font-medium text-accent-ink underline underline-offset-2">
            Try again
          </button>
        </p>
      )}
      {state.status === 'success' && <Results result={state.data} describe={describe} onChoose={onChoose} />}
      {onCancel && (
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      )}
    </div>
  )
}

function Results<T extends { id: number }>({
  result,
  describe,
  onChoose,
}: {
  result: ListResult<T>
  describe: Props<T>['describe']
  onChoose: (chosen: Chosen) => void
}) {
  if (result.items.length === 0) return <p className="text-sm text-ink-muted">No matches. Try fewer letters.</p>
  const total = result.kind === 'page' ? result.total : null
  return (
    <>
      <ul className="max-h-48 divide-y divide-line-subtle overflow-y-auto rounded-control border border-line">
        {result.items.map((item) => {
          const { label, detail } = describe(item)
          return (
            <li key={item.id}>
              <button
                type="button"
                aria-label={`Select ${label}${detail ? ` ${detail}` : ''}`}
                onClick={() => onChoose({ id: item.id, label })}
                className="flex w-full flex-col px-3 py-2 text-left text-sm hover:bg-surface-hover focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
              >
                <span className="font-medium text-ink">{label}</span>
                {/* A space between the two parts, so the text content reads "Name Detail" (the accessible name contains it). */}
                {detail && ' '}
                {detail && <span className="text-xs text-ink-secondary">{detail}</span>}
              </button>
            </li>
          )
        })}
      </ul>
      {total !== null && total > result.items.length && (
        <p className="text-xs text-ink-muted">
          Showing the first {result.items.length} of {total}. Type more letters to narrow the list.
        </p>
      )}
    </>
  )
}
