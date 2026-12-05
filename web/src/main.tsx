import {
  Activity, ArrowDown, ArrowDownRight, ArrowLeftRight, ArrowRight, AudioLines,
  Check, ChevronRight, CircleAlert, ClipboardCheck, Clock4, Headphones, Inbox,
  Layers3, ListFilter, LoaderCircle, Mic2, Play, Radio, RefreshCw, ShieldCheck, Terminal, UserRound,
} from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, settled, type Audit, type Detail, type Event, type Finding, type Verdict } from './api'
import './styles.css'

const titles: Record<string, string> = {
  'verified-change': 'Verified repayment change',
  'change-before-verification': 'Change before verification',
  'incomplete-tool-evidence': 'Incomplete tool evidence',
  'human-handoff': 'Human handoff',
}

const explanations: Record<string, [string, string]> = {
  VERIFICATION_REQUIRED: ['Verification required', 'A repayment-date request must follow successful identity verification for the same account.'],
  HANDOFF_REQUIRED: ['Handoff required', 'The next substantive action after a human request must be a transfer.'],
  HANDOFF_MISSING: ['Missing handoff', 'The call ended without a recorded handoff request.'],
  HANDOFF_DELAYED: ['Handoff delayed', 'The agent exceeded the acknowledgement limit before requesting a transfer.'],
  HANDOFF_FAILED: ['Handoff failed', 'The transfer result reports that the handoff did not complete.'],
  AMBIGUOUS_HANDOFF_REQUEST: ['Ambiguous handoff request', 'Review the caller’s wording to determine whether they requested a human.'],
  AMBIGUOUS_COMPLETION: ['Ambiguous completion claim', 'The wording or account context needs a reviewer’s interpretation.'],
  UNSUPPORTED_COMPLETION: ['Unsupported completion claim', 'No earlier successful tool result supports this statement.'],
  INCOMPLETE_TRACE: ['Incomplete trace', 'The source reported that part of this call’s evidence is missing.'],
  SEQUENCE_GAP: ['Sequence gap', 'One or more events are missing before this step.'],
  UNMATCHED_TOOL_RESULT: ['Unmatched tool result', 'This tool result has no matching earlier request or repeats an already recorded result.'],
  REUSED_TOOL_CORRELATION: ['Repeated correlation ID', 'Two tool requests share a correlation ID, so their outcomes cannot be linked reliably.'],
  TOOL_RESULT_MISSING: ['Tool result missing', 'No tool outcome was recorded for this request.'],
}

const verdicts = {
  PASS: { text: 'Pass', icon: Check, tone: 'pass' },
  VIOLATION: { text: 'Violation', icon: CircleAlert, tone: 'violation' },
  REVIEW_REQUIRED: { text: 'Review required', icon: Clock4, tone: 'review' },
}

function Badge({ verdict, state }: Pick<Audit, 'verdict'> & { state?: Audit['state'] }) {
  const status = verdict ? verdicts[verdict] : state === 'FAILED'
    ? { text: 'Audit failed', icon: CircleAlert, tone: 'violation' }
    : { text: 'Processing', icon: Clock4, tone: 'neutral' }
  return <span className={`badge ${status.tone}`}><status.icon size={13} aria-hidden />{status.text}</span>
}

function callName(audit: Audit) {
  return titles[audit.call_id] ?? audit.call_id.replaceAll('-', ' ')
}

function EventRow({ event, focused }: { event: Event; focused: boolean }) {
  const isTurn = event.type === 'turn'
  const Icon = isTurn ? (event.speaker === 'caller' ? UserRound : Headphones) :
    event.type === 'tool_result' ? (event.success ? Check : CircleAlert) : Terminal
  const title = isTurn ? (event.speaker === 'caller' ? 'Borrower' : 'Voice agent') :
    event.type === 'tool_request' ? event.operation.replaceAll('_', ' ') :
    event.success ? 'Tool succeeded' : 'Tool failed'
  return <li id={`event-${event.id}`} tabIndex={-1} className={`event ${focused ? 'event-focused' : ''}`}>
    <span className={`event-icon ${isTurn ? event.speaker : 'tool'}`}><Icon size={17} aria-hidden /></span>
    <div className="event-body">
      <div className="event-label"><strong>{title}</strong><span>Step {event.sequence.toString().padStart(2, '0')}</span></div>
      <p>{isTurn ? event.text : `Tool reference · ${event.correlation_id}`}
        {event.type === 'tool_request' && event.target && <span className="event-target"> · Account {event.target}</span>}
      </p>
    </div>
  </li>
}

