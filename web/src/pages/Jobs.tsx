import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ago, api, send } from '../api'
import type { DiscoveryStatus, JobDetail, JobItem, JobPage, MatchStatus } from '../api'

type View = 'inbox' | 'saved' | 'dismissed' | 'all'
const VIEWS: { value: View; label: string }[] = [
  { value: 'inbox', label: 'Inbox' },
  { value: 'saved', label: 'Saved' },
  { value: 'dismissed', label: 'Dismissed' },
  { value: 'all', label: 'All' },
]
const SITES = [
  ['', 'All sources'],
  ['greenhouse', 'Greenhouse'],
  ['lever', 'Lever'],
  ['ashby', 'Ashby'],
  ['workable', 'Workable'],
  ['smartrecruiters', 'SmartRecruiters'],
  ['linkedin', 'LinkedIn alerts'],
  ['naukri', 'Naukri alerts'],
  ['indeed', 'Indeed alerts'],
  ['wellfound', 'Wellfound alerts'],
  ['instahyre', 'Instahyre alerts'],
  ['cutshort', 'Cutshort alerts'],
]
const MODES: Record<string, string> = { remote: 'Remote', hybrid: 'Hybrid', onsite: 'On-site' }
const PAGE = 50

function AddJob({ aiAvailable, onAdded }: { aiAvailable: boolean; onAdded: (job: JobDetail) => void }) {
  const [open, setOpen] = useState(false)
  const [f, setF] = useState({ url: '', title: '', company: '', location: '', jd_text: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const job = await send<JobDetail>('POST', '/api/discovery/jobs', f)
      setF({ url: '', title: '', company: '', location: '', jd_text: '' })
      setOpen(false)
      onAdded(job)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (!open)
    return (
      <button className="secondary" onClick={() => setOpen(true)}>
        Add a job
      </button>
    )
  const field = (key: keyof typeof f, label: string) => (
    <label>
      {label}
      <input value={f[key]} onChange={(e) => setF({ ...f, [key]: e.target.value })} />
    </label>
  )
  return (
    <form className="card add-job" onSubmit={submit}>
      <h2>Add a job</h2>
      <p className="muted small">
        Paste the posting's link. Company career pages and Greenhouse, Lever, Ashby, Workable or SmartRecruiters links
        are read for you. LinkedIn, Naukri and Indeed pages aren't, so paste the description too.
        {aiAvailable ? ' Title and company are read from the description when left blank.' : ''}
      </p>
      {field('url', 'Link')}
      <label>
        Job description (optional with a link)
        <textarea rows={6} value={f.jd_text} onChange={(e) => setF({ ...f, jd_text: e.target.value })} />
      </label>
      <div className="row">
        {field('title', 'Title')}
        {field('company', 'Company')}
        {field('location', 'Location')}
      </div>
      {error && <p className="result error">{error}</p>}
      <div className="actions">
        <button className="primary" disabled={busy || (!f.url.trim() && !f.jd_text.trim())}>
          {busy ? 'Adding…' : 'Add to saved jobs'}
        </button>
        <button type="button" className="secondary" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </form>
  )
}

function JobRow({
  job,
  onStatus,
}: {
  job: JobItem
  onStatus: (job: JobItem, status: MatchStatus) => void
}) {
  const [detail, setDetail] = useState<JobDetail | null>(null)
  const [open, setOpen] = useState(false)

  async function toggle() {
    if (!open && !detail) setDetail(await api<JobDetail>(`/api/discovery/jobs/${job.id}`))
    setOpen(!open)
  }

  return (
    <li className={`job ${job.status === 'new' ? 'unread' : ''}`}>
      <div className="job-main">
        <button className="job-title" onClick={toggle} aria-expanded={open}>
          {job.title}
        </button>
        <div className="muted small">
          <span className="strong">{job.company}</span>
          {job.location && ` · ${job.location}`}
          {job.work_mode &&
            !job.location.toLowerCase().includes(job.work_mode) &&
            ` · ${MODES[job.work_mode]}`}
          {` · found ${ago(job.first_seen)}`}
        </div>
        <div className="job-tags">
          {job.sources.map((s, i) =>
            s.url ? (
              <a key={i} className="pill" href={s.url} target="_blank" rel="noreferrer">
                {s.label}
              </a>
            ) : (
              <span key={i} className="pill">
                {s.label}
              </span>
            ),
          )}
          {job.partial && (
            <span className="pill" title="Only the alert's snippet is known; the full description couldn't be read">
              Snippet only
            </span>
          )}
          {job.changed_at && <span className="pill">Updated {ago(job.changed_at)}</span>}
          {job.closed_at && <span className="pill pill-bad">Closed {ago(job.closed_at)}</span>}
        </div>
        {open && detail && (
          <div className="jd">{detail.jd_text || <span className="muted">No description yet.</span>}</div>
        )}
      </div>
      <div className="fact-actions">
        {job.url && (
          <a className="button-link" href={job.url} target="_blank" rel="noreferrer">
            Open posting
          </a>
        )}
        {job.status === 'saved' ? (
          <button className="link" onClick={() => onStatus(job, 'shown')}>
            Unsave
          </button>
        ) : (
          <button className="link" onClick={() => onStatus(job, 'saved')}>
            Save
          </button>
        )}
        {job.status === 'dismissed' ? (
          <button className="link" onClick={() => onStatus(job, 'shown')}>
            Restore
          </button>
        ) : (
          <button className="link danger" onClick={() => onStatus(job, 'dismissed')}>
            Dismiss
          </button>
        )}
      </div>
    </li>
  )
}

export default function JobsPage() {
  const [view, setView] = useState<View>('inbox')
  const [q, setQ] = useState('')
  const [site, setSite] = useState('')
  const [rolesOnly, setRolesOnly] = useState(true)
  const [closed, setClosed] = useState(false)
  const [page, setPage] = useState<JobPage | null>(null)
  const [status, setStatus] = useState<DiscoveryStatus | null>(null)
  const [notice, setNotice] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)
  const [running, setRunning] = useState(false)

  const params = useCallback(
    (offset: number) =>
      new URLSearchParams({
        view,
        q,
        site,
        roles_only: String(rolesOnly),
        include_closed: String(closed),
        limit: String(PAGE),
        offset: String(offset),
      }).toString(),
    [view, q, site, rolesOnly, closed],
  )

  const load = useCallback(async () => {
    setPage(await api<JobPage>(`/api/discovery/jobs?${params(0)}`))
  }, [params])

  useEffect(() => {
    const t = setTimeout(() => load().catch((e) => setNotice({ kind: 'error', text: e.message })), 200)
    return () => clearTimeout(t)
  }, [load])

  useEffect(() => {
    api<DiscoveryStatus>('/api/discovery/status').then(setStatus).catch(() => {})
  }, [])

  async function more() {
    if (!page) return
    const next = await api<JobPage>(`/api/discovery/jobs?${params(page.items.length)}`)
    setPage({ items: [...page.items, ...next.items], total: next.total })
  }

  async function setJobStatus(job: JobItem, s: MatchStatus) {
    await send('PATCH', `/api/discovery/jobs/${job.id}`, { status: s })
    await load()
  }

  async function runNow() {
    setRunning(true)
    setNotice(null)
    try {
      const r = await send<{ message: string; new_jobs: number }>('POST', '/api/discovery/run')
      setNotice({ kind: 'ok', text: `${r.message} ${r.new_jobs} new jobs.` })
      setStatus(await api<DiscoveryStatus>('/api/discovery/status'))
      await load()
    } catch (err) {
      setNotice({ kind: 'error', text: (err as Error).message })
    } finally {
      setRunning(false)
    }
  }

  const inbox = status?.inbox

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Jobs</h1>
          <p className="muted">
            New postings from your <Link to="/preferences?tab=companies">watched companies</Link> and your job alert
            emails, checked every hour. Scores and the daily digest arrive in the next milestone.
          </p>
        </div>
        <div className="actions">
          <AddJob
            aiAvailable={!!status?.ai_available}
            onAdded={(job) => {
              setNotice({ kind: 'ok', text: `Saved ${job.title} at ${job.company}.` })
              load()
            }}
          />
          <button className="primary" onClick={runNow} disabled={running}>
            {running ? 'Checking…' : 'Check now'}
          </button>
        </div>
      </div>

      {inbox && (
        <p className="muted small">
          {inbox.configured ? (
            <>
              Job inbox read {ago(inbox.last_run_at)}
              {inbox.last_message && `: ${inbox.last_message}`}
            </>
          ) : (
            <>
              Alert emails aren't read yet: connect your job inbox on <Link to="/setup">Setup</Link>.
            </>
          )}
        </p>
      )}
      {inbox?.last_ok === false && <p className="result error">{inbox.last_message}</p>}
      {inbox && inbox.unparsed.length > 0 && (
        <details className="result error">
          <summary>{inbox.unparsed.length} alert emails couldn't be read</summary>
          <ul className="small">
            {inbox.unparsed.map((u, i) => (
              <li key={i}>
                {u.subject} <span className="muted">({u.from})</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      {notice && (
        <p className={`result ${notice.kind}`} role="status">
          {notice.text}
        </p>
      )}

      <div className="card filters">
        <div className="tabs" role="tablist">
          {VIEWS.map((v) => (
            <button
              key={v.value}
              role="tab"
              aria-selected={view === v.value}
              className={view === v.value ? 'tab active' : 'tab'}
              onClick={() => setView(v.value)}
            >
              {v.label}
            </button>
          ))}
        </div>
        <input placeholder="Search title, company or place" aria-label="Search" value={q} onChange={(e) => setQ(e.target.value)} />
        <select aria-label="Source" value={site} onChange={(e) => setSite(e.target.value)}>
          {SITES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <label className="check">
          <input type="checkbox" checked={rolesOnly} onChange={(e) => setRolesOnly(e.target.checked)} />
          Only my target roles
        </label>
        <label className="check">
          <input type="checkbox" checked={closed} onChange={(e) => setClosed(e.target.checked)} />
          Show closed
        </label>
      </div>

      {!page && <p className="muted">Loading jobs…</p>}
      {page && (
        <section className="card">
          <p className="muted small">
            {page.total} {page.total === 1 ? 'job' : 'jobs'}
            {rolesOnly && ' matching your target roles (set them in Preferences)'}
          </p>
          {page.items.length === 0 && (
            <p className="muted">
              Nothing here yet. Add companies to your <Link to="/preferences?tab=companies">watch list</Link>, set up job
              alerts, or add a job by its link.
            </p>
          )}
          <ul className="jobs">
            {page.items.map((job) => (
              <JobRow key={job.id} job={job} onStatus={setJobStatus} />
            ))}
          </ul>
          {page.items.length < page.total && (
            <button className="secondary" onClick={more}>
              Show more
            </button>
          )}
        </section>
      )}
    </div>
  )
}
