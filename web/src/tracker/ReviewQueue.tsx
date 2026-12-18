import { useCallback, useEffect, useState } from 'react'
import { ago, api, EMAIL_KINDS, send, STATE_LABELS } from '../api'
import type { AppChoice, AppState, ReviewItem, TrackerBoard } from '../api'

const ALL_STATES = Object.keys(STATE_LABELS) as AppState[]

function Item({ item, all, onDone }: { item: ReviewItem; all: AppChoice[]; onDone: () => void }) {
  const first = item.application?.id ?? item.candidates[0]?.id ?? ''
  const [appId, setAppId] = useState<number | ''>(first)
  const [state, setState] = useState<string>(item.suggested_state)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const suggested = new Set(item.candidates.map((c) => c.id))
  const others = all.filter((a) => !suggested.has(a.id))
  const current = all.find((a) => a.id === appId)

  async function act(action: 'accept' | 'ignore') {
    setBusy(true)
    setError('')
    try {
      await send('POST', `/api/tracker/review/${item.id}`, {
        action,
        application_id: appId === '' ? null : appId,
        state: action === 'accept' && state ? state : null,
      })
      onDone()
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  const why = !item.application_id
    ? "The app couldn't tell which application this is about."
    : item.confidence !== null && item.confidence < 0.85
      ? `The app is only ${Math.round((item.confidence ?? 0) * 100)}% sure what it means.`
      : 'It would move the status in a way the app doesn’t do on its own.'

  return (
    <li className="card review-item">
      <div className="conn-head">
        <span className="pill">{EMAIL_KINDS[item.classification] ?? 'Email'}</span>
        <span className="muted small">{ago(item.email_at ?? item.created_at)}</span>
      </div>
      <h3>{item.email_subject || '(no subject)'}</h3>
      <div className="muted small">{item.email_from}</div>
      {item.email_snippet && <p className="pre small email-snippet">{item.email_snippet}</p>}
      <p className="muted small">{why}</p>
      <div className="row">
        <label>
          About
          <select value={appId} onChange={(e) => setAppId(e.target.value ? Number(e.target.value) : '')}>
            <option value="">Pick an application</option>
            {item.candidates.length > 0 && (
              <optgroup label="Likely">
                {item.candidates.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label}
                  </option>
                ))}
              </optgroup>
            )}
            <optgroup label={item.candidates.length ? 'Others' : 'Your applications'}>
              {others.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                </option>
              ))}
            </optgroup>
          </select>
        </label>
        <label>
          Move to
          <select value={state} onChange={(e) => setState(e.target.value)}>
            <option value="">Don’t change the status</option>
            {ALL_STATES.map((s) => (
              <option key={s} value={s}>
                {STATE_LABELS[s]}
              </option>
            ))}
          </select>
        </label>
      </div>
      {current && (
        <p className="muted small">
          Now: {STATE_LABELS[current.state as AppState] ?? current.state}
        </p>
      )}
      <div className="actions">
        <button className="primary" disabled={busy || appId === ''} onClick={() => act('accept')}>
          Accept
        </button>
        <button className="secondary" disabled={busy} onClick={() => act('ignore')}>
          Ignore
        </button>
        {error && <span className="error small">{error}</span>}
      </div>
    </li>
  )
}

/** Tracker › Emails to review: replies the app wasn't sure how to file. */
export default function ReviewQueue({ onChanged }: { onChanged: () => void }) {
  const [items, setItems] = useState<ReviewItem[] | null>(null)
  const [all, setAll] = useState<AppChoice[]>([])
  const [error, setError] = useState('')

  const load = useCallback(
    () =>
      Promise.all([api<ReviewItem[]>('/api/tracker/review'), api<TrackerBoard>('/api/tracker/board')])
        .then(([queue, board]) => {
          setItems(queue)
          setAll(board.applications.map((a) => ({ id: a.id, label: `${a.title} at ${a.company}`, state: a.state })))
        })
        .catch((err) => setError((err as Error).message)),
    [],
  )

  useEffect(() => {
    load()
  }, [load])

  return (
    <>
      <p className="muted small">
        Emails from your job inbox that look like they're about an application, but the app wasn't sure which one or
        what they mean. Accept to file them on the board, or ignore them.
      </p>
      {error && <p className="result error">{error}</p>}
      {items === null && !error && <p className="muted">Loading…</p>}
      {items?.length === 0 && <p className="muted card">Nothing to review. You're all caught up.</p>}
      <ul className="review-list">
        {items?.map((it) => (
          <Item
            key={it.id}
            item={it}
            all={all}
            onDone={() => {
              load()
              onChanged()
            }}
          />
        ))}
      </ul>
    </>
  )
}
