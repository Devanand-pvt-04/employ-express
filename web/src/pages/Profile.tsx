import { useCallback, useEffect, useState } from 'react'
import { api, send } from '../api'
import type { Contact, Profile } from '../api'
import FactBank from '../profile/FactBank'
import ImportPanel from '../profile/ImportPanel'
import PromptPack from '../profile/PromptPack'

function ContactCard({ initial }: { initial: Contact }) {
  const [base, setBase] = useState(initial)
  const [c, setC] = useState(initial)
  const [status, setStatus] = useState('')
  const dirty = JSON.stringify(c) !== JSON.stringify(base)

  const field = (key: keyof Contact, label: string, type = 'text') => (
    <label>
      {label}
      <input type={type} value={c[key]} onChange={(e) => setC({ ...c, [key]: e.target.value })} />
    </label>
  )

  async function save() {
    try {
      const next = await send<Contact>('PUT', '/api/profile/contact', c)
      setBase(next)
      setC(next)
      setStatus('Saved.')
    } catch (err) {
      setStatus((err as Error).message)
    }
  }

  return (
    <section className="card">
      <h2>Resume header</h2>
      <div className="grid2">
        {field('full_name', 'Full name')}
        {field('headline', 'Headline, e.g. Backend engineer · Python, FastAPI')}
        {field('email', 'Email', 'email')}
        {field('phone', 'Phone', 'tel')}
        {field('location', 'Location')}
      </div>
      <label>
        Summary (optional)
        <textarea rows={3} value={c.summary} onChange={(e) => setC({ ...c, summary: e.target.value })} />
      </label>
      <div className="actions">
        <button className="primary" disabled={!dirty} onClick={save}>
          Save header
        </button>
        {status && <span className="muted small">{status}</span>}
      </div>
    </section>
  )
}

export default function ProfilePage() {
  const [profile, setProfile] = useState<Profile | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')

  const load = useCallback(
    () =>
      api<Profile>('/api/profile')
        .then(setProfile)
        .catch((e) => setError(e.message)),
    [],
  )
  useEffect(() => {
    load()
  }, [load])

  const saved = async (message: string) => {
    setNotice(message)
    await load()
  }

  if (error) return <p className="error">{error}</p>
  if (!profile) return <p className="muted">Loading profile…</p>

  const facts = profile.facts
  const inResume = facts.some((f) => f.in_resume)

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Profile</h1>
          <p className="muted">
            Your fact bank: every true thing about your work. Tailored resumes and LinkedIn edits will only ever use
            what's here.
          </p>
        </div>
        <a
          className={`button-link primary ${inResume ? '' : 'disabled'}`}
          href={inResume ? '/api/profile/resume.pdf' : undefined}
          target="_blank"
          rel="noreferrer"
          aria-disabled={!inResume}
        >
          Master resume PDF
        </a>
      </div>
      {notice && (
        <p className="result ok" role="status">
          {notice}
        </p>
      )}
      <ImportPanel hasImported={facts.some((f) => f.source === 'resume' || f.source === 'linkedin')} onSaved={saved} />
      {/* Remounts with fresh values when an import changes the saved header. */}
      <ContactCard key={JSON.stringify(profile.contact)} initial={profile.contact} />
      <FactBank facts={facts} onChange={load} />
      <PromptPack disabled={facts.length === 0} onSaved={saved} />
    </div>
  )
}
