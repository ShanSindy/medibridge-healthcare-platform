import type { AppointmentStatusValue } from '../../api/appointments'
import { dateRangeBounds } from '../../lib/appointmentTime'
import { Button } from '../ui/Button'
import { SelectField, TextField, type SelectOption } from '../ui/FormFields'
import { DirectoryPicker } from './DirectoryPicker'
import {
  NO_FILTERS,
  describePatient,
  describeProvider,
  searchPatientsByFamily,
  searchProvidersByName,
  type ScheduleFilters,
} from './useSchedule'

const STATUS_OPTIONS: SelectOption<AppointmentStatusValue | 'all'>[] = [
  { value: 'all', label: 'All statuses' },
  { value: 'scheduled', label: 'Scheduled' },
  { value: 'completed', label: 'Completed' },
  { value: 'cancelled', label: 'Cancelled' },
]

interface Props {
  filters: ScheduleFilters
  onChange: (next: ScheduleFilters) => void
  /** The date range applies to the list only; the calendar shows the range it is on. */
  showDates: boolean
}

function hasFilters(filters: ScheduleFilters): boolean {
  return (
    filters.status !== 'all' ||
    filters.provider !== null ||
    filters.patient !== null ||
    filters.from !== '' ||
    filters.to !== ''
  )
}

/** Filters sent to the server as they are chosen: status, provider, patient and (list only) a date range. */
export function AppointmentFilters({ filters, onChange, showDates }: Props) {
  const rangeProblem = showDates && !dateRangeBounds(filters.from, filters.to).ok
  const set = (change: Partial<ScheduleFilters>) => onChange({ ...filters, ...change })
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <SelectField
          label="Status"
          value={filters.status}
          options={STATUS_OPTIONS}
          onChange={(status) => set({ status })}
        />
        <DirectoryPicker
          label="Provider"
          searchLabel="Search providers by name"
          searchHint="Beginning of the first or last name"
          lazyLabel="Filter by provider"
          clearLabel="Clear provider filter"
          search={searchProvidersByName}
          describe={describeProvider}
          chosen={filters.provider}
          onChoose={(provider) => set({ provider })}
          onClear={() => set({ provider: null })}
        />
        <DirectoryPicker
          label="Patient"
          searchLabel="Search patients by family name"
          searchHint="Beginning of the family name"
          lazyLabel="Filter by patient"
          clearLabel="Clear patient filter"
          search={searchPatientsByFamily}
          describe={describePatient}
          chosen={filters.patient}
          onChoose={(patient) => set({ patient })}
          onClear={() => set({ patient: null })}
        />
        {showDates && (
          <div className="grid grid-cols-2 gap-3">
            <TextField label="From date" type="date" value={filters.from} onChange={(from) => set({ from })} />
            <TextField label="To date" type="date" value={filters.to} onChange={(to) => set({ to })} />
          </div>
        )}
      </div>
      {rangeProblem && (
        <p className="text-sm font-medium text-danger-fg">
          End date must be on or after the start date. Nothing is searched until the dates agree.
        </p>
      )}
      <div>
        <Button onClick={() => onChange(NO_FILTERS)} disabled={!hasFilters(filters)}>
          Clear filters
        </Button>
      </div>
    </div>
  )
}
