import { useEffect, useState } from 'react'
import type { ChangeEvent } from 'react'
import { Link } from 'react-router-dom'
import { ago, api, send, upload } from '../api'
import type { CoachAudit, CoachEdit, CoachIssue, CoachStatus } from '../api'

const SECTIONS = ['Headline', 'About', 'Experience', 'Skills', 'Location', 'Education']

function Copy({ text }: { text: string }) {
  const [done, setDone] = useState(false)
  return (
    <button
      className="secondary"
      onClick={async () => {
        await navigator.clipboard.writeText(text)
        setDone(true)
        setTimeout(() => setDone(false), 1500)
      }}
    >
      {done ? 'Copied' : 'Copy'}
    </button>
  )
}

function Edit({ edit, onApplied }: { edit: CoachEdit; onApplied: (applied: boolean) => void }) {
  return (
    <li className={`coach-edit ${edit.applied_at ? 'applied' : ''}`}>
      <div className="conn-head">
        <h3>{edit.title}</h3>
        <label className="check small">
          <input type="checkbox" checked={!!edit.applied_at} onChange={(e) => onApplied(e.target.checked)} />
          Done on LinkedIn
        </label>
      </div>
      {edit.why && <p className="muted small">{edit.why}</p>}
      {edit.current && (
        <details className="small">
          <summary className="muted">Now on LinkedIn</summary>
          <p className="pre">{edit.current}</p>
        </details>
      )}
      {edit.suggested && (
        <div className="suggested">
          <p className="pre">{edit.suggested}</p>
          <Copy text={edit.suggested} />
        </div>
      )}
      {edit.fact_ids.length > 0 && (
        <p className="muted small">
          From {edit.fact_ids.length} {edit.fact_ids.length === 1 ? 'fact' : 'facts'} in your{' '}
          <Link to="/profile">fact bank</Link>.
        </p>
      )}
    </li>
  )
}

