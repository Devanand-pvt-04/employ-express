import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ago, api, send } from '../api'
import type { DiscoveryStatus, JobDetail, JobItem, JobPage, MatchStatus, ParsedJD, Reason } from '../api'
import ApplyButton from '../tracker/ApplyButton'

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
  ['adzuna', 'Adzuna search'],
  ['jooble', 'Jooble search'],
  ['himalayas', 'Himalayas search'],
]
const MODES: Record<string, string> = { remote: 'Remote', hybrid: 'Hybrid', onsite: 'On-site' }
const PAGE = 50
const MIN_SCORES = [
  [0, 'Any score'],
  [40, '40+'],
  [60, '60+'],
  [80, '80+'],
] as const

function ScoreBadge({ job }: { job: JobItem }) {
  if (job.score === null) return <span className="score score-none" title="Not scored yet">–</span>
  if (job.filtered)
    return (
      <span className="score score-out" title={`Ruled out by your preferences (it would score ${job.score})`}>
        Out
      </span>
    )
  const level = job.score >= 70 ? 'high' : job.score >= 45 ? 'mid' : 'low'
  const how = job.score_source === 'ai' ? 'from the AI’s reading of the description' : 'from keywords in the text'
  return (
    <span className={`score score-${level}`} title={`Fit score ${job.score} of 100, ${how}`}>
      {job.score}
    </span>
  )
}

function Reasons({ reasons, limit }: { reasons: Reason[]; limit?: number }) {
  const shown = limit ? reasons.slice(0, limit) : reasons
  if (!shown.length) return null
  return (
    <ul className="reasons">
      {shown.map((r, i) => (
        <li key={i} className={r.filter ? 'reason-out' : r.good ? 'reason-good' : 'reason-bad'}>
          {r.filter ? 'Ruled out: ' : ''}
          {r.text}
        </li>
      ))}
    </ul>
  )
}

function money(n: number, currency: string): string {
  if (currency === 'INR' && n >= 100000) return `${(n / 100000).toLocaleString(undefined, { maximumFractionDigits: 1 })} L`
  return n.toLocaleString()
}

