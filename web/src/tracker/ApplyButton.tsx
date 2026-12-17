import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, send, STATE_LABELS } from '../api'
import type { Application, AppState, SavedDocument } from '../api'

/**
 * "Apply" opens the original posting and marks the job Applying; after submitting there, the
 * user confirms Applied and picks the resume version they sent (APP-1, TAIL-5).
 */
export default function ApplyButton({
  jobId,
  url,
  state,
  applicationId,
  onChange,
}: {
  jobId: number
  url: string
  state: AppState | null
  applicationId: number | null
  onChange: (app: Application) => void
}) {
  const [confirming, setConfirming] = useState(false)
  const [docs, setDocs] = useState<SavedDocument[] | null>(null)
  const [docId, setDocId] = useState<number | ''>('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function apply() {
    if (url) window.open(url, '_blank', 'noopener')
    setError('')
    try {
      onChange(await send<Application>('POST', '/api/tracker/applications', { job_id: jobId, state: 'applying' }))
    } catch (err) {
      setError((err as Error).message)
    }
  }

  async function startConfirm() {
    setConfirming(true)
    const list = await api<SavedDocument[]>(`/api/tailor/documents?job_id=${jobId}`).catch(() => [])
    setDocs(list)
    setDocId(list[0]?.id ?? '')
  }

  async function confirm() {
    setBusy(true)
    setError('')
    try {
      const app = await send<Application>('POST', '/api/tracker/applications', {
        job_id: jobId,
        state: 'applied',
        document_id: docId === '' ? null : docId,
      })
      setConfirming(false)
      onChange(app)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (state && state !== 'saved' && state !== 'applying') {
    return (
      <Link to={`/tracker?app=${applicationId}`} className={`pill state-pill state-${state}`} title="Open in the tracker">
        {STATE_LABELS[state]}
      </Link>
    )
  }
  if (confirming) {
    return (
      <div className="apply-confirm">
        {docs === null ? (
          <span className="muted small">Loading…</span>
        ) : docs.length ? (
          <label className="small">
            Resume you sent
            <select value={docId} onChange={(e) => setDocId(e.target.value ? Number(e.target.value) : '')}>
              {docs.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.title} ({new Date(d.created_at).toLocaleDateString()})
                </option>
              ))}
              <option value="">Another resume</option>
            </select>
          </label>
        ) : (
          <span className="muted small">No tailored version saved for this job.</span>
        )}
        <div className="actions">
          <button className="primary" onClick={confirm} disabled={busy}>
            {busy ? 'Saving…' : 'Mark applied'}
          </button>
          <button className="secondary" onClick={() => setConfirming(false)}>
            Cancel
          </button>
        </div>
        {error && <span className="error small">{error}</span>}
      </div>
    )
  }
  return (
    <>
      {state === 'applying' ? (
        <button className="primary" onClick={startConfirm} title="You submitted the application on the site">
          I applied
        </button>
      ) : (
        <button
          className="primary"
          onClick={apply}
          title={url ? 'Opens the posting and marks the job Applying. You submit it yourself.' : 'Marks the job Applying'}
        >
          Apply
        </button>
      )}
      {error && <span className="error small">{error}</span>}
    </>
  )
}
