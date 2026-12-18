import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ago, api, send } from '../api'
import type { DigestPreview, MatchingStatus } from '../api'

function when(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z')
  return d.toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
}

/** The digest's state, a preview of the next one and a test send. Saved settings only. */
export default function DigestPanel({ dirty }: { dirty: boolean }) {
  const [s, setS] = useState<MatchingStatus | null>(null)
  const [preview, setPreview] = useState<DigestPreview | null>(null)
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!dirty) api<MatchingStatus>('/api/matching/status').then(setS).catch(() => {})
  }, [dirty])

  async function showPreview() {
    setPreview(preview ? null : await api<DigestPreview>('/api/matching/digest/preview'))
  }

  async function test() {
    setBusy(true)
    setResult(null)
    try {
      setResult(await send<{ ok: boolean; message: string }>('POST', '/api/matching/digest/test'))
    } catch (err) {
      setResult({ ok: false, message: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  if (!s) return null
  const missing = [!s.email_ready && 'email (SMTP)', !s.telegram_ready && 'Telegram'].filter(Boolean)
  return (
    <div className="digest-panel">
      <p className="small">
        {!s.next_digest_at ? (
          <>Digests are off. </>
        ) : s.digest_due ? (
          <>The next digest goes out with the next hourly run. </>
        ) : (
          <>Next digest around {when(s.next_digest_at)}, with the first hourly run after your time. </>
        )}
        {s.above_threshold} {s.above_threshold === 1 ? 'job is' : 'jobs are'} waiting for it.
        {s.digest_sent_at && (
          <span className={s.digest_ok ? 'muted' : 'error'}>
            {' '}
            Last one {ago(s.digest_sent_at)}: {s.digest_message}
          </span>
        )}
      </p>
      {missing.length > 0 && (
        <p className="muted small">
          Not connected yet: {missing.join(' and ')}. Connect them under <Link to="/settings/connections">Connections</Link>.
        </p>
      )}
      <div className="actions">
        <button className="secondary" onClick={showPreview} disabled={dirty}>
          {preview ? 'Hide preview' : 'Preview the next digest'}
        </button>
        <button className="secondary" onClick={test} disabled={busy || dirty}>
          {busy ? 'Sending…' : 'Send it now as a test'}
        </button>
        {dirty && <span className="muted small">Save first.</span>}
      </div>
      {result && <p className={`result ${result.ok ? 'ok' : 'error'}`}>{result.message}</p>}
      {preview && (
        <div className="jd">
          <strong>{preview.subject}</strong>
          {'\n\n'}
          {preview.text}
        </div>
      )}
    </div>
  )
}