function Parsed({ p }: { p: ParsedJD }) {
  const years =
    p.years_min !== null && p.years_max !== null
      ? `${p.years_min} to ${p.years_max} years`
      : p.years_min !== null
        ? `${p.years_min}+ years`
        : p.years_max !== null
          ? `up to ${p.years_max} years`
          : ''
  const pay = p.salary
    ? [p.salary.min, p.salary.max]
        .filter((x): x is number => x !== null)
        .map((x) => money(x, p.salary!.currency))
        .join(' to ') + ` ${p.salary.currency}${p.salary.period ? ' a ' + p.salary.period : ''}`
    : ''
  return (
    <dl className="parsed small">
      {p.required_skills.length > 0 && (
        <>
          <dt>Required</dt>
          <dd>{p.required_skills.join(', ')}</dd>
        </>
      )}
      {p.nice_to_have_skills.length > 0 && (
        <>
          <dt>Nice to have</dt>
          <dd>{p.nice_to_have_skills.join(', ')}</dd>
        </>
      )}
      {years && (
        <>
          <dt>Experience</dt>
          <dd>{years}</dd>
        </>
      )}
      {pay && (
        <>
          <dt>Pay</dt>
          <dd>{pay}</dd>
        </>
      )}
    </dl>
  )
}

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
  onTracked,
}: {
  job: JobItem
  onStatus: (job: JobItem, status: MatchStatus) => void
  onTracked: () => void
}) {
  const [detail, setDetail] = useState<JobDetail | null>(null)
  const [open, setOpen] = useState(false)

  async function toggle() {
    if (!open && !detail) setDetail(await api<JobDetail>(`/api/discovery/jobs/${job.id}`))
    setOpen(!open)
  }

  return (
    <li className={`job ${job.status === 'new' ? 'unread' : ''} ${job.filtered ? 'ruled-out' : ''}`}>
      <ScoreBadge job={job} />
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
          {job.via === 'explore' && (
            <span className="pill" title="From a company board you don't watch; its title fits one of your target roles">
              Found by exploring
            </span>
          )}
          {job.partial && (
            <span className="pill" title="Only the alert's snippet is known; the full description couldn't be read">
              Snippet only
            </span>
          )}
          {job.changed_at && <span className="pill">Updated {ago(job.changed_at)}</span>}
          {job.closed_at && <span className="pill pill-bad">Closed {ago(job.closed_at)}</span>}
          {job.score !== null && job.score_source === 'keywords' && !job.partial && (
            <span className="pill" title="The AI reads the most promising descriptions a few at a time; this one is scored on keywords for now">
              Keyword score
            </span>
          )}
        </div>
        <Reasons reasons={open ? job.reasons : job.reasons.filter((r) => r.kind !== 'place')} limit={open ? undefined : 3} />
        {open && detail && (
          <>
            {detail.parsed && <Parsed p={detail.parsed} />}
            <div className="jd">{detail.jd_text || <span className="muted">No description yet.</span>}</div>
          </>
        )}
      </div>
      <div className="fact-actions">
        <ApplyButton
          jobId={job.id}
          url={job.url}
          state={job.application_state}
          applicationId={job.application_id}
          onChange={onTracked}
        />
        <Link to={`/jobs/${job.id}/tailor`} className="button-link" title="A resume for this job, built from your fact bank">
          Tailor resume
        </Link>
        {job.url && !job.application_state && (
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

function FoundForYou({ status }: { status: DiscoveryStatus }) {
  const on = status.sources.filter((s) => s.enabled)
  if (!on.length && !status.explore?.enabled) {
    return (
      <p className="muted small">
        The app isn't looking for jobs on its own. Turn it on under <Link to="/preferences">Preferences</Link>.
      </p>
    )
  }
  const ex = status.explore
  return (
    <details className="small found-for-you">
      <summary className="muted">
        Found on its own: {ex?.jobs ?? 0} jobs in your inbox from{' '}
        {on.map((s) => s.label.replace(' (Y Combinator)', '')).join(', ')}
        {ex?.enabled && ` and ${ex.companies} company boards it explores`}.
      </summary>
      <ul>
        {status.sources.map((s) => (
          <li key={s.source}>
            <span className="strong">{s.label}</span>
            {': '}
            {!s.enabled ? (
              'off'
            ) : s.needs_key && !s.has_key ? (
              <>
                needs a free key on <Link to="/setup">Setup</Link>
              </>
            ) : s.last_run_at ? (
              <span className={s.last_ok === false ? 'error' : ''}>
                {ago(s.last_run_at)}, {s.last_message}
                {s.source !== 'startups' && ` ${s.added} jobs added so far.`}
              </span>
            ) : (
              'runs in the next hourly check'
            )}
          </li>
        ))}
        {ex && (
          <li>
            <span className="strong">Exploring</span>: {ex.companies} boards you don't watch are read daily, and
            postings that fit your target roles join your inbox. {ex.startups_with_board} of {ex.startups_listed}{' '}
            listed startups have a board the app can read.
          </li>
        )}
      </ul>
    </details>
  )
}

export default function JobsPage() {
  const [view, setView] = useState<View>('inbox')
  const [q, setQ] = useState('')
  const [site, setSite] = useState('')
  const [rolesOnly, setRolesOnly] = useState(false)
  const [sort, setSort] = useState<'score' | 'newest'>('score')
  const [minScore, setMinScore] = useState(0)
  const [showOut, setShowOut] = useState(false)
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
        sort,
        min_score: String(minScore),
        show_filtered: String(showOut),
        limit: String(PAGE),
        offset: String(offset),
      }).toString(),
    [view, q, site, rolesOnly, closed, sort, minScore, showOut],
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
            New postings from your <Link to="/preferences?tab=companies">watched companies</Link>, your job alert
            emails, and what the app finds on its own: daily job-site searches and the boards of companies it comes
            across. Checked every hour and scored from 0 to 100 against your <Link to="/preferences">preferences</Link>{' '}
            and skills. The best new ones go out in your daily digest.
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
      {status && <FoundForYou status={status} />}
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
        <select aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value as 'score' | 'newest')}>
          <option value="score">Best match first</option>
          <option value="newest">Newest first</option>
        </select>
        <select aria-label="Minimum score" value={minScore} onChange={(e) => setMinScore(Number(e.target.value))}>
          {MIN_SCORES.map(([value, label]) => (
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
          <input type="checkbox" checked={showOut} onChange={(e) => setShowOut(e.target.checked)} />
          Show ruled out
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
              <JobRow key={job.id} job={job} onStatus={setJobStatus} onTracked={load} />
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
