import { useCallback, useEffect, useState } from 'react'
import { api, send } from '../api'
import type { Connection, ConnectionKind, SetupStep } from '../api'
import ConnectionCard from '../components/ConnectionCard'

/** The checklist step whose test ticks itself, and the connection form that belongs in it. */
const FORM_FOR_STEP: Record<string, ConnectionKind> = {
  imap_test: 'imap',
  smtp_test: 'smtp',
  telegram_test: 'telegram',
  llm_test: 'llm',
  adzuna_key: 'adzuna',
  jooble_key: 'jooble',
}

function StepItem({
  step,
  conn,
  startOpen,
  onToggle,
  onConn,
  onTested,
}: {
  step: SetupStep
  conn: Connection | undefined
  startOpen: boolean
  onToggle: (done: boolean) => void
  onConn: (c: Connection) => void
  onTested: () => void
}) {
  // The next step to do starts open; after a click the user's choice wins.
  const [toggled, setOpen] = useState<boolean | null>(null)
  const open = toggled ?? startOpen
  return (
    <li className={`step ${step.done ? 'done' : ''} ${startOpen ? 'next' : ''}`}>
      <input
        type="checkbox"
        checked={step.done}
        aria-label={`Mark "${step.title}" done`}
        onChange={(e) => onToggle(e.target.checked)}
      />
      <div className="step-body">
        <button className="step-title" onClick={() => setOpen(!open)} aria-expanded={open}>
          <span className="chevron" aria-hidden>
            {open ? '▾' : '▸'}
          </span>
          {step.title}
          {startOpen && <span className="tag-next">Next</span>}
          {step.optional && <span className="tag-optional">optional</span>}
          {step.auto && !step.done && <span className="tag-auto">ticks itself when the test passes</span>}
        </button>
        <p className="muted small">{step.why}</p>
        {open && (
          <div className="howto">
            {step.how_to.length > 0 && (
              <ol>
                {step.how_to.map((h, i) => (
                  <li key={i}>{h}</li>
                ))}
              </ol>
            )}
            {step.links.map((l) => (
              <a key={l.url} href={l.url} target="_blank" rel="noreferrer">
                {l.label} ↗
              </a>
            ))}
            {conn && <ConnectionCard conn={conn} bare onChange={onConn} onTested={onTested} />}
          </div>
        )}
      </div>
    </li>
  )
}

/** Settings › Connections: the week-one checklist, with each connection's form inside the step
 * that needs it, so there's one list to work through instead of two side by side. */
export default function Connections() {
  const [steps, setSteps] = useState<SetupStep[]>([])
  const [conns, setConns] = useState<Connection[]>([])
  const [error, setError] = useState('')

  const loadSteps = useCallback(
    () => api<SetupStep[]>('/api/setup/steps').then(setSteps).catch((e) => setError(e.message)),
    [],
  )

  useEffect(() => {
    loadSteps()
    api<Connection[]>('/api/setup/connections').then(setConns).catch((e) => setError(e.message))
  }, [loadSteps])

  async function toggle(step: SetupStep, done: boolean) {
    setSteps((s) => s.map((x) => (x.key === step.key ? { ...x, done } : x)))
    try {
      await send('PATCH', `/api/setup/steps/${step.key}`, { done })
    } catch (e) {
      setError((e as Error).message)
      loadSteps()
    }
  }

  const required = steps.filter((s) => !s.optional)
  const doneCount = required.filter((s) => s.done).length
  const next = required.find((s) => !s.done)?.key
  const groups = [...new Set(steps.map((s) => s.group))]
  const byKind = Object.fromEntries(conns.map((c) => [c.kind, c]))

  return (
    <>
      {required.length > 0 && (
        <div className="card setup-progress">
          <div className="progress" aria-label="Setup progress">
            <div className="progress-label">
              {doneCount === required.length
                ? 'All required steps are done. The optional ones add more job sources.'
                : `${doneCount} of ${required.length} required steps done. Open a step for how-to; connection steps tick themselves once their test passes.`}
            </div>
            <div className="bar">
              <div style={{ width: `${(100 * doneCount) / required.length}%` }} />
            </div>
          </div>
        </div>
      )}
      {error && <p className="result error">{error}</p>}
      {groups.map((g) => {
        const inGroup = steps.filter((s) => s.group === g)
        const left = inGroup.filter((s) => !s.done && !s.optional).length
        const optionalOnly = inGroup.every((s) => s.optional)
        const label = optionalOnly
          ? `${inGroup.filter((s) => s.done).length} of ${inGroup.length} on`
          : left
            ? `${left} to do`
            : 'Done'

        return (
          <section className="card" key={g}>
            <div className="conn-head">
              <h2>{g}</h2>
              <span className={`pill ${left || optionalOnly ? '' : 'pill-ok'}`}>{label}</span>
            </div>
            <ul className="steps">
              {inGroup.map((s) => {
                const kind = FORM_FOR_STEP[s.key]
                return (
                  <StepItem
                    key={s.key}
                    step={s}
                    conn={kind ? byKind[kind] : undefined}
                    startOpen={s.key === next}
                    onToggle={(d) => toggle(s, d)}
                    onConn={(u) => setConns((cs) => cs.map((x) => (x.kind === u.kind ? u : x)))}
                    onTested={loadSteps}
                  />
                )
              })}
            </ul>
          </section>
        )
      })}
    </>
  )
}
