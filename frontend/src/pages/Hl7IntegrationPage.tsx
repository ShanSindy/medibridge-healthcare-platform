import { Badge } from '../components/ui/Badge'
import { Card } from '../components/ui/Card'
import { Icon, type IconName } from '../components/ui/Icon'
import { Callout, CodeBlock } from '../components/ui/Misc'
import { EmptyState } from '../components/ui/States'
import { HL7_EXAMPLE_MESSAGE } from '../content/examples'

const PIPELINE: Array<{ icon: IconName; title: string; detail: string }> = [
  { icon: 'arrows', title: 'Receive', detail: 'Inbound message posted to POST /hl7/adt.' },
  { icon: 'file', title: 'Parse', detail: 'MSH header and PID patient segment are extracted.' },
  { icon: 'check', title: 'Validate', detail: 'Message type, control ID and required fields are checked.' },
  { icon: 'database', title: 'Apply', detail: 'Patient is registered (A04) or updated (A08).' },
  {
    icon: 'shield',
    title: 'Track & ACK',
    detail: 'Message is recorded for tracking; an AA/AE/AR acknowledgement is returned on request.',
  },
]

const MESSAGE_TYPES = [
  { type: 'ADT^A04', name: 'Register a patient', supported: true },
  { type: 'ADT^A08', name: 'Update patient information', supported: true },
  { type: 'Other ADT / ORM / ORU / SIU', name: 'Rejected as unsupported', supported: false },
]

/** Standard HL7 v2 names for the segments used in the sample. */
const SEGMENT_NAMES: Record<string, string> = {
  MSH: 'Message header',
  EVN: 'Event type',
  PID: 'Patient identification',
  PV1: 'Patient visit',
}

/** One row per segment of the sample, in message order. MSH-1 is the field separator itself. */
function SegmentBreakdown({ message }: { message: string }) {
  const segments = message.split(/\r\n|\r|\n/).filter(Boolean)
  return (
    <div className="mt-4">
      <p id="hl7-segments" className="text-sm font-medium text-ink">
        Segments in the sample message
      </p>
      <ul aria-labelledby="hl7-segments" className="mt-2 divide-y divide-line-subtle border-y border-line-subtle">
        {segments.map((segment, index) => {
          const id = segment.slice(0, 3)
          const fields = segment.split('|').length - 1 + (id === 'MSH' ? 1 : 0)
          return (
            <li key={`${id}-${index}`} className="flex items-baseline gap-3 py-2 text-sm">
              <code className="w-10 shrink-0 font-mono font-semibold text-ink">{id}</code>
              <span className="min-w-0 flex-1 text-ink-secondary">{SEGMENT_NAMES[id] ?? 'Segment'}</span>
              <span className="shrink-0 text-xs text-ink-muted tabular-nums">{fields} fields</span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

export function Hl7IntegrationPage() {
  return (
    <div className="space-y-6">
      <Callout title="Planned feature — message monitoring not connected" tone="info">
        HL7 v2 ADT processing is implemented in the MediBridge backend. This page will show message throughput,
        failures and acknowledgements once the dashboard is connected to the API. Nothing is sent or received from
        this page today.
      </Callout>

      <Card title="Processing pipeline" description="How the backend handles an inbound ADT message">
        <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {PIPELINE.map((step, index) => (
            <li key={step.title} className="relative rounded-control border border-line bg-surface-sunken p-4">
              <div className="flex items-center gap-2">
                <span className="flex size-7 items-center justify-center rounded-md bg-surface text-accent-ink ring-1 ring-line">
                  <Icon name={step.icon} className="size-4" />
                </span>
                <span className="text-xs font-semibold text-ink-muted tabular-nums">Step {index + 1}</span>
              </div>
              <p className="mt-3 text-sm font-semibold text-ink">{step.title}</p>
              <p className="mt-1 text-sm text-ink-muted">{step.detail}</p>
            </li>
          ))}
        </ol>
      </Card>

      <div className="grid gap-6 lg:grid-cols-5">
        <Card title="Supported message types" className="lg:col-span-2" bodyClassName="p-0">
          <ul className="divide-y divide-line-subtle">
            {MESSAGE_TYPES.map((message) => (
              <li key={message.type} className="flex items-center justify-between gap-3 px-5 py-3.5">
                <div>
                  <p className="font-mono text-sm font-medium text-ink">{message.type}</p>
                  <p className="text-sm text-ink-muted">{message.name}</p>
                </div>
                {message.supported ? (
                  <Badge tone="success" icon>
                    Supported
                  </Badge>
                ) : (
                  <Badge tone="neutral" icon>
                    Not supported
                  </Badge>
                )}
              </li>
            ))}
          </ul>
        </Card>

        <Card
          title="Sample ADT^A04 message"
          description="Synthetic example for illustration — not a real patient."
          className="lg:col-span-3"
        >
          <CodeBlock label="HL7 v2.5.1 (pipe-delimited, educational example)" code={HL7_EXAMPLE_MESSAGE} />
          <SegmentBreakdown message={HL7_EXAMPLE_MESSAGE} />
        </Card>
      </div>

      <Card title="Message log" description="Recent inbound messages and acknowledgements">
        <EmptyState
          icon="inbox"
          title="Message log not connected"
          description="Processed messages, failures and ACK codes will be listed here once the dashboard reads from the backend’s HL7 message tracking."
        />
      </Card>
    </div>
  )
}
