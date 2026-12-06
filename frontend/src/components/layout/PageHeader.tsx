import { createContext, useContext, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

const ActionSlotContext = createContext<HTMLElement | null>(null)

interface PageHeaderProps {
  title: string
  description?: string
  children: ReactNode
}

/**
 * The page title, its description and an action region on the right (stacked below on narrow
 * screens). Pages put their actions there with `<PageActions>`, so the shell owns the layout while
 * each page owns its controls. `children` is the page content.
 */
export function PageHeader({ title, description, children }: PageHeaderProps) {
  const [slot, setSlot] = useState<HTMLElement | null>(null)
  return (
    <ActionSlotContext.Provider value={slot}>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-x-6 gap-y-3 sm:mb-8">
        <div className="min-w-0 max-w-3xl">
          <h1 id="page-title" className="text-page-title font-semibold text-ink">
            {title}
          </h1>
          {description && <p className="mt-1 text-sm text-ink-muted">{description}</p>}
        </div>
        <div ref={setSlot} className="flex flex-wrap items-center gap-2 empty:hidden" />
      </div>
      {children}
    </ActionSlotContext.Provider>
  )
}

/** Renders its children in the current page header's action region. */
export function PageActions({ children }: { children: ReactNode }) {
  const slot = useContext(ActionSlotContext)
  return slot ? createPortal(children, slot) : null
}
