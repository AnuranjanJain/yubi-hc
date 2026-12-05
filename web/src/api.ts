export type Verdict = 'PASS' | 'VIOLATION' | 'REVIEW_REQUIRED'
export type Status = 'PENDING' | 'RUNNING' | 'RETRY_WAIT' | 'SUCCEEDED' | 'FAILED'
export type Policy = 'repayment-v1' | 'repayment-v2'

export interface Audit {
  id: string
  call_id: string
  source: string
  revision: number
  policy_version: Policy
  state: Status
  verdict: Verdict | null
  error_code: string | null
  created_at: string
  completed_at: string | null
  attempts: number
}

interface TraceEvent {
  id: string
  sequence: number
}

export type Event =
  | (TraceEvent & { type: 'turn'; speaker: 'caller' | 'agent'; text: string; target: string | null })
  | (TraceEvent & { type: 'tool_request'; operation: string; correlation_id: string; target: string | null })
  | (TraceEvent & { type: 'tool_result'; correlation_id: string; success: boolean })

export interface Finding {
  rule: string
  code: string
  verdict: 'VIOLATION' | 'REVIEW_REQUIRED'
  event_ids: string[]
}

export interface Detail extends Audit {
  completeness: 'complete' | 'incomplete'
  events: Event[]
  findings: Finding[]
}

export interface AuditPage {
  items: Audit[]
  next_cursor: string | null
}

const root = '/api/v1'

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(root + path, init)
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    const reason = typeof payload?.detail === 'string' ? payload.detail.replaceAll('_', ' ') : ''
    throw new Error(reason || `Request failed (${response.status})`)
  }
  return response.json()
}

function send<T>(path: string, body: unknown) {
  return fetchJson<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export const api = {
  async page(verdict: Verdict | '', cursor?: string) {
    const query = new URLSearchParams()
    if (verdict) query.set('verdict', verdict)
    if (cursor) query.set('cursor', cursor)
    return fetchJson<AuditPage>(`/audits?${query}`)
  },
  counts: () => fetchJson<Record<string, number>>('/summary'),
  detail: (id: string, signal?: AbortSignal) => fetchJson<Detail>(`/audits/${id}`, { signal }),
  replay: (id: string, policy: Policy) =>
    send<{ audit_id: string }>(`/audits/${id}/replays`, { policy_version: policy }),
  async samples() {
    const calls = await fetchJson<unknown[]>('/samples')
    await Promise.all(calls.map(call => send<{ audit_id: string }>('/call-revisions', call)))
  },
}

export const settled = (audit: Audit) => audit.state === 'SUCCEEDED' || audit.state === 'FAILED'
