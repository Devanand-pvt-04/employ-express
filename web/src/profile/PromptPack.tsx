import { useState } from 'react'
import { send } from '../api'
import type { ApplyResult, ProposedChange, PromptReplyPreview } from '../api'
import { KIND_NAME, headline } from './facts'

type Props = { disabled: boolean; onSaved: (message: string) => Promise<void> }

const OP_LABEL = { add: 'Add', update: 'Change', delete: 'Delete' } as const

/** Export facts and target JDs for Claude, then bring Claude's edits back for approval (FB-4). */
export default function PromptPack({ disabled, onSaved }: Props) {
  const [goal, setGoal] = useState('')
  const [jds, setJds] = useState<string[]>([''])
  const [pack, setPack] = useState('')
  const [copied, setCopied] = useState(false)
  const [reply, setReply] = useState('')
  const [preview, setPreview] = useState<PromptReplyPreview | null>(null)
  const [keep, setKeep] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function build() {
    setBusy(true)
    setError('')
    try {
      const r = await send<{ text: string }>('POST', '/api/profile/prompt-pack', { goal, jds: jds.filter((j) => j.trim()) })
      setPack(r.text)
      setCopied(false)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(pack)
      setCopied(true)
    } catch {
      setError("Couldn't copy. Select the text and copy it yourself.")
    }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([pack], { type: 'text/markdown' }))
    const a = Object.assign(document.createElement('a'), { href: url, download: 'resume-prompt-pack.md' })
    a.click()
    URL.revokeObjectURL(url)
  }

  async function review() {
    setBusy(true)
    setError('')
    try {
      const p = await send<PromptReplyPreview>('POST', '/api/profile/prompt-pack/preview', { reply })
      setPreview(p)
      // Pre-tick changes without warnings; the user decides on the flagged ones.
      setKeep(new Set(p.changes.flatMap((c, i) => (c.warnings.length ? [] : [i]))))
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function apply() {
    if (!preview) return
    setBusy(true)
    setError('')
    try {
      const changes = preview.changes.filter((_, i) => keep.has(i))
      const r = await send<ApplyResult>('POST', '/api/profile/prompt-pack/apply', { changes })
      setPreview(null)
      setReply('')
      await onSaved(`Applied Claude's edits: ${r.added} added, ${r.updated} changed, ${r.deleted} deleted.`)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const toggle = (i: number, on: boolean) => {
    const next = new Set(keep)
    if (on) next.add(i)
    else next.delete(i)
    setKeep(next)
  }

  function describe(c: ProposedChange) {
    if (c.op === 'delete' && c.before) return <span className="strike">{headline(c.before)}</span>
    if (c.op === 'update' && c.before && c.after)
      return (
        <>
          <span className="strike">{headline(c.before)}</span>
          <br />
          {headline(c.after)}
        </>
      )
    return c.after ? headline(c.after) : ''
  }

  return (
    <section className="card">
      <h2>Improve with Claude</h2>
      <p className="muted small">
        Build a prompt with your facts and the jobs you're aiming for, paste it into Claude, answer its questions, then
        paste its reply here. You approve every change. Nothing is sent to Claude by this app.
      </p>
      <label>
        Your goal (optional)
        <input value={goal} placeholder="e.g. Move to a backend SDE 2 role at a product startup" onChange={(e) => setGoal(e.target.value)} />
      </label>
      {jds.map((jd, i) => (
        <label key={i}>
          <span className="label-row">
            Target job description {jds.length > 1 ? i + 1 : ''} (optional)
            {jds.length > 1 && (
              <button className="link danger small" onClick={() => setJds(jds.filter((_, j) => j !== i))}>
                Remove
              </button>
            )}
          </span>
          <textarea rows={4} value={jd} placeholder="Paste the job description" onChange={(e) => setJds(jds.map((x, j) => (j === i ? e.target.value : x)))} />
        </label>
      ))}
      <div className="actions">
        {jds.length < 5 && (
          <button className="secondary" onClick={() => setJds([...jds, ''])}>
            Add another job
          </button>
        )}
        <button className="primary" disabled={disabled || busy} onClick={build}>
          Build prompt
        </button>
      </div>
      {disabled && <p className="muted small">Add some facts first.</p>}

      {pack && (
        <div className="pack">
          <textarea readOnly rows={8} value={pack} aria-label="Prompt for Claude" />
          <div className="actions">
            <button className="primary" onClick={copy}>
              {copied ? 'Copied' : 'Copy'}
            </button>
            <button className="secondary" onClick={download}>
              Download .md
            </button>
            <a className="button-link" href="https://claude.ai/new" target="_blank" rel="noreferrer">
              Open Claude ↗
            </a>
          </div>
          <label>
            Claude's final reply
            <textarea rows={5} value={reply} placeholder="Paste Claude's reply with the JSON block" onChange={(e) => setReply(e.target.value)} />
          </label>
          <button className="primary" disabled={busy || reply.trim().length < 2} onClick={review}>
            Review changes
          </button>
        </div>
      )}

      {preview && (
        <div className="import-review">
          {preview.errors.length > 0 && (
            <ul className="warnings">
              {preview.errors.map((e, i) => (
                <li key={i}>{e}</li>
              ))}
            </ul>
          )}
          {preview.changes.length > 0 && <h3>Tick the changes to apply. Flagged ones need your check.</h3>}
          <ul className="facts review">
            {preview.changes.map((c, i) => (
              <li key={i} className="fact-group">
                <label className="check">
                  <input type="checkbox" checked={keep.has(i)} onChange={(e) => toggle(i, e.target.checked)} />
                  <span>
                    <span className="pill">
                      {OP_LABEL[c.op]} {KIND_NAME[(c.after ?? c.before)!.kind].toLowerCase()}
                    </span>{' '}
                    {describe(c)}
                    {c.reason && <span className="muted small"> ({c.reason})</span>}
                    {c.warnings.map((w, j) => (
                      <span key={j} className="flag small">
                        {w}
                      </span>
                    ))}
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <div className="actions">
            <button className="primary" disabled={busy || keep.size === 0} onClick={apply}>
              Apply {keep.size} changes
            </button>
            <button className="secondary" onClick={() => setPreview(null)}>
              Discard
            </button>
          </div>
        </div>
      )}
      {error && <p className="error small">{error}</p>}
    </section>
  )
}