function Issue({ issue }: { issue: CoachIssue }) {
  const [done, setDone] = useState('')
  const [error, setError] = useState('')

  async function addSkills() {
    try {
      await send('POST', '/api/profile/facts', { kind: 'skill', title: 'From LinkedIn', tags: issue.add_skills })
      setDone(`Added ${issue.add_skills.length} skills to your fact bank as “From LinkedIn”. Remove any that aren't true.`)
    } catch (err) {
      setError((err as Error).message)
    }
  }

  async function addRole() {
    const p = issue.add_role
    if (!p) return
    try {
      await send('POST', '/api/profile/facts', {
        kind: 'role',
        title: p.title,
        org: p.company,
        location: p.location,
        start: p.start,
        end: p.end,
        current: p.current,
        text: p.description,
      })
      setDone('Added to your fact bank.')
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <li className="fact">
      <div className="fact-main small">
        <span>{issue.text}</span>
        {(issue.linkedin || issue.fact_bank) && (
          <dl className="parsed">
            {issue.linkedin && (
              <>
                <dt>LinkedIn</dt>
                <dd>{issue.linkedin}</dd>
              </>
            )}
            {issue.fact_bank && (
              <>
                <dt>Fact bank</dt>
                <dd>{issue.fact_bank}</dd>
              </>
            )}
          </dl>
        )}
        {done && <p className="ok">{done}</p>}
        {error && <p className="error">{error}</p>}
      </div>
      {!done && issue.add_skills.length > 0 && (
        <button className="link" onClick={addSkills} title="Only if you really have them">
          Add to fact bank
        </button>
      )}
      {!done && issue.add_role && (
        <button className="link" onClick={addRole} title="Only if it's true">
          Add to fact bank
        </button>
      )}
    </li>
  )
}

export default function CoachPage() {
  const [audit, setAudit] = useState<CoachAudit | null>(null)
  const [status, setStatus] = useState<CoachStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([api<CoachAudit | null>('/api/coach/audits/latest'), api<CoachStatus>('/api/coach/status')])
      .then(([a, s]) => {
        setAudit(a)
        setStatus(s)
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  async function onFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setBusy(true)
    setError('')
    try {
      const form = new FormData()
      form.append('file', file)
      setAudit(await upload<CoachAudit>('/api/coach/upload', form))
      setStatus(await api<CoachStatus>('/api/coach/status'))
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function refresh() {
    if (!audit) return
    setBusy(true)
    try {
      setAudit(await send<CoachAudit>('POST', `/api/coach/audits/${audit.id}/refresh`))
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function applied(edit: CoachEdit, value: boolean) {
    if (!audit) return
    try {
      setAudit(await send<CoachAudit>('PATCH', `/api/coach/audits/${audit.id}/edits/${edit.id}`, { applied: value }))
    } catch (err) {
      setError((err as Error).message)
    }
  }

  if (loading) return <p className="muted">Loading…</p>
  const done = audit ? audit.edits.filter((e) => e.applied_at).length : 0

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>LinkedIn coach</h1>
          <p className="muted">
            Upload your LinkedIn profile and get copy-paste edits built from your fact bank, checked against the jobs
            you save. The app never signs in to LinkedIn: you make every change yourself.
          </p>
        </div>
        <div className="actions">
          {audit && (
            <button className="secondary" onClick={refresh} disabled={busy} title="Uses the same upload">
              Check again
            </button>
          )}
          <label className={`button-link primary ${busy ? 'disabled' : ''}`}>
            {busy ? 'Reading…' : audit ? 'Upload a newer profile' : 'Upload profile'}
            <input type="file" accept=".pdf,.zip" onChange={onFile} hidden disabled={busy} />
          </label>
        </div>
      </div>
      {status?.reminder && <p className="result ok">{status.reminder}</p>}
      {error && <p className="result error">{error}</p>}

      <details className="card small" open={!audit}>
        <summary className="strong">How to get your profile file</summary>
        <p>Either of these works:</p>
        <ol>
          <li>
            <span className="strong">Profile PDF</span> (quickest): on LinkedIn open your profile, click{' '}
            <em>Resources</em> (or <em>More</em>), then <em>Save to PDF</em>.
          </li>
          <li>
            <span className="strong">Data export</span> (has all your skills): <em>Settings</em>, <em>Data privacy</em>,{' '}
            <em>Get a copy of your data</em>, pick <em>Profile</em>, <em>Positions</em>, <em>Skills</em> and{' '}
            <em>Education</em>. LinkedIn emails you a ZIP within minutes; upload it as it is.
          </li>
        </ol>
        <p className="muted">
          The file is read in memory. What was read from it is kept with the audit, so you can tick off edits as you
          make them.
        </p>
      </details>

      {audit && (
        <>
          <p className="muted small">
            Audit of your {audit.profile.source === 'pdf' ? 'profile PDF' : 'data export'} from{' '}
            {ago(audit.created_at)}: {done} of {audit.edits.length} edits done.
          </p>
          {audit.notes.length > 0 && (
            <ul className="warnings">
              {audit.notes.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
          <section className="card">
            <h2>Suggested edits</h2>
            {audit.edits.length === 0 && <p className="muted">Nothing to change. Your profile matches your facts.</p>}
            {SECTIONS.map((s) => {
              const edits = audit.edits.filter((e) => e.section === s)
              if (!edits.length) return null
              return (
                <div key={s} className="coach-section">
                  <h3 className="muted">{s}</h3>
                  <ul className="facts">
                    {edits.map((e) => (
                      <Edit key={e.id} edit={e} onApplied={(v) => applied(e, v)} />
                    ))}
                  </ul>
                </div>
              )
            })}
          </section>
          {audit.issues.length > 0 && (
            <section className="card">
              <h2>Fact bank, resume and LinkedIn disagree</h2>
              <p className="muted small">
                Fix whichever side is wrong: on LinkedIn, or in your <Link to="/profile">fact bank</Link>, which every
                resume is built from.
              </p>
              <ul className="facts">
                {audit.issues.map((i) => (
                  <Issue key={i.id} issue={i} />
                ))}
              </ul>
            </section>
          )}
          <section className="card">
            <h2>Skills your saved jobs ask for</h2>
            <p className="muted small">From {audit.jd_basis}.</p>
            {audit.jd_skills.length > 0 && (
              <table className="skills-table small">
                <thead>
                  <tr>
                    <th>Skill</th>
                    <th>Jobs</th>
                    <th>On LinkedIn</th>
                    <th>In your fact bank</th>
                  </tr>
                </thead>
                <tbody>
                  {audit.jd_skills.map((s) => (
                    <tr key={s.skill}>
                      <td>{s.skill}</td>
                      <td>{s.count}</td>
                      <td className={s.on_linkedin ? 'ok' : 'muted'}>{s.on_linkedin ? '✓' : '–'}</td>
                      <td className={s.in_fact_bank ? 'ok' : 'error'}>{s.in_fact_bank ? '✓' : 'skill gap'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
          <details className="card small">
            <summary className="strong">What was read from your profile</summary>
            <dl className="parsed">
              <dt>Headline</dt>
              <dd>{audit.profile.headline || '–'}</dd>
              <dt>Location</dt>
              <dd>{audit.profile.location || '–'}</dd>
              <dt>Positions</dt>
              <dd>
                {audit.profile.positions.map((p) => `${p.title} at ${p.company}`).join('; ') || '–'}
              </dd>
              <dt>Skills</dt>
              <dd>{audit.profile.skills.join(', ') || '–'}</dd>
              <dt>Education</dt>
              <dd>{audit.profile.education.join('; ') || '–'}</dd>
            </dl>
          </details>
        </>
      )}
    </div>
  )
}
