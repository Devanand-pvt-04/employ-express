import { useState } from 'react'
import { send, upload } from '../api'
import type { ApplyResult, FactDraft, ImportPreview } from '../api'
import { KIND_NAME, dates, headline } from './facts'

type Props = { hasImported: boolean; onSaved: (message: string) => Promise<void> }

/** Upload a resume or LinkedIn PDF, review what was found, keep what's right (FB-1). */
export default function ImportPanel({ hasImported, onSaved }: Props) {
  const [file, setFile] = useState<File | null>(null)
  const [source, setSource] = useState<'resume' | 'linkedin'>('resume')
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  // Which drafts to keep: "i" for a fact, "i.j" for its achievement j.
  const [keep, setKeep] = useState<Set<string>>(new Set())
  const [useContact, setUseContact] = useState(true)
  const [replace, setReplace] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function read() {
    if (!file) return
    setBusy(true)
    setError('')
    setPreview(null)
    try {
      const form = new FormData()
      form.append('file', file)
      form.append('source', source)
      const p = await upload<ImportPreview>('/api/profile/import', form)
      setPreview(p)
      const all = new Set<string>()
      p.facts.forEach((f, i) => {
        all.add(String(i))
        f.children.forEach((_, j) => all.add(`${i}.${j}`))
      })
      setKeep(all)
      setReplace(hasImported)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function toggle(key: string, on: boolean) {
    const next = new Set(keep)
    if (on) next.add(key)
    else next.delete(key)
    // A fact's achievements follow it.
    if (!key.includes('.')) {
      preview?.facts[Number(key)].children.forEach((_, j) => (on ? next.add(`${key}.${j}`) : next.delete(`${key}.${j}`)))
    }
    setKeep(next)
  }

  const chosen = (): FactDraft[] =>
    (preview?.facts ?? [])
      .map((f, i) => ({ ...f, children: f.children.filter((_, j) => keep.has(`${i}.${j}`)) }))
      .filter((_, i) => keep.has(String(i)))

  async function save() {
    if (!preview) return
    setBusy(true)
    setError('')
    try {
      const r = await send<ApplyResult>('POST', '/api/profile/import/apply', {
        source: preview.source,
        contact: useContact ? preview.contact : null,
        facts: chosen(),
        replace_imported: replace,
      })
      setPreview(null)
      setFile(null)
      const removed = r.deleted ? ` and removed ${r.deleted} from the earlier import` : ''
      await onSaved(`Saved ${r.added} facts${removed}.`)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const count = chosen().reduce((n, f) => n + 1 + f.children.length, 0)
  const c = preview?.contact

  return (
    <section className="card">
      <h2>Import a resume</h2>
      <p className="muted small">
        Upload your resume (PDF or Word) or your LinkedIn profile PDF (on LinkedIn: your profile, Resources, Save to
        PDF). The AI model reads it into facts; you check them before anything is saved. The file itself isn't kept.
      </p>
      <div className="import-row">
        <input
          type="file"
          accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          aria-label="Resume file"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
        <select value={source} aria-label="What the file is" onChange={(e) => setSource(e.target.value as 'resume' | 'linkedin')}>
          <option value="resume">My resume</option>
          <option value="linkedin">LinkedIn profile PDF</option>
        </select>
        <button className="primary" disabled={!file || busy} onClick={read}>
          {busy && !preview ? 'Reading… (up to a minute)' : 'Read file'}
        </button>
      </div>
      {error && <p className="error small">{error}</p>}

      {preview && c && (
        <div className="import-review">
          {preview.warnings.length > 0 && (
            <ul className="warnings">
              {preview.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          )}
          <h3>Found {preview.facts.length} items. Untick anything that's wrong; you can edit the rest after saving.</h3>
          <label className="check">
            <input type="checkbox" checked={useContact} onChange={(e) => setUseContact(e.target.checked)} />
            Use the contact details:{' '}
            {[c.full_name, c.headline, c.email, c.phone, c.location].filter(Boolean).join(' · ') || 'none found'}
          </label>
          <ul className="facts review">
            {preview.facts.map((f, i) => (
              <li key={i} className="fact-group">
                <label className="check">
                  <input type="checkbox" checked={keep.has(String(i))} onChange={(e) => toggle(String(i), e.target.checked)} />
                  <span>
                    <span className="pill">{KIND_NAME[f.kind]}</span> <strong>{headline(f)}</strong>{' '}
                    <span className="muted small">{[f.location, dates(f)].filter(Boolean).join(' · ')}</span>
                  </span>
                </label>
                {f.children.map((ch, j) => (
                  <label key={j} className="check nested">
                    <input
                      type="checkbox"
                      checked={keep.has(`${i}.${j}`)}
                      disabled={!keep.has(String(i))}
                      onChange={(e) => toggle(`${i}.${j}`, e.target.checked)}
                    />
                    <span className="small">{headline(ch)}</span>
                  </label>
                ))}
              </li>
            ))}
          </ul>
          {hasImported && (
            <label className="check">
              <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
              Replace the facts from my earlier import (facts you added or got from Claude stay)
            </label>
          )}
          <div className="actions">
            <button className="primary" disabled={busy || count === 0} onClick={save}>
              Save {count} facts
            </button>
            <button className="secondary" onClick={() => setPreview(null)}>
              Discard
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