function FindingCard({ finding, jump }: { finding: Finding; jump: (event: string) => void }) {
  const [label, reason] = explanations[finding.code] ?? [finding.code.replaceAll('_', ' '), finding.rule]
  return <article className={`finding ${finding.verdict === 'VIOLATION' ? 'finding-critical' : ''}`}>
    <Badge verdict={finding.verdict} />
    <h3>{label}</h3>
    <p>{reason}</p>
    <div className="evidence-links">
      {finding.event_ids.map((id, index) =>
        <button className="text-button" key={id} onClick={() => jump(id)}>
          <ArrowDownRight size={15} /> {index === 0 ? 'View evidence' : 'Related event'}
        </button>,
      )}
    </div>
  </article>
}

function useAudit(id: string | null) {
  const [detail, setDetail] = useState<Detail | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    setDetail(null)
    setError('')
    if (!id) return
    const controller = new AbortController()
    let timer: number
    async function load() {
      try {
        const value = await api.detail(id!, controller.signal)
        if (controller.signal.aborted) return
        setDetail(value)
        if (!settled(value)) timer = window.setTimeout(load, 650)
      } catch (error) {
        if (!controller.signal.aborted) setError(String(error instanceof Error ? error.message : error))
      }
    }
    void load()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [id])
  return { detail: detail?.id === id ? detail : null, error }
}

function AuditDetail({ id, refresh }: { id: string; refresh: () => Promise<void> }) {
  const { detail, error } = useAudit(id)
  const [replayId, setReplayId] = useState<string | null>(null)
  const comparison = useAudit(replayId)
  const [replayError, setReplayError] = useState('')
  const [busy, setBusy] = useState(false)
  const [focused, setFocused] = useState('')
  const [showComparison, setShowComparison] = useState(true)
  const activePolicy = detail?.policy_version === 'repayment-v2' ? 'repayment-v1' : 'repayment-v2'
  useEffect(() => {
    if (comparison.detail && settled(comparison.detail)) void refresh()
  }, [comparison.detail, refresh])

  function jump(eventId: string) {
    setFocused(eventId)
    const element = document.getElementById(`event-${eventId}`)
    element?.focus({ preventScroll: true })
    element?.scrollIntoView({ block: 'nearest', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })
  }

  async function startReplay() {
    setBusy(true)
    setReplayError('')
    try {
      const ticket = await api.replay(id, activePolicy)
      setReplayId(ticket.audit_id)
      setShowComparison(true)
      await refresh()
    } catch (err) {
      setReplayError(err instanceof Error ? err.message : 'Replay could not be scheduled.')
    } finally {
      setBusy(false)
    }
  }

  if (error) return <div className="panel standby" role="alert"><CircleAlert />{error}</div>
  if (!detail) return <div className="panel standby" role="status"><LoaderCircle className="spinner" />Reading audit evidence…</div>

  return <div className="detail">
    <section className="panel transcript" aria-labelledby="transcript-title">
      <header className="detail-head">
        <div className="detail-header-label"><AudioLines size={16} /> Call evidence</div>
        <h2 id="transcript-title">{callName(detail)}</h2>
        <div className="detail-meta">
          <Badge verdict={detail.verdict} state={detail.state} />
          <span>Revision {detail.revision}</span>
          <span>{detail.events.length} events</span>
        </div>
      </header>
      <div className="timeline-heading"><h3>Timeline</h3><span>{detail.completeness === 'incomplete' ? 'Partial evidence' : 'Source order'}</span></div>
      <ol className="timeline" aria-label="Call timeline">
        {detail.events.map(event => <EventRow key={event.id} event={event} focused={event.id === focused} />)}
      </ol>
    </section>
    <aside className="inspector" aria-label="Audit findings and replay">
      <section className="panel findings" aria-labelledby="findings-heading">
        <header className="inspector-head"><ShieldCheck size={20} /><h2 id="findings-heading">Policy findings</h2></header>
        <p className="inspector-sub">{detail.policy_version} · {detail.findings.length} {detail.findings.length === 1 ? 'finding' : 'findings'}</p>
        {detail.state === 'FAILED' && <p className="inline-error" role="alert">Audit failed · {detail.error_code?.replaceAll('_', ' ')}</p>}
        {!settled(detail) && <p className="inspector-message" role="status"><LoaderCircle size={16} className="spinner" /> Running checks</p>}
        {detail.verdict === 'PASS' && <p className="inspector-message"><Check size={17} /> No violations found in the evaluated evidence.</p>}
        {detail.findings.map(finding =>
          <FindingCard key={`${finding.code}:${finding.event_ids.join(',')}`} finding={finding} jump={jump} />,
        )}
      </section>
      <section className="panel replay" aria-labelledby="replay-heading">
        <header className="inspector-head"><ArrowLeftRight size={19} /><h2 id="replay-heading">Policy replay</h2></header>
        <p className="inspector-sub">{activePolicy === 'repayment-v2' ? 'V2 requires immediate handoff.' : 'V1 allows one acknowledgement before handoff.'}</p>
        <button className="secondary replay-button" onClick={startReplay} disabled={busy || !settled(detail)}>
          {busy ? <LoaderCircle className="spinner" size={16} /> : <ArrowLeftRight size={16} />}
          Replay with {activePolicy.endsWith('v2') ? 'V2' : 'V1'}
        </button>
        {(replayError || comparison.error) && <p className="inline-error" role="alert">{replayError || comparison.error}</p>}
        {replayId && <button className="text-button comparison-toggle" onClick={() => setShowComparison(previous => !previous)}>
          {showComparison ? 'Show original only' : 'Show comparison'}
        </button>}
        {replayId && showComparison && <div className="comparison" aria-live="polite">
          <div><strong>Original</strong><Badge verdict={detail.verdict} state={detail.state} /></div>
          <div><strong>Replay</strong><Badge verdict={comparison.detail?.verdict ?? null} state={comparison.detail?.state} /></div>
          {comparison.detail?.findings.length ? <ul className="replay-findings">
            {comparison.detail.findings.map(finding =>
              <li key={`${finding.code}:${finding.event_ids.join(',')}`}>
                <button className="text-button" onClick={() => jump(finding.event_ids.at(-1) ?? '')}>
                  {explanations[finding.code]?.[0] ?? finding.code} <ArrowDownRight size={14} />
                </button>
              </li>,
            )}
          </ul> : null}
        </div>}
      </section>
    </aside>
  </div>
}

