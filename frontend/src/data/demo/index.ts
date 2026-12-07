/**
 * The synthetic demo datasets. Import only through `loadDemoData` (./load.ts), never statically,
 * so that API-mode builds do not contain them.
 */
export { demoActivity, demoHl7RejectedHoursAgo, demoHl7VolumeByHourOfDay, demoIntegrationMetrics } from './activity'
export { demoAppointments } from './appointments'
export { demoPatients } from './patients'
export { demoProviders } from './providers'
