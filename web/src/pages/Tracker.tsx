import { useCallback, useEffect, useState } from 'react'
import type { DragEvent } from 'react'
import { Link, NavLink, useLocation, useSearchParams } from 'react-router-dom'
import { ago, api, EMAIL_KINDS, NOT_APPLIED, send, STATE_LABELS, when } from '../api'
import type {
  AppContact,
  AppEvent,
  AppInterview,
  AppState,
  Application,
  ApplicationDetail,
  JobDetail,
  MatchStatus,
  SavedJob,
  TrackerBoard,
} from '../api'
import { useToast } from '../toast'
import ApplyButton from '../tracker/ApplyButton'
import ReviewQueue from '../tracker/ReviewQueue'

const COLUMNS: { key: string; title: string; states: AppState[] }[] = [
  { key: 'saved', title: 'Saved', states: ['saved'] },
  { key: 'applying', title: 'Applying', states: ['applying'] },
  { key: 'applied', title: 'Applied', states: ['applied'] },
  { key: 'screening', title: 'Screening', states: ['screening'] },
  { key: 'interview', title: 'Interview', states: ['interview'] },
  { key: 'offer', title: 'Offer', states: ['offer'] },
  { key: 'closed', title: 'Closed', states: ['rejected', 'withdrawn', 'ghosted'] },
]
const ALL_STATES = Object.keys(STATE_LABELS) as AppState[]

function day(iso: string | null): string {
  if (!iso) return ''
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z').toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
  })
}


