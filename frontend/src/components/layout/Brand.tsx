export function BrandMark({ className = 'size-8' }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" className={className} aria-hidden="true" focusable="false">
      <rect width="32" height="32" rx="8" className="fill-brand-mark" />
      <path d="M16 9v14M9 16h14" className="stroke-brand-mark-cross" strokeWidth="3" strokeLinecap="round" />
      <path d="M7 24c2.5-2.6 5.5-3.9 9-3.9s6.5 1.3 9 3.9" className="stroke-brand-mark-arc" strokeWidth="1.75" strokeLinecap="round" />
    </svg>
  )
}

export function BrandLockup() {
  return (
    <span className="flex items-center gap-2.5">
      <BrandMark />
      <span className="flex flex-col leading-tight">
        <span className="text-section font-semibold tracking-tight text-ink">MediBridge</span>
        <span className="text-overline font-medium text-ink-muted uppercase">Healthcare Platform</span>
      </span>
    </span>
  )
}
