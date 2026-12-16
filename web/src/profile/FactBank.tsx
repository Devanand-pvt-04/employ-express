import { useState } from 'react'
import { send } from '../api'
import type { Fact, FactFields, FactKind } from '../api'
import FactForm from './FactForm'
import { KINDS, SOURCE_NAME, dates, emptyFact, fieldsOf, headline, shortDate } from './facts'

type Editing = { mode: 'edit'; id: number } | { mode: 'add'; kind: FactKind; parent: number | null } | null

type Props = { facts: Fact[]; onChange: () => Promise<void> }

export default function FactBank({ facts, onChange }: Props) {
  const [editing, setEditing] = useState<Editing>(null)
  const [error, setError] = useState('')

  const children = (id: number) => facts.filter((f) => f.parent_id === id)

  async function run(action: () => Promise<unknown>) {
    setError('')
    try {
      await action()
      await onChange()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  async function save(fact: FactFields, target: Exclude<Editing, null>) {
    if (target.mode === 'edit') {
      const { kind: _kind, ...rest } = fact
      await send('PATCH', `/api/profile/facts/${target.id}`, rest)
    } else {
      await send('POST', '/api/profile/facts', { ...fact, parent_id: target.parent })
    }
    setEditing(null)
    await onChange()
  }

  function remove(f: Fact) {
    const kids = children(f.id).length
    const extra = kids ? ` and its ${kids} achievement${kids > 1 ? 's' : ''}` : ''
    if (!window.confirm(`Delete "${headline(f).slice(0, 80)}"${extra}?`)) return
    run(() => send('DELETE', `/api/profile/facts/${f.id}`))
  }

  // A plain function, not a component, so open forms keep their state across re-renders.
  function row(f: Fact, nested = false) {
    if (editing?.mode === 'edit' && editing.id === f.id) {
      return (
        <li key={f.id} className={nested ? 'fact nested' : 'fact'}>
          <FactForm initial={fieldsOf(f)} onSave={(v) => save(v, editing)} onCancel={() => setEditing(null)} />
        </li>
      )
    }
    const when = dates(f)
    const meta = [f.location, when].filter(Boolean).join(' · ')
    return (
      <li key={f.id} className={`${nested ? 'fact nested' : 'fact'} ${f.in_resume ? '' : 'excluded'}`}>
        <div className="fact-main">
          <div className="fact-line">
            <span className={f.kind === 'achievement' ? '' : 'strong'}>{headline(f)}</span>
            {meta && <span className="muted small">{meta}</span>}
          </div>
          {f.kind !== 'achievement' && f.text && <p className="small">{f.text}</p>}
          {f.kind !== 'skill' && f.tags.length > 0 && <p className="muted small">Skills: {f.tags.join(', ')}</p>}
          <p className="muted small">
            {SOURCE_NAME[f.source]}
            {f.verified_at && ` · checked ${shortDate(f.verified_at)}`}
            {!f.in_resume && ' · left out of the resume'}
          </p>
        </div>
        <div className="fact-actions">
          <label className="check small" title="Include in the master resume">
            <input
              type="checkbox"
              checked={f.in_resume}
              onChange={(e) => run(() => send('PATCH', `/api/profile/facts/${f.id}`, { in_resume: e.target.checked }))}
            />
            In resume
          </label>
          <button className="link" onClick={() => setEditing({ mode: 'edit', id: f.id })}>
            Edit
          </button>
          <button className="link" title="Mark as still true" onClick={() => run(() => send('POST', `/api/profile/facts/${f.id}/verify`))}>
            Still true
          </button>
          <button className="link danger" onClick={() => remove(f)}>
            Delete
          </button>
        </div>
      </li>
    )
  }

  const adding = (kind: FactKind, parent: number | null) =>
    editing?.mode === 'add' && editing.kind === kind && editing.parent === parent

  const empty = KINDS.filter(
    ({ kind }) => !adding(kind, null) && !facts.some((f) => f.kind === kind && f.parent_id === null),
  )

  return (
    <>
      {error && <p className="error">{error}</p>}
      {KINDS.map(({ kind, label, add }) => {
        const top = facts.filter((f) => f.kind === kind && f.parent_id === null)
        if (top.length === 0 && !adding(kind, null)) return null
        return (
          <section className="card" key={kind}>
            <h2>{label}</h2>
            <ul className="facts">
              {top.map((f) => (
                <li key={f.id} className="fact-group">
                  <ul className="facts">
                    {row(f)}
                    {children(f.id).map((c) => row(c, true))}
                    {(kind === 'role' || kind === 'project') &&
                      (adding('achievement', f.id) ? (
                        <li className="fact nested">
                          <FactForm
                            initial={emptyFact('achievement')}
                            saveLabel="Add"
                            onSave={(v) => save(v, { mode: 'add', kind: 'achievement', parent: f.id })}
                            onCancel={() => setEditing(null)}
                          />
                        </li>
                      ) : (
                        <li className="fact nested">
                          <button className="link small" onClick={() => setEditing({ mode: 'add', kind: 'achievement', parent: f.id })}>
                            + Add an achievement
                          </button>
                        </li>
                      ))}
                  </ul>
                </li>
              ))}
            </ul>
            {adding(kind, null) ? (
              <FactForm
                initial={emptyFact(kind)}
                saveLabel="Add"
                onSave={(v) => save(v, { mode: 'add', kind, parent: null })}
                onCancel={() => setEditing(null)}
              />
            ) : (
              <button className="secondary" onClick={() => setEditing({ mode: 'add', kind, parent: null })}>
                {add}
              </button>
            )}
          </section>
        )
      })}
      {empty.length > 0 && (
        <section className="card">
          <h2>{facts.length ? 'Add more' : 'Your facts'}</h2>
          {!facts.length && <p className="muted small">Import a resume above, or add facts by hand.</p>}
          <div className="actions">
            {empty.map(({ kind, add }) => (
              <button key={kind} className="secondary" onClick={() => setEditing({ mode: 'add', kind, parent: null })}>
                {add}
              </button>
            ))}
          </div>
        </section>
      )}
    </>
  )
}
