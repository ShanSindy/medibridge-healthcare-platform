/**
 * Administrative activity, admin only:
 * - `GET /hl7/messages` (integration:read): HL7 message metadata, newest first.
 * - `GET /audit-logs` (audit:read): audit events.
 *
 * Both return `{limit, offset, items}` with no total, so a page never claims how many exist.
 */
import { authorizedRequest } from '../services/authorizedRequest'
import { checkPageRequest, serverPage, type ListResult, type PageRequest } from './pagination'
import type { ApiCallOptions } from './request'
import { array, fail, integer, isoDateTime, oneOf, optionalInteger, optionalString, record, string } from './validate'

export interface Hl7MessageActivity {
  id: number
  sendingApplication: string
  sendingFacility: string
  messageType: string
  status: string
  receivedAt: string
}

export interface Hl7MessageQuery {
  sendingApplication?: string
  sendingFacility?: string
  messageType?: 'ADT^A04' | 'ADT^A08'
  receivedFrom?: string
  receivedTo?: string
  page: PageRequest
}

export interface AuditEvent {
  id: number
  userId: number | null
  action: string
  resourceType: string
  resourceId: string | null
  outcome: 'success' | 'failure'
  createdAt: string
}

export interface AuditQuery {
  action?: string
  resourceType?: string
  resourceId?: string
  outcome?: 'success' | 'failure'
  userId?: number
  createdFrom?: string
  createdTo?: string
  page: PageRequest
}

/** The envelope must echo the requested page; a different page would be shown as the wrong one. */
function envelope<T>(
  payload: unknown,
  page: PageRequest,
  item: (value: unknown, path: string) => T,
): ListResult<T> {
  const body = record(payload, 'envelope')
  if (integer(body.limit, 'limit', { min: 1 }) !== page.limit) fail('limit')
  if (integer(body.offset, 'offset') !== page.offset) fail('offset')
  return serverPage(array(body.items, 'items', item), page, null)
}

export async function listHl7Messages(query: Hl7MessageQuery, options: ApiCallOptions = {}) {
  checkPageRequest(query.page)
  const payload = await authorizedRequest('/hl7/messages', {
    ...options,
    query: {
      limit: query.page.limit,
      offset: query.page.offset,
      sending_application: query.sendingApplication,
      sending_facility: query.sendingFacility,
      message_type: query.messageType,
      received_from: query.receivedFrom,
      received_to: query.receivedTo,
    },
  })
  return envelope<Hl7MessageActivity>(payload, query.page, (value, path) => {
    const item = record(value, path)
    return {
      id: integer(item.id, `${path}.id`, { min: 1 }),
      sendingApplication: string(item.sending_application, `${path}.sending_application`),
      sendingFacility: string(item.sending_facility, `${path}.sending_facility`),
      messageType: string(item.message_type, `${path}.message_type`),
      status: string(item.status, `${path}.status`),
      receivedAt: isoDateTime(item.received_at, `${path}.received_at`),
    }
  })
}

export async function listAuditEvents(query: AuditQuery, options: ApiCallOptions = {}) {
  checkPageRequest(query.page)
  const payload = await authorizedRequest('/audit-logs', {
    ...options,
    query: {
      limit: query.page.limit,
      offset: query.page.offset,
      action: query.action,
      resource_type: query.resourceType,
      resource_id: query.resourceId,
      outcome: query.outcome,
      user_id: query.userId,
      created_from: query.createdFrom,
      created_to: query.createdTo,
    },
  })
  return envelope<AuditEvent>(payload, query.page, (value, path) => {
    const item = record(value, path)
    return {
      id: integer(item.id, `${path}.id`, { min: 1 }),
      userId: optionalInteger(item.user_id, `${path}.user_id`, { min: 1 }),
      action: string(item.action, `${path}.action`),
      resourceType: string(item.resource_type, `${path}.resource_type`),
      resourceId: optionalString(item.resource_id, `${path}.resource_id`),
      outcome: oneOf(item.outcome, `${path}.outcome`, ['success', 'failure'] as const),
      createdAt: isoDateTime(item.created_at, `${path}.created_at`),
    }
  })
}