/** An ISO time as the value of a datetime-local input, in the browser's timezone. */
function toLocalInput(iso: string): string {
  const d = new Date(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function nextInterview(app: Application): AppInterview | null {
  const now = Date.now()
  return app.interviews.find((i) => new Date(i.at).getTime() >= now) ?? null
}

function Card({
  app,
  onOpen,
  onMove,
  onRemove,
  onChanged,
}: {
  app: Application
  onOpen: () => void
  onMove: (state: AppState) => void
  onRemove: () => void
  onChanged: () => void
}) {
  const iv = nextInterview(app)
  return (
    <li
      className="app-card"
      draggable
      onDragStart={(e) => e.dataTransfer.setData('text/app', String(app.id))}
    >
      <button className="job-title" onClick={onOpen}>
        {app.title}
      </button>
      <div className="muted small">
        <span className="strong">{app.company}</span>
        {app.applied_at && ` · applied ${day(app.applied_at)}`}
      </div>
      <div className="job-tags">
        {app.state === 'rejected' || app.state === 'withdrawn' || app.state === 'ghosted' ? (
          <span className={`pill state-pill state-${app.state}`}>{STATE_LABELS[app.state]}</span>
        ) : null}
        {iv && <span className="pill pill-ok">Interview {when(iv.at)}</span>}
        {app.follow_up_due && <span className="pill pill-warn">Follow up</span>}
        {app.review > 0 && (
          <Link to="/tracker/review" className="pill pill-bad">
            {app.review} to review
          </Link>
        )}
        {app.job_closed && <span className="pill">Posting closed</span>}
        {app.document && <span className="pill" title={app.document.title}>Resume v{app.document.id}</span>}
      </div>
      {app.state === 'applying' && (
        <ApplyButton jobId={app.job_id} url={app.url} state="applying" applicationId={app.id} onChange={onChanged} />
      )}
      <div className="card-foot">
        <select
          aria-label={`Status of ${app.title} at ${app.company}`}
          className="state-select"
          value={app.state}
          onChange={(e) => onMove(e.target.value as AppState)}
        >
          {ALL_STATES.map((s) => (
            <option key={s} value={s}>
              {STATE_LABELS[s]}
            </option>
          ))}
        </select>
        {NOT_APPLIED.includes(app.state) && <RemoveButton title={app.title} company={app.company} onClick={onRemove} />}
      </div>
    </li>
  )
}

function RemoveButton({ title, company, onClick }: { title: string; company: string; onClick: () => void }) {
  return (
    <button
      className="link danger"
      onClick={onClick}
      aria-label={`Remove ${title} at ${company} from the tracker`}
      title="Take it off your tracker and dismiss the job"
    >
      Remove
    </button>
  )
}

function SavedCard({
  job,
  onTracked,
  onRemove,
}: {
  job: SavedJob
  onTracked: (a: Application) => void
  onRemove: () => void
}) {
  return (
    <li className="app-card saved-job">
      <span className="strong">{job.title}</span>
      <div className="muted small">
        {job.company}
        {job.location && ` · ${job.location}`}
        {job.score !== null && ` · fit ${job.score}`}
      </div>
      <div className="actions">
        <ApplyButton jobId={job.job_id} url={job.url} state={null} applicationId={null} onChange={onTracked} />
        <Link to={`/jobs/${job.job_id}/tailor`} className="button-link">
          Tailor
        </Link>
        <RemoveButton title={job.title} company={job.company} onClick={onRemove} />
      </div>
    </li>
  )
}

function EventLine({ e, onUndo }: { e: AppEvent; onUndo: (e: AppEvent) => void }) {
  if (e.kind === 'status_change') {
    const who = e.source === 'email' ? ' from an email' : e.source === 'auto' ? ' (no reply)' : ''
    return (
      <li>
        <span className="muted small">{ago(e.created_at)}</span>{' '}
        {e.from_state ? `${STATE_LABELS[e.from_state as AppState] ?? e.from_state} → ` : ''}
        <span className="strong">{STATE_LABELS[e.to_state as AppState] ?? e.to_state}</span>
        {who}
        {e.can_undo && (
          <>
            {' '}
            <button className="link" onClick={() => onUndo(e)}>
              Undo
            </button>
          </>
        )}
      </li>
    )
  }
  if (e.kind === 'reminder') {
    return (
      <li>
        <span className="muted small">{ago(e.created_at)}</span> Follow-up reminder in your digest
      </li>
    )
  }
  return (
    <li>
      <span className="muted small">{ago(e.email_at ?? e.created_at)}</span>{' '}
      <span className="pill">{EMAIL_KINDS[e.classification] ?? 'Email'}</span>{' '}
      <span className="strong">{e.email_subject || '(no subject)'}</span>
      <div className="muted small">{e.email_from}</div>
      {e.email_snippet && <details className="small"><summary>Show email</summary><p className="pre">{e.email_snippet}</p></details>}
      {e.needs_review && e.resolution === '' && (
        <Link to="/tracker/review" className="small">
          Waiting for review
        </Link>
      )}
    </li>
  )
}

/** The posting's text as the app saved it, read when opened: useful before an interview, when
 * the posting itself may be gone. */
function Description({ jobId }: { jobId: number }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState('')

  function load() {
    setError('')
    api<JobDetail>(`/api/discovery/jobs/${jobId}`)
      .then((j) => setText(j.jd_text))
      .catch((err) => setError((err as Error).message))
  }

  return (
    <details className="drawer-h" onToggle={(e) => e.currentTarget.open && text === null && load()}>
      <summary>Job description</summary>
      {error ? (
        <p className="error small">{error}</p>
      ) : (
        <div className="jd">
          {text === null ? 'Loading…' : text || <span className="muted">No description saved for this job.</span>}
        </div>
      )}
    </details>
  )
}

function Panel({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const [app, setApp] = useState<ApplicationDetail | null>(null)
  const [notes, setNotes] = useState('')
  const [contacts, setContacts] = useState<AppContact[]>([])
  const [interviews, setInterviews] = useState<AppInterview[]>([])
  const [followUp, setFollowUp] = useState('')
  const [dirty, setDirty] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const show = useCallback((a: ApplicationDetail) => {
    setApp(a)
    setNotes(a.notes)
    setContacts(a.contacts)
    setInterviews(a.interviews.map((i) => ({ ...i, at: toLocalInput(i.at) })))
    setFollowUp(a.follow_up_at ? toLocalInput(a.follow_up_at).slice(0, 10) : '')
    setDirty(false)
  }, [])
  const load = useCallback(() => api<ApplicationDetail>(`/api/tracker/applications/${id}`).then(show), [id, show])

  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose])

  // Keep the board behind from scrolling along with the panel.
  useEffect(() => {
    document.body.classList.add('no-scroll')
    return () => document.body.classList.remove('no-scroll')
  }, [])

  useEffect(() => {
    api<ApplicationDetail>(`/api/tracker/applications/${id}`)
      .then(show)
      .catch((e) => setMsg({ ok: false, text: e.message }))
  }, [id, show])

  async function patch(body: Record<string, unknown>): Promise<boolean> {
    setMsg(null)
    try {
      await send('PATCH', `/api/tracker/applications/${id}`, body)
      await load()
      onChanged()
      return true
    } catch (err) {
      setMsg({ ok: false, text: (err as Error).message })
      return false
    }
  }

  async function save() {
    const bad = interviews.find((i) => !i.at)
    if (bad) return setMsg({ ok: false, text: 'Give every interview a date and time.' })
    const ok = await patch({
      notes,
      contacts: contacts.filter((c) => c.name.trim() || c.email.trim()),
      interviews: interviews.map((i) => ({ ...i, at: new Date(i.at).toISOString() })),
      follow_up_at: followUp ? new Date(`${followUp}T09:00`).toISOString() : null,
    })
    if (ok) setMsg({ ok: true, text: 'Saved.' })
  }

  async function undo(e: AppEvent) {
    await send('POST', `/api/tracker/events/${e.id}/undo`)
    await load()
    onChanged()
  }

  async function remove() {
    if (!confirm('Stop tracking this application? Its notes and timeline are deleted.')) return
    await send('DELETE', `/api/tracker/applications/${id}`)
    onChanged()
    onClose()
  }

  const edit = <T,>(setter: (v: T) => void) => (v: T) => {
    setter(v)
    setDirty(true)
  }
  const setC = edit(setContacts)
  const setI = edit(setInterviews)

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer card" onClick={(e) => e.stopPropagation()} aria-label="Application">
        {!app ? (
          <p className="muted">{msg?.text ?? 'Loading…'}</p>
        ) : (
          <>
            <div className="conn-head drawer-head">
              <div>
                <h2>{app.title}</h2>
                <div className="muted">
                  {app.company}
                  {app.location && ` · ${app.location}`}
                </div>
              </div>
              <button className="link" onClick={onClose} aria-label="Close">
                Close
              </button>
            </div>
            <div className="actions drawer-links">
              {app.url && (
                <a className="button-link" href={app.url} target="_blank" rel="noreferrer">
                  Open posting
                </a>
              )}
              <Link className="button-link" to={`/jobs/${app.job_id}/tailor`}>
                Tailor resume
              </Link>
            </div>
            <div className="row">
              <label>
                Status
                <select value={app.state} onChange={(e) => patch({ state: e.target.value })}>
                  {ALL_STATES.map((s) => (
                    <option key={s} value={s}>
                      {STATE_LABELS[s]}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Resume sent
                <select
                  value={app.document?.id ?? ''}
                  onChange={(e) => patch({ document_id: e.target.value ? Number(e.target.value) : null })}
                >
                  <option value="">Not recorded</option>
                  {app.documents.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.title} ({day(d.created_at)}){d.sent_at ? ', sent' : ''}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Follow up on
                <input
                  type="date"
                  value={followUp}
                  onChange={(e) => {
                    setFollowUp(e.target.value)
                    setDirty(true)
                  }}
                />
              </label>
            </div>
            {app.applied_at && <p className="muted small">Applied {day(app.applied_at)}. Last activity {ago(app.last_event_at)}.</p>}
            {app.follow_up_due && (
              <p className="result ok small">
                It's time to follow up.{' '}
                <button className="link" onClick={() => patch({ follow_up_at: null })}>
                  Done
                </button>
              </p>
            )}

            <Description jobId={app.job_id} />

            <h3>Interviews</h3>
            {interviews.map((iv, i) => (
              <div className="inline-row" key={i}>
                <input
                  type="datetime-local"
                  aria-label="Interview date and time"
                  value={iv.at}
                  onChange={(e) => setI(interviews.map((x, j) => (j === i ? { ...x, at: e.target.value } : x)))}
                />
                <input
                  placeholder="Round, e.g. Technical"
                  aria-label="Interview round"
                  value={iv.title}
                  onChange={(e) => setI(interviews.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)))}
                />
                <button className="link danger" onClick={() => setI(interviews.filter((_, j) => j !== i))}>
                  Remove
                </button>
              </div>
            ))}
            <button className="link" onClick={() => setI([...interviews, { at: '', title: '', note: '' }])}>
              Add an interview
            </button>

            <h3 className="drawer-h">Contacts</h3>
            {contacts.map((c, i) => (
              <div className="inline-row" key={i}>
                <input
                  placeholder="Name"
                  aria-label="Contact name"
                  value={c.name}
                  onChange={(e) => setC(contacts.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))}
                />
                <input
                  placeholder="Email"
                  aria-label="Contact email"
                  value={c.email}
                  onChange={(e) => setC(contacts.map((x, j) => (j === i ? { ...x, email: e.target.value } : x)))}
                />
                <input
                  placeholder="Role, e.g. Recruiter"
                  aria-label="Contact role"
                  value={c.role}
                  onChange={(e) => setC(contacts.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)))}
                />
                <button className="link danger" onClick={() => setC(contacts.filter((_, j) => j !== i))}>
                  Remove
                </button>
              </div>
            ))}
            <button className="link" onClick={() => setC([...contacts, { name: '', email: '', role: '' }])}>
              Add a contact
            </button>

            <label className="drawer-h">
              Notes
              <textarea
                rows={4}
                value={notes}
                onChange={(e) => {
                  setNotes(e.target.value)
                  setDirty(true)
                }}
              />
            </label>
            <div className="actions">
              <button className="primary" onClick={save} disabled={!dirty}>
                Save
              </button>
              {msg && <span className={msg.ok ? 'ok' : 'error'}>{msg.text}</span>}
            </div>

            <h3 className="drawer-h">Timeline</h3>
            <ul className="timeline">
              {app.events.map((e) => (
                <EventLine key={e.id} e={e} onUndo={undo} />
              ))}
            </ul>
            <button className="link danger" onClick={remove}>
              Stop tracking
            </button>
          </>
        )}
      </aside>
    </div>
  )
}

