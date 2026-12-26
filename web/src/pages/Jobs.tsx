import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ago, api, dismissedText, NOT_APPLIED, send, STATE_LABELS } from '../api'
import type { Application, BulkResult, DiscoveryStatus, JobDetail, JobItem, JobPage, MatchStatus, ParsedJD } from '../api'
import { SkeletonLines } from '../components/Skeleton'
import { Reasons, ScoreBadge } from '../jobs/parts'
import { useToast } from '../toast'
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
// Touch screens don't get the keyboard shortcut hints.
const HAS_KEYBOARD = !window.matchMedia('(hover: none)').matches
const MIN_SCORES = [
  [0, 'Any score'],
  [40, '40+'],
  [60, '60+'],
  [80, '80+'],
] as const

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
  startOpen,
  active,
  selected,
  toggleSignal,
  onSelect,
  onFocus,
  onStatus,
  onTracked,
}: {
  job: JobItem
  startOpen: boolean
  active: boolean
  selected: boolean
  /** Bumped by the page (the o key) to open or close this row's details. */
  toggleSignal: number
  onSelect: (job: JobItem, on: boolean) => void
  onFocus: () => void
  onStatus: (job: JobItem, status: MatchStatus) => void
  onTracked: (job: JobItem, app: Application) => void
}) {
  const [detail, setDetail] = useState<JobDetail | null>(null)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')

  const toggle = useCallback(async () => {
    setError('')
    if (!open && !detail) {
      try {
        setDetail(await api<JobDetail>(`/api/discovery/jobs/${job.id}`))
      } catch (err) {
        setError((err as Error).message)
        return
      }
    }
    setOpen(!open)
  }, [open, detail, job.id])

  useEffect(() => {
    if (startOpen) toggle()
    // Only when the row first appears with ?open=<id>.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startOpen])

  useEffect(() => {
    if (toggleSignal) toggle()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toggleSignal])

  const classes = [
    'job',
    job.status === 'new' && !detail ? 'unread' : '',
    job.filtered ? 'ruled-out' : '',
    active ? 'active' : '',
    selected ? 'selected' : '',
  ]
  return (
    <li id={`job-${job.id}`} className={classes.filter(Boolean).join(' ')} onClick={onFocus}>
      <input
        type="checkbox"
        className="select-box"
        checked={selected}
        onChange={(e) => onSelect(job, e.target.checked)}
        aria-label={`Select ${job.title}`}
      />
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
                {s.label} ↗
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
            <span className="pill" title="Only the alert's snippet is known. Open the posting and save it with the browser extension to add the full description">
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
        {error && <p className="error small">{error}</p>}
        {open && detail && (
          <>
            {detail.parsed && <Parsed p={detail.parsed} />}
            <div className="jd">{detail.jd_text || <span className="muted">No description yet.</span>}</div>
          </>
        )}
      </div>
      <div className="row-actions">
        <ApplyButton
          jobId={job.id}
          url={job.url}
          state={job.application_state}
          applicationId={job.application_id}
          onChange={(app) => onTracked(job, app)}
        />
        <Link to={`/jobs/${job.id}/tailor`} className="button-link" title="A resume for this job, built from your fact bank">
          Tailor
        </Link>
        {job.status === 'saved' ? (
          <button className="link" onClick={() => onStatus(job, 'shown')} title="Remove from your saved jobs">
            Unsave
          </button>
        ) : (
          <button className="link" onClick={() => onStatus(job, 'saved')} title="Keep it in your tracker's Saved column">
            Save
          </button>
        )}
        {job.status === 'dismissed' ? (
          <button className="link" onClick={() => onStatus(job, 'shown')}>
            Restore
          </button>
        ) : (
          <button className="link danger" onClick={() => onStatus(job, 'dismissed')} title="Hide it from your inbox">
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
        The app isn't looking for jobs on its own. Turn it on in <Link to="/settings/search">Settings</Link>.
      </p>
    )
  }
  const ex = status.explore
  return (
    <details className="small found-for-you">
      <summary className="muted">
        Where jobs come from: your <Link to="/settings/companies">watched companies</Link>, your alert emails, and
        what the app finds on its own ({ex?.jobs ?? 0} so far from{' '}
        {on.map((s) => s.label.replace(' (Y Combinator)', '')).join(', ')}
        {ex?.enabled && ` and ${ex.companies} company boards it explores`}).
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
                needs a free key in <Link to="/settings/connections">Settings</Link>
              </>
            ) : s.last_run_at ? (
              <span className={s.last_ok === false ? 'error' : ''}>
                {ago(s.last_run_at)}, {s.last_message}
                {s.source !== 'startups' && s.source !== 'companies' && ` ${s.added} jobs added so far.`}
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
            listed companies have a board the app can read.
          </li>
        )}
      </ul>
    </details>
  )
}

/** Which jobs a view shows, so a status change can take the row out without a reload. */
function inView(view: View, status: MatchStatus): boolean {
  if (view === 'inbox') return status !== 'dismissed'
  if (view === 'saved') return status === 'saved'
  if (view === 'dismissed') return status === 'dismissed'
  return true
}

const DEFAULTS = { view: 'inbox', q: '', site: '', roles: '0', closed: '0', sort: 'score', min: '0', out: '0' }
type FilterKey = keyof typeof DEFAULTS

export default function JobsPage() {
  // Filters live in the address, so going to a job's tailored resume and back keeps them,
  // and a filtered list can be bookmarked.
  const [params, setParams] = useSearchParams()
  const get = (k: FilterKey) => params.get(k) ?? DEFAULTS[k]
  const view = (VIEWS.some((v) => v.value === get('view')) ? get('view') : 'inbox') as View
  const site = get('site')
  const rolesOnly = get('roles') === '1'
  const closed = get('closed') === '1'
  const sort = get('sort') === 'newest' ? 'newest' : 'score'
  const minScore = Number(get('min')) || 0
  const showOut = get('out') === '1'
  const openId = Number(params.get('open')) || null
  const [q, setQ] = useState(get('q'))

  const setFilter = useCallback(
    (k: FilterKey, v: string | boolean | number) => {
      const value = typeof v === 'boolean' ? (v ? '1' : '0') : String(v)
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          next.delete('open')
          if (value === DEFAULTS[k]) next.delete(k)
          else next.set(k, value)
          return next
        },
        { replace: true },
      )
    },
    [setParams],
  )

  // Typing searches after a short pause, without a history entry per key.
  useEffect(() => {
    const t = setTimeout(() => {
      if (q !== get('q')) setFilter('q', q)
    }, 300)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q])

  const [page, setPage] = useState<JobPage | null>(null)
  const [status, setStatus] = useState<DiscoveryStatus | null>(null)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const toast = useToast()

  const query = useCallback(
    (offset: number) =>
      new URLSearchParams({
        view,
        q: get('q'),
        site,
        roles_only: String(rolesOnly),
        include_closed: String(closed),
        sort,
        min_score: String(minScore),
        show_filtered: String(showOut),
        limit: String(PAGE),
        offset: String(offset),
      }).toString(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [params],
  )

  const load = useCallback(async () => {
    setError('')
    try {
      setPage(await api<JobPage>(`/api/discovery/jobs?${query(0)}`))
    } catch (e) {
      setError((e as Error).message)
    }
  }, [query])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    api<DiscoveryStatus>('/api/discovery/status').then(setStatus).catch(() => {})
  }, [])

  async function more() {
    if (!page) return
    const next = await api<JobPage>(`/api/discovery/jobs?${query(page.items.length)}`)
    setPage({ items: [...page.items, ...next.items], total: next.total })
  }

  /** Change a job's status in place, at once; on failure put it back. */
  async function setJobStatus(job: JobItem, s: MatchStatus, undoable = true) {
    const before = page
    const stays = inView(view, s)
    setPage((p) =>
      p && {
        items: stays ? p.items.map((j) => (j.id === job.id ? { ...j, status: s } : j)) : p.items.filter((j) => j.id !== job.id),
        total: stays ? p.total : p.total - 1,
      },
    )
    try {
      await send('PATCH', `/api/discovery/jobs/${job.id}`, { status: s })
    } catch (err) {
      setPage(before)
      toast((err as Error).message, { kind: 'error' })
      return
    }
    if (!undoable) return
    const undo = { label: 'Undo', run: () => setJobStatus({ ...job, status: s }, job.status, false).then(load) }
    if (s === 'dismissed') toast(dismissedText(job), { action: undo })
    else if (s === 'saved') toast(`Saved ${job.title}. It's in your tracker's Saved column.`, { action: undo })
    else if (job.status === 'dismissed') toast(`Restored ${job.title} to your inbox.`)
  }

  /** Applying keeps the job here; once applied to, it lives on the tracker only. */
  function tracked(job: JobItem, app: Application) {
    if (NOT_APPLIED.includes(app.state)) {
      load()
      return
    }
    setPage((p) => p && { items: p.items.filter((j) => j.id !== job.id), total: p.total - 1 })
    select(job, false)
    toast(`${job.title} moved to your tracker as ${STATE_LABELS[app.state]}.`, {
      action: {
        label: 'Undo',
        run: () =>
          send('PATCH', `/api/tracker/applications/${app.id}`, { state: job.application_state ?? 'applying' })
            .then(load)
            .catch((err) => toast((err as Error).message, { kind: 'error' })),
      },
    })
  }

  // --- selecting many jobs, and the keyboard ---
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [cursor, setCursor] = useState(-1)
  const [toggles, setToggles] = useState<Record<number, number>>({})
  const [showKeys, setShowKeys] = useState(false)
  const searchRef = useRef<HTMLInputElement>(null)
  const navigate = useNavigate()
  const items = page?.items ?? []

  // A new list (filters changed) starts with nothing selected and no row in focus.
  useEffect(() => {
    setSelected(new Set())
    setCursor(-1)
  }, [params])

  function select(job: JobItem, on: boolean) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (on) next.add(job.id)
      else next.delete(job.id)
      return next
    })
  }

  /** Change many jobs' status in one request; dismissing and saving can be undone. */
  async function bulk(ids: number[], s: MatchStatus, onlyNew = false, undoable = true) {
    const touched = items.filter((j) => ids.includes(j.id) && (!onlyNew || j.status === 'new') && j.status !== s)
    if (!touched.length) return
    const before = page
    const gone = new Set(touched.filter(() => !inView(view, s)).map((j) => j.id))
    setPage(
      (p) =>
        p && {
          items: p.items.filter((j) => !gone.has(j.id)).map((j) => (touched.some((t) => t.id === j.id) ? { ...j, status: s } : j)),
          total: p.total - gone.size,
        },
    )
    setSelected(new Set())
    try {
      await send<BulkResult>('POST', '/api/discovery/jobs/bulk', {
        job_ids: touched.map((j) => j.id),
        status: s,
        only_new: onlyNew,
      })
    } catch (err) {
      setPage(before)
      toast((err as Error).message, { kind: 'error' })
      return
    }
    if (!undoable) return
    const n = touched.length
    const label = `${n} ${n === 1 ? 'job' : 'jobs'}`
    const undo = {
      label: 'Undo',
      run: async () => {
        // Put each job back to what it was, one request per earlier status.
        const byStatus = new Map<MatchStatus, number[]>()
        for (const j of touched) byStatus.set(j.status, [...(byStatus.get(j.status) ?? []), j.id])
        await Promise.all(
          [...byStatus].map(([st, jobIds]) => send('POST', '/api/discovery/jobs/bulk', { job_ids: jobIds, status: st })),
        )
        await load()
      },
    }
    if (s === 'dismissed') toast(`Dismissed ${label}.`, { action: undo })
    else if (s === 'saved') toast(`Saved ${label} to your tracker.`, { action: undo })
    else if (onlyNew) toast(`Marked ${label} as read.`)
  }

  // Keyboard triage: j/k move, o opens, s saves, d dismisses, x selects, t tailors, / searches.
  const keys = useRef<(e: KeyboardEvent) => void>(() => {})
  keys.current = (e: KeyboardEvent) => {
    const el = e.target as HTMLElement
    if (e.metaKey || e.ctrlKey || e.altKey || el.closest('input, textarea, select, [contenteditable]')) {
      if (e.key === 'Escape' && el === searchRef.current) searchRef.current?.blur()
      return
    }
    const job = items[cursor]
    const move = (to: number) => {
      if (!items.length) return
      const i = Math.max(0, Math.min(items.length - 1, to))
      setCursor(i)
      document.getElementById(`job-${items[i].id}`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    }
    switch (e.key) {
      case 'j':
        move(cursor + 1)
        break
      case 'k':
        move(cursor - 1)
        break
      case 'o':
      case 'Enter':
        if (!job) return
        setToggles((t) => ({ ...t, [job.id]: (t[job.id] ?? 0) + 1 }))
        break
      case 's':
        if (!job) return
        setJobStatus(job, job.status === 'saved' ? 'shown' : 'saved')
        break
      case 'd':
        if (!job) return
        setJobStatus(job, job.status === 'dismissed' ? 'shown' : 'dismissed')
        // The next job slides into this place; keep the cursor in range.
        if (!inView(view, job.status === 'dismissed' ? 'shown' : 'dismissed')) setCursor(Math.min(cursor, items.length - 2))
        break
      case 'x':
        if (job) select(job, !selected.has(job.id))
        break
      case 't':
        if (job) navigate(`/jobs/${job.id}/tailor`)
        break
      case '/':
        searchRef.current?.focus()
        break
      case '?':
        setShowKeys((v) => !v)
        break
      case 'Escape':
        if (showKeys) setShowKeys(false)
        else setSelected(new Set())
        break
      default:
        return
    }
    e.preventDefault()
  }
  useEffect(() => {
    const on = (e: KeyboardEvent) => keys.current(e)
    window.addEventListener('keydown', on)
    return () => window.removeEventListener('keydown', on)
  }, [])

  async function runNow() {
    setRunning(true)
    try {
      const r = await send<{ message: string; new_jobs: number }>('POST', '/api/discovery/run')
      toast(`${r.message} ${r.new_jobs} new jobs.`)
      setStatus(await api<DiscoveryStatus>('/api/discovery/status'))
      await load()
    } catch (err) {
      toast((err as Error).message, { kind: 'error' })
    } finally {
      setRunning(false)
    }
  }

  const inbox = status?.inbox
  const extra = [site !== '', minScore > 0, rolesOnly, showOut, closed].filter(Boolean).length
  const filtered = extra > 0 || get('q') !== ''

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Jobs</h1>
          <p className="muted">
            Checked every hour and scored 0 to 100 against your <Link to="/settings/search">search settings</Link>.
          </p>
        </div>
        <div className="actions">
          <AddJob
            aiAvailable={!!status?.ai_available}
            onAdded={(job) => {
              const state = job.application_state
              toast(
                state && !NOT_APPLIED.includes(state)
                  ? `${job.title} at ${job.company} is already in your tracker as ${STATE_LABELS[state]}.`
                  : `Saved ${job.title} at ${job.company}.`,
              )
              load()
            }}
          />
          <button className="primary" onClick={runNow} disabled={running}>
            {running ? 'Checking…' : 'Check now'}
          </button>
        </div>
      </div>

      {inbox && !inbox.configured && (
        <p className="callout small">
          <span>
            Alert emails aren't read yet. <Link to="/settings/connections">Connect your job inbox</Link> to get LinkedIn,
            Naukri and other alerts here.
          </span>
        </p>
      )}
      {inbox?.last_ok === false && <p className="result error">Job inbox: {inbox.last_message}</p>}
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
      {status && <FoundForYou status={status} />}

      <div className="card filters">
        <div className="tabs" role="tablist">
          {VIEWS.map((v) => (
            <button
              key={v.value}
              role="tab"
              aria-selected={view === v.value}
              className={view === v.value ? 'tab active' : 'tab'}
              onClick={() => setFilter('view', v.value)}
            >
              {v.label}
            </button>
          ))}
        </div>
        <input
          ref={searchRef}
          type="search"
          placeholder={HAS_KEYBOARD ? 'Search title, company or place  ( / )' : 'Search title, company or place'}
          aria-label="Search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <select aria-label="Sort" value={sort} onChange={(e) => setFilter('sort', e.target.value)}>
          <option value="score">Best match first</option>
          <option value="newest">Newest first</option>
        </select>
        <details className="more-filters" open={extra > 0 || undefined}>
          <summary>More filters{extra > 0 && ` (${extra})`}</summary>
          <div className="more-filters-body">
            <select aria-label="Source" value={site} onChange={(e) => setFilter('site', e.target.value)}>
              {SITES.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
            <select aria-label="Minimum score" value={minScore} onChange={(e) => setFilter('min', Number(e.target.value))}>
              {MIN_SCORES.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
            <label className="check">
              <input type="checkbox" checked={rolesOnly} onChange={(e) => setFilter('roles', e.target.checked)} />
              Only my target roles
            </label>
            <label className="check">
              <input type="checkbox" checked={showOut} onChange={(e) => setFilter('out', e.target.checked)} />
              Show ruled out
            </label>
            <label className="check">
              <input type="checkbox" checked={closed} onChange={(e) => setFilter('closed', e.target.checked)} />
              Show closed
            </label>
            {filtered && (
              <button
                className="link"
                onClick={() => {
                  setQ('')
                  setParams(view === 'inbox' ? {} : { view }, { replace: true })
                }}
              >
                Clear filters
              </button>
            )}
          </div>
        </details>
      </div>

      {error && <p className="result error">{error}</p>}
      {!page && !error && (
        <section className="card">
          <SkeletonLines rows={5} />
        </section>
      )}
      {page && (
        <section className="card">
          {selected.size > 0 && (
            <div className="bulk-bar" role="toolbar" aria-label="Selected jobs">
              <strong>{selected.size} selected</strong>
              <button className="secondary" onClick={() => bulk([...selected], 'saved')}>
                Save
              </button>
              {view === 'dismissed' ? (
                <button className="secondary" onClick={() => bulk([...selected], 'shown')}>
                  Restore
                </button>
              ) : (
                <button className="secondary danger" onClick={() => bulk([...selected], 'dismissed')}>
                  Dismiss
                </button>
              )}
              <button className="secondary" onClick={() => bulk([...selected], 'shown', true)}>
                Mark read
              </button>
              <button className="link" onClick={() => setSelected(new Set())}>
                Clear
              </button>
            </div>
          )}
          {/* While jobs are selected the bar above takes this row's place, except on phones,
              where the bar sits at the bottom of the screen. */}
          <div className={selected.size > 0 ? 'list-head selecting' : 'list-head'}>
            {page.items.length > 0 && (
              <input
                type="checkbox"
                className="select-box"
                aria-label="Select all shown"
                checked={selected.size === page.items.length}
                onChange={(e) => setSelected(new Set(e.target.checked ? page.items.map((j) => j.id) : []))}
              />
            )}
            <span className="muted small">
              {page.total} {page.total === 1 ? 'job' : 'jobs'}
              {rolesOnly && ' matching your target roles'}
            </span>
            <span className="list-head-actions">
              {page.items.some((j) => j.status === 'new') && (
                <button
                  className="link small"
                  onClick={() => bulk(page.items.map((j) => j.id), 'shown', true)}
                  title="Mark every unread job shown here as read"
                >
                  Mark all read
                </button>
              )}
              <button className="link small muted-link" onClick={() => setShowKeys((v) => !v)} title="Keyboard shortcuts (?)">
                Shortcuts
              </button>
            </span>
          </div>
          {showKeys && (
            <div className="keys-help small">
              <span><kbd>j</kbd> <kbd>k</kbd> next, previous</span>
              <span><kbd>o</kbd> open details</span>
              <span><kbd>s</kbd> save</span>
              <span><kbd>d</kbd> dismiss</span>
              <span><kbd>x</kbd> select</span>
              <span><kbd>t</kbd> tailor resume</span>
              <span><kbd>/</kbd> search</span>
              <span><kbd>Esc</kbd> clear selection</span>
            </div>
          )}
          {page.items.length === 0 &&
            (filtered ? (
              <p className="muted">No jobs match these filters.</p>
            ) : view === 'inbox' ? (
              <p className="muted">
                Nothing here yet. Add companies to your <Link to="/settings/companies">watch list</Link>, set up job
                alerts, or add a job by its link.
              </p>
            ) : (
              <p className="muted">No {view} jobs.</p>
            ))}
          <ul className="jobs">
            {page.items.map((job, i) => (
              <JobRow
                key={job.id}
                job={job}
                startOpen={job.id === openId}
                active={i === cursor}
                selected={selected.has(job.id)}
                toggleSignal={toggles[job.id] ?? 0}
                onSelect={select}
                onFocus={() => setCursor(i)}
                onStatus={setJobStatus}
                onTracked={tracked}
              />
            ))}
          </ul>
          {page.items.length < page.total && (
            <button className="secondary" onClick={more}>
              Show more ({page.total - page.items.length} left)
            </button>
          )}
        </section>
      )}
    </div>
  )
}