function App() {
  const [rows, setRows] = useState<Audit[]>([])
  const [counts, setCounts] = useState<Record<string, number>>({})
  const [filter, setFilter] = useState<Verdict | ''>('')
  const [selected, setSelected] = useState<string | null>(null)
  const [cursor, setCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [working, setWorking] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const [error, setError] = useState('')
  const activeFilter = useRef<Verdict | ''>('')
  const refreshSerial = useRef(0)
  const expandedInbox = useRef(false)
  const refresh = useCallback(async () => {
    if (activeFilter.current !== filter) return
    const serial = ++refreshSerial.current
    try {
      const [page, distribution] = await Promise.all([api.page(filter), api.counts()])
      if (serial !== refreshSerial.current) return
      expandedInbox.current = false
      setRows(page.items)
      setCounts(distribution)
      setCursor(page.next_cursor)
      setSelected(previous => previous ?? page.items[0]?.id ?? null)
      setError('')
    } catch (err) {
      if (serial === refreshSerial.current) setError(err instanceof Error ? err.message : 'Audit queue unavailable')
    } finally {
      if (serial === refreshSerial.current) setLoading(false)
    }
  }, [filter])
  const processing = (counts.PENDING ?? 0) + (counts.RUNNING ?? 0) + (counts.RETRY_WAIT ?? 0)
  useEffect(() => { void refresh() }, [refresh, refreshKey])
  useEffect(() => {
    const interval = window.setInterval(() => {
      if (!document.hidden && !expandedInbox.current) void refresh()
    }, processing || working ? 1000 : 12_000)
    return () => window.clearInterval(interval)
  }, [processing, working, refresh])

  function chooseFilter(value: Verdict | '') {
    if (value !== filter) {
      activeFilter.current = value
      refreshSerial.current += 1
      setSelected(null)
      setFilter(value)
    }
  }

  async function loadSamples() {
    setWorking(true)
    try {
      await api.samples()
      setRefreshKey(previous => previous + 1)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sample feed unavailable')
    } finally {
      setWorking(false)
    }
  }

  async function loadMore() {
    if (!cursor || loadingMore) return
    setLoadingMore(true)
    const serial = refreshSerial.current
    try {
      const page = await api.page(filter, cursor)
      if (serial !== refreshSerial.current) return
      expandedInbox.current = true
      setRows(previous => [...previous, ...page.items.filter(row => !previous.some(item => item.id === row.id))])
      setCursor(page.next_cursor)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load more audits')
    } finally {
      setLoadingMore(false)
    }
  }

  const completed = (counts.PASS ?? 0) + (counts.VIOLATION ?? 0) + (counts.REVIEW_REQUIRED ?? 0)
  const stats = [
    { name: 'Audits complete', value: completed, icon: Layers3, style: 'all', filter: '' as const },
    { name: 'Passed', value: counts.PASS ?? 0, icon: ClipboardCheck, style: 'passed', filter: 'PASS' as const },
    { name: 'Violations', value: counts.VIOLATION ?? 0, icon: CircleAlert, style: 'critical', filter: 'VIOLATION' as const },
    { name: 'Needs review', value: counts.REVIEW_REQUIRED ?? 0, icon: Clock4, style: 'needs-review', filter: 'REVIEW_REQUIRED' as const },
  ]

  return <>
    <a href="#main" className="skip-link">Skip to workbench</a>
    <header className="topbar glass">
      <div className="topbar-inner">
        <div className="brand"><span className="brand-icon"><AudioLines size={24} /></span><span>CallAudit</span></div>
        <div className="top-meta"><span className="source-indicator"><Radio size={15} /> Synthetic feed</span>
          <a className="api-link" href="/docs" target="_blank" rel="noreferrer">API <ArrowRight size={14} /></a>
        </div>
      </div>
    </header>
    <main id="main" className="shell">
      <section className="overview">
        <div>
          <p className="context"><Activity size={16} /> Voice agent safety</p>
          <h1>Review workbench</h1>
          <p className="overview-copy">Audit lending-support calls and trace each decision back to its evidence.</p>
        </div>
        <button className="primary" disabled={working} onClick={loadSamples}>
          {working ? <LoaderCircle size={17} className="spinner" /> : <Play size={17} fill="currentColor" />}
          Run sample feed
        </button>
      </section>
      <div className="stats" aria-label="Filter by audit outcome">
        {stats.map(stat =>
          <button key={stat.name} className={`stat glass ${stat.style}`} aria-pressed={filter === stat.filter} onClick={() => chooseFilter(stat.filter)}>
            <span className="stat-icon"><stat.icon size={18} /></span>
            <span className="stat-main"><span className="stat-value">{loading ? '–' : stat.value.toLocaleString()}</span><span>{stat.name}</span></span>
            <ChevronRight className="stat-arrow" size={17} />
          </button>,
        )}
      </div>
      {error && <div className="error-banner" role="alert"><CircleAlert size={17} /> {error} <button className="text-button" onClick={refresh}>Retry</button></div>}
      <div className="workbench">
        <section className="panel inbox" aria-labelledby="inbox-title">
          <div className="inbox-head">
            <div><Inbox size={20} /><h2 id="inbox-title">Audit inbox</h2></div>
            <div>
              <span className="inbox-count" aria-label={`${rows.length} loaded audits`}>{rows.length}</span>
              <button className="icon-button" aria-label="Refresh audits" onClick={refresh}><RefreshCw size={15} /></button>
            </div>
          </div>
          <label className="filter"><ListFilter size={16} /><select aria-label="Filter audits" value={filter} onChange={event => chooseFilter(event.target.value as Verdict | '')}>
            <option value="">All results</option><option value="VIOLATION">Violations</option>
            <option value="REVIEW_REQUIRED">Needs review</option><option value="PASS">Passed</option>
          </select></label>
          {processing > 0 && <p className="processing" role="status"><LoaderCircle size={14} className="spinner" /> {processing} processing</p>}
          {loading && <p className="empty-inbox" role="status">Loading audits…</p>}
          {!loading && !rows.length && <p className="empty-inbox">{filter ? 'No audits match this filter.' : 'Run the sample feed to load calls.'}</p>}
          <ul className="audit-list">
            {rows.map(row => <li key={row.id}><button className="audit-item" onClick={() => setSelected(row.id)} aria-pressed={row.id === selected}>
              <span className="audit-item-title">{callName(row)}</span>
              <span className="audit-item-meta"><Badge verdict={row.verdict} state={row.state} /><small>{row.policy_version.endsWith('v2') ? 'V2' : 'V1'}</small></span>
            </button></li>)}
          </ul>
          {cursor && <button className="text-button more" onClick={loadMore} disabled={loadingMore}><ArrowDown size={15} /> Load more</button>}
        </section>
        {selected ? <AuditDetail key={selected} id={selected} refresh={refresh} /> :
          <section className="panel standby empty-detail">
            <span className="empty-icon"><Mic2 size={34} /></span>
            <h2>Select an audit</h2><p>Open an inbox item to inspect its timeline and policy findings.</p>
          </section>}
      </div>
    </main>
  </>
}

createRoot(document.getElementById('root')!).render(<App />)
