import { useCallback, useEffect, useState } from 'react'
import { api, send } from '../api'
import type { Connection, SetupStep } from '../api'
import ConnectionCard from '../components/ConnectionCard'

function StepItem({ step, onToggle }: { step: SetupStep; onToggle: (done: boolean) => void }) {
  const [open, setOpen] = useState(false)
  return (
    <li className={`step ${step.done ? 'done' : ''}`}>
      <input
        type="checkbox"
        checked={step.done}
        aria-label={`Mark "${step.title}" done`}
        onChange={(e) => onToggle(e.target.checked)}
      />
      <div className="step-body">
        <button className="step-title" onClick={() => setOpen(!open)} aria-expanded={open}>
          {step.title}
          {step.optional && <span className="tag-optional">optional</span>}
          {step.auto && <span className="tag-auto">ticks itself when the test passes</span>}
        </button>
        <p className="muted small">{step.why}</p>
        {open && (
          <div className="howto">
            <ol>
              {step.how_to.map((h, i) => (
                <li key={i}>{h}</li>
              ))}
            </ol>
            {step.links.map((l) => (
              <a key={l.url} href={l.url} target="_blank" rel="noreferrer">
                {l.label} ↗
              </a>
            ))}
          </div>
        )}
      </div>
    </li>
  )
}

export default function SetupPage() {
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
  const groups = [...new Set(steps.map((s) => s.group))]

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Setup</h1>
          <p className="muted">
            Week-one checklist. Open a step for how-to. Connection steps tick themselves once their
            test passes.
          </p>
        </div>
        {required.length > 0 && (
          <div className="progress" aria-label="Setup progress">
            <div className="progress-label">
              {doneCount} of {required.length} required steps done
            </div>
            <div className="bar">
              <div style={{ width: `${(100 * doneCount) / required.length}%` }} />
            </div>
          </div>
        )}
      </div>
      {error && <p className="error">{error}</p>}

      <div className="setup-grid">
        <div>
          {groups.map((g) => (
            <section className="card" key={g}>
              <h2>{g}</h2>
              <ul className="steps">
                {steps
                  .filter((s) => s.group === g)
                  .map((s) => (
                    <StepItem key={s.key} step={s} onToggle={(d) => toggle(s, d)} />
                  ))}
              </ul>
            </section>
          ))}
        </div>
        <div>
          {conns.map((c) => (
            <ConnectionCard
              key={c.kind}
              conn={c}
              onChange={(u) => setConns((cs) => cs.map((x) => (x.kind === u.kind ? u : x)))}
              onTested={loadSteps}
            />
          ))}
        </div>
      </div>
    </div>
  )
}