export default function TrackerPage() {
  const [board, setBoard] = useState<TrackerBoard | null>(null)
  const [error, setError] = useState('')
  const [over, setOver] = useState<string | null>(null)
  const [params, setParams] = useSearchParams()
  const reviewing = useLocation().pathname.endsWith('/review')
  const toast = useToast()
  const open = params.get('app') ? Number(params.get('app')) : null
  const close = useCallback(() => setParams({}), [setParams])

  const load = useCallback(
    () =>
      api<TrackerBoard>('/api/tracker/board')
        .then(setBoard)
        .catch((err) => setError((err as Error).message)),
    [],
  )

  useEffect(() => {
    load()
  }, [load])

  async function move(app: Application, state: AppState) {
    if (state === app.state || !board) return
    // Move the card at once; the server's answer (applied date, follow-up) replaces it.
    const before = board
    setBoard({ ...board, applications: board.applications.map((a) => (a.id === app.id ? { ...a, state } : a)) })
    try {
      await send('PATCH', `/api/tracker/applications/${app.id}`, { state })
      toast(`${app.title} moved to ${STATE_LABELS[state]}.`, {
        action: { label: 'Undo', run: () => send('PATCH', `/api/tracker/applications/${app.id}`, { state: app.state }).then(load) },
      })
      load()
    } catch (err) {
      setBoard(before)
      toast((err as Error).message, { kind: 'error' })
    }
  }

  /** Take a job not applied to yet off the board by dismissing it; Undo puts it back as it was. */
  async function remove(jobId: number, title: string, before: 'saved' | 'shown') {
    const setStatus = (status: MatchStatus) => send('PATCH', `/api/discovery/jobs/${jobId}`, { status })
    setBoard(
      (b) =>
        b && {
          ...b,
          applications: b.applications.filter((a) => a.job_id !== jobId),
          saved_jobs: b.saved_jobs.filter((j) => j.job_id !== jobId),
        },
    )
    try {
      await setStatus('dismissed')
      toast(`Removed ${title}. It's under Dismissed in Jobs.`, {
        action: {
          label: 'Undo',
          run: () =>
            setStatus(before)
              .then(load)
              .catch((err) => toast((err as Error).message, { kind: 'error' })),
        },
      })
    } catch (err) {
      toast((err as Error).message, { kind: 'error' })
      load()
    }
  }

  function drop(e: DragEvent, state: AppState) {
    e.preventDefault()
    setOver(null)
    const id = Number(e.dataTransfer.getData('text/app'))
    const app = board?.applications.find((a) => a.id === id)
    if (app) move(app, state)
  }

  const zone = (state: AppState) => ({
    onDragOver: (e: DragEvent) => {
      e.preventDefault()
      setOver(state)
    },
    onDragLeave: () => setOver(null),
    onDrop: (e: DragEvent) => drop(e, state),
  })

  const apps = board?.applications ?? []
  const active = apps.filter((a) => !['rejected', 'withdrawn', 'ghosted'].includes(a.state)).length

  return (
    <div className={`page ${reviewing ? '' : 'page-wide'}`}>
      <div className="page-head">
        <div>
          <h1>Tracker</h1>
          <p className="muted">
            Every application, from saved to offer. Replies in your job inbox move them along; drag a card or pick its
            status to move it yourself.
          </p>
        </div>
        {board && (
          <p className="muted small">
            {active} active · {apps.length} tracked
          </p>
        )}
      </div>
      <nav className="tabs page-tabs" aria-label="Tracker">
        <NavLink to="/tracker" end className={({ isActive }) => (isActive ? 'tab active' : 'tab')}>
          Board
        </NavLink>
        <NavLink to="/tracker/review" className={({ isActive }) => (isActive ? 'tab active' : 'tab')}>
          Emails to review
          {!!board?.review && <span className="badge badge-bad">{board.review}</span>}
        </NavLink>
      </nav>
      {reviewing ? (
        <ReviewQueue onChanged={load} />
      ) : (
        <>
          {error && <p className="result error">{error}</p>}
          {!board && !error && <p className="muted">Loading…</p>}
          {board && (
            <div className="board-jump" role="group" aria-label="Jump to a status">
              {COLUMNS.map((col) => {
                const n =
                  apps.filter((a) => col.states.includes(a.state)).length +
                  (col.key === 'saved' ? board.saved_jobs.length : 0)
                if (!n) return null
                return (
                  <button
                    key={col.key}
                    className="secondary"
                    onClick={() => document.getElementById(`column-${col.key}`)?.scrollIntoView({ behavior: 'smooth' })}
                  >
                    {col.title} <span className="muted">{n}</span>
                  </button>
                )
              })}
            </div>
          )}
          {board && (
            <div className="board">
              {COLUMNS.map((col) => {
                const cards = apps.filter((a) => col.states.includes(a.state))
                const saved = col.key === 'saved' ? board.saved_jobs : []
                const empty = cards.length + saved.length === 0
                return (
                  <section
                    key={col.key}
                    id={`column-${col.key}`}
                    className={`column ${empty && col.key !== 'saved' ? 'empty' : ''} ${col.states.length === 1 && over === col.states[0] ? 'drop' : ''}`}
                    {...(col.states.length === 1 ? zone(col.states[0]) : {})}
                  >
                    <h2>
                      {col.title} <span className="count">{cards.length + saved.length}</span>
                    </h2>
                    {col.key === 'closed' && (
                      <div className="drop-zones">
                        {col.states.map((s) => (
                          <div key={s} className={`drop-zone ${over === s ? 'drop' : ''}`} {...zone(s)}>
                            {STATE_LABELS[s]}
                          </div>
                        ))}
                      </div>
                    )}
                    <ul className="cards">
                      {cards.map((a) => (
                        <Card
                          key={a.id}
                          app={a}
                          onOpen={() => setParams({ app: String(a.id) })}
                          onMove={(s) => move(a, s)}
                          onRemove={() => remove(a.job_id, a.title, 'shown')}
                          onChanged={load}
                        />
                      ))}
                      {saved.map((j) => (
                        <SavedCard
                          key={`job-${j.job_id}`}
                          job={j}
                          onTracked={() => load()}
                          onRemove={() => remove(j.job_id, j.title, 'saved')}
                        />
                      ))}
                    </ul>
                    {col.key === 'saved' && empty && (
                      <p className="muted small">
                        Save jobs from <Link to="/jobs">Jobs</Link> to see them here.
                      </p>
                    )}
                  </section>
                )
              })}
            </div>
          )}
          {open && <Panel id={open} onClose={close} onChanged={load} />}
        </>
      )}
    </div>
  )
}
