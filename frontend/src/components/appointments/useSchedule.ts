/**
 * Loading the live schedule (`GET /appointments`): a server-paged list for the table and a
 * range-limited, sequentially paged load for the calendar. Both keep earlier results on screen while a
 * newer request runs, ignore superseded and out-of-order responses (see `useAsync`), and never
 * request the unpaged list.
 */
import { useCallback } from 'react'
import { listAppointmentPage, type ApiAppointment, type AppointmentStatusValue } from '../../api/appointments'
import { searchPatients, searchProviders } from '../../api/directory'
import type { ListResult } from '../../api/pagination'
import { useAsync } from '../../hooks/useAsync'
import { dateRangeBounds, viewBounds } from '../../lib/appointmentTime'
import type { CalendarView } from '../../lib/calendar'
import { patientName, providerName } from '../../lib/format'
import { isApiError } from '../../services/http'
import type { Patient, Provider } from '../../types/domain'

export const PAGE_SIZE = 25
/** The most a request can return; the calendar pages through a range at this size. */
const CALENDAR_PAGE_SIZE = 100
/** At most this many requests for one calendar range. */
export const CALENDAR_MAX_REQUESTS = 10

export interface ScheduleFilters {
  status: AppointmentStatusValue | 'all'
  provider: { id: number; label: string } | null
  patient: { id: number; label: string } | null
  /** Inclusive local dates (YYYY-MM-DD) for the list; the calendar uses its visible range instead. */
  from: string
  to: string
}

export const NO_FILTERS: ScheduleFilters = { status: 'all', provider: null, patient: null, from: '', to: '' }

export type PageResult = Extract<ListResult<ApiAppointment>, { kind: 'page' }>
export interface SchedulePage {
  /** The filters, page and refresh this result answers, to tell a current result from an earlier one. */
  key: string
  result: PageResult
}

const EMPTY_PAGE: PageResult = { kind: 'page', items: [], limit: PAGE_SIZE, offset: 0, total: 0, mayHaveMore: false }


/** One server page of the filtered schedule; a page past the end falls back to the last page. */
export function useScheduleList(filters: ScheduleFilters, page: number, version: number) {
  const { status, provider, patient, from, to } = filters
  const range = dateRangeBounds(from, to)
  const rangeOk = range.ok
  const startsFrom = range.ok ? range.startsFrom : undefined
  const startsBefore = range.ok ? range.startsBefore : undefined
  const statusValue = status === 'all' ? undefined : status
  const providerId = provider?.id
  const patientId = patient?.id
  const key = JSON.stringify([statusValue, providerId, patientId, startsFrom, startsBefore, rangeOk, page, version])

  const fetchPage = useCallback(
    async (signal: AbortSignal): Promise<SchedulePage> => {
      // An invalid date range is explained in the form; nothing is sent for it.
      if (!rangeOk) return { key, result: EMPTY_PAGE }
      const at = (offset: number) =>
        listAppointmentPage(
          { status: statusValue, providerId, patientId, startsFrom, startsBefore, page: { limit: PAGE_SIZE, offset } },
          { signal },
        )
      let result = await at((page - 1) * PAGE_SIZE)
      if (result.items.length === 0 && result.offset > 0 && result.total) {
        result = await at((Math.ceil(result.total / PAGE_SIZE) - 1) * PAGE_SIZE)
      }
      return { key, result }
    },
    [key, rangeOk, statusValue, providerId, patientId, startsFrom, startsBefore, page],
  )
  const list = useAsync(fetchPage)
  const loaded = list.state.status === 'success' ? list.state.data : null
  return {
    state: list.state,
    reload: list.reload,
    result: loaded?.result ?? null,
    /** Results on screen answer an earlier request, or a refresh is running. */
    updating: (loaded !== null && loaded.key !== key) || list.refreshing,
    forbidden: list.state.status === 'error' && isApiError(list.state.error, 'forbidden'),
  }
}

export interface CalendarRange {
  key: string
  items: ApiAppointment[]
  total: number
}

/** Every appointment in the calendar's visible range, 100 at a time, up to `CALENDAR_MAX_REQUESTS` requests. */
export function useScheduleRange(filters: ScheduleFilters, view: CalendarView, cursor: Date, version: number) {
  const { startsFrom, startsBefore } = viewBounds(view, cursor)
  const statusValue = filters.status === 'all' ? undefined : filters.status
  const providerId = filters.provider?.id
  const patientId = filters.patient?.id
  const key = JSON.stringify([statusValue, providerId, patientId, startsFrom, startsBefore, version])

  const fetchRange = useCallback(
    async (signal: AbortSignal): Promise<CalendarRange> => {
      const items: ApiAppointment[] = []
      let total = 0
      for (let request = 0; request < CALENDAR_MAX_REQUESTS; request++) {
        const result = await listAppointmentPage(
          {
            status: statusValue,
            providerId,
            patientId,
            startsFrom,
            startsBefore,
            page: { limit: CALENDAR_PAGE_SIZE, offset: request * CALENDAR_PAGE_SIZE },
          },
          { signal },
        )
        items.push(...result.items)
        total = result.total ?? items.length
        if (!result.mayHaveMore || result.items.length === 0) break
      }
      return { key, items, total }
    },
    // `key` captures every value used above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key],
  )
  const range = useAsync(fetchRange)
  const loaded = range.state.status === 'success' ? range.state.data : null
  return {
    state: range.state,
    reload: range.reload,
    /** Only a result for the range on screen; an earlier range's appointments are never shown for this one. */
    data: loaded !== null && loaded.key === key ? loaded : null,
    forbidden: range.state.status === 'error' && isApiError(range.state.error, 'forbidden'),
  }
}


/* Directory searches for the pickers (a few results, server prefix search). */

const PICKER_PAGE = { limit: 8, offset: 0 }

export const searchPatientsByFamily = (term: string, signal: AbortSignal) =>
  searchPatients({ family: term, page: PICKER_PAGE }, { signal })
export const searchProvidersByName = (term: string, signal: AbortSignal) =>
  searchProviders({ name: term, page: PICKER_PAGE }, { signal })

export const describePatient = (patient: Patient) => ({ label: patientName(patient), detail: `Patient ID ${patient.id}` })
export const describeProvider = (provider: Provider) => ({ label: providerName(provider), detail: provider.specialty })
