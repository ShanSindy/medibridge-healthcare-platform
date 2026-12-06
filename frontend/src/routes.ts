import type { RouteAccess } from './auth/access'
import type { IconName } from './components/ui/Icon'

export type RouteId =
  | 'overview'
  | 'patients'
  | 'providers'
  | 'appointments'
  | 'fhir'
  | 'hl7'
  | 'audit'
  | 'settings'

export type NavSection = 'Workspace' | 'Clinical' | 'Integrations' | 'Administration'

export interface AppRoute {
  id: RouteId
  path: string
  label: string
  title: string
  description: string
  icon: IconName
  section: NavSection
  /** Who may open the page; navigation and the route guard both read it (see auth/access.ts). */
  access: RouteAccess
}

export const NAV_SECTIONS: NavSection[] = ['Workspace', 'Clinical', 'Integrations', 'Administration']

export const ROUTES: AppRoute[] = [
  {
    id: 'overview',
    path: '/',
    label: 'Dashboard',
    title: 'Dashboard',
    description: 'Operational snapshot of patients, providers, scheduling and integrations.',
    icon: 'dashboard',
    section: 'Workspace',
    access: { kind: 'authenticated' },
  },
  {
    id: 'patients',
    path: '/patients',
    label: 'Patients',
    title: 'Patients',
    description: 'Search and review registered patient records.',
    icon: 'users',
    section: 'Clinical',
    access: { kind: 'permission', permission: 'patients:read' },
  },
  {
    id: 'providers',
    path: '/providers',
    label: 'Providers',
    title: 'Provider directory',
    description: 'Clinicians, specialties and contact information across care sites.',
    icon: 'stethoscope',
    section: 'Clinical',
    access: { kind: 'permission', permission: 'providers:read' },
  },
  {
    id: 'appointments',
    path: '/appointments',
    label: 'Appointments',
    title: 'Appointments',
    description: 'Scheduled, completed and cancelled visits across all providers.',
    icon: 'calendar',
    section: 'Clinical',
    access: { kind: 'permission', permission: 'appointments:read' },
  },
  {
    id: 'fhir',
    path: '/fhir',
    label: 'FHIR Explorer',
    title: 'FHIR Explorer',
    description: 'Browse MediBridge data as HL7® FHIR® R4 resources.',
    icon: 'braces',
    section: 'Integrations',
    access: { kind: 'permission', permission: 'providers:read' },
  },
  {
    id: 'hl7',
    path: '/hl7',
    label: 'HL7 Integration',
    title: 'HL7 v2 integration',
    description: 'Inbound HL7 v2 ADT message processing and acknowledgements.',
    icon: 'arrows',
    section: 'Integrations',
    access: { kind: 'permission', permission: 'integration:read' },
  },
  {
    id: 'audit',
    path: '/audit-logs',
    label: 'Audit Logs',
    title: 'Audit logs',
    description: 'Security and data-access events for compliance review.',
    icon: 'shield',
    section: 'Administration',
    access: { kind: 'permission', permission: 'audit:read' },
  },
  {
    id: 'settings',
    path: '/settings',
    label: 'Settings',
    title: 'Settings',
    description: 'Workspace preferences and demo environment controls.',
    icon: 'sliders',
    section: 'Administration',
    access: { kind: 'public' },
  },
]

export function findRoute(path: string): AppRoute | undefined {
  return ROUTES.find((route) => route.path === path)
}

export function routeHref(path: string): string {
  return `#${path}`
}
