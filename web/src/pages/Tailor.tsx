import { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ago, openPdf, send } from '../api'
import type {
  BulletChange,
  GapReport,
  RenderedPlan,
  ResumeData,
  SavedDocument,
  TailorPlan,
  TailorPreview,
} from '../api'

/** Word-level diff: [kind, text] runs, kind '=' same, '-' removed, '+' added. */
function diffWords(a: string, b: string): [string, string][] {
  const x = a.split(/(\s+)/)
  const y = b.split(/(\s+)/)
  const n = x.length
  const m = y.length
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0))
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[i][j] = x[i] === y[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
  const out: [string, string][] = []
  const push = (k: string, t: string) => {
    const last = out[out.length - 1]
    if (last && last[0] === k) last[1] += t
    else out.push([k, t])
  }
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (x[i] === y[j]) {
      push('=', x[i])
      i++
      j++
    } else if (dp[i + 1][j] >= dp[i][j + 1]) push('-', x[i++])
    else push('+', y[j++])
  }
  while (i < n) push('-', x[i++])
  while (j < m) push('+', y[j++])
  return out
}

function Diff({ before, after }: { before: string; after: string }) {
  return (
    <span>
      {diffWords(before, after).map(([k, t], i) =>
        k === '=' ? (
          <span key={i}>{t}</span>
        ) : k === '-' ? (
          <del key={i}>{t}</del>
        ) : (
          <ins key={i}>{t}</ins>
        ),
      )}
    </span>
  )
}

function Resume({ data, mark }: { data: ResumeData; mark: (bullet: string) => string }) {
  return (
    <div className="resume">
      <div className="resume-name">{data.name}</div>
      {data.headline && <div className="muted small">{data.headline}</div>}
      {data.summary && <p className="small">{data.summary}</p>}
      {data.sections.map((s) => (
        <section key={s.title}>
          <h3>{s.title}</h3>
          {s.kind === 'skill'
            ? s.items.map((g) => (
                <p key={g.title} className="small">
                  <span className="strong">{g.title}:</span> {g.tags.join(', ')}
                </p>
              ))
            : s.kind === 'achievement'
              ? s.items.map((t) => (
                  <p key={t} className="small">
                    {t}
                  </p>
                ))
              : s.items.map((e, i) => (
                  <div key={i} className="resume-entry small">
                    <div className="fact-line">
                      <span className="strong">{e.title}</span>
                      {e.org && <span>{e.org}</span>}
                      <span className="muted">{e.dates}</span>
                    </div>
                    {e.text && <p>{e.text}</p>}
                    {e.bullets.length > 0 && (
                      <ul>
                        {e.bullets.map((b) => (
                          <li key={b} className={mark(b)}>
                            {b}
                          </li>
                        ))}
                      </ul>
                    )}
                    {e.tags.length > 0 && <p className="muted">Tech: {e.tags.join(', ')}</p>}
                  </div>
                ))}
        </section>
      ))}
    </div>
  )
}

function Gap({
  gap,
  extra,
  onToggle,
}: {
  gap: GapReport
  extra: string[]
  onToggle: (term: string) => void
}) {
  return (
    <section className="card">
      <h2>Keywords from the job</h2>
      <div className="gap">
        <div>
          <h3 className="ok">On your resume ({gap.present.length})</h3>
          <div className="job-tags">
            {gap.present.map((t) => (
              <span key={t.term} className={`pill ${extra.includes(t.term) ? 'pill-ok' : ''}`}>
                {t.term}
                {t.required ? '' : ' (nice to have)'}
              </span>
            ))}
          </div>
        </div>
        <div>
          <h3>True but missing ({gap.missing_true.length})</h3>
          <p className="muted small">Your fact bank shows these, but this resume doesn't say them. Tick to add to its skills.</p>
          {gap.missing_true.map((t) => (
            <label key={t.term} className="check">
              <input type="checkbox" checked={extra.includes(t.term)} onChange={() => onToggle(t.term)} />
              {t.term}
              {t.required ? '' : ' (nice to have)'}
            </label>
          ))}
          {extra
            .filter((e) => !gap.missing_true.some((t) => t.term === e))
            .map((e) => (
              <label key={e} className="check">
                <input type="checkbox" checked onChange={() => onToggle(e)} />
                {e}
              </label>
            ))}
        </div>
        <div>
          <h3 className="error">Skill gaps ({gap.missing_untrue.length})</h3>
          <p className="muted small">
            Not in your fact bank, so they stay off the resume. If you do have one, add it on{' '}
            <Link to="/profile">Profile</Link> and tailor again.
          </p>
          <div className="job-tags">
            {gap.missing_untrue.map((t) => (
              <span key={t.term} className="pill pill-bad">
                {t.term}
                {t.required ? '' : ' (nice to have)'}
              </span>
            ))}
          </div>
        </div>
      </div>
    </section>
  )
}

function Versions({
  docs,
  onChange,
}: {
  docs: SavedDocument[]
  onChange: (docs: SavedDocument[]) => void
}) {
  const [error, setError] = useState('')
  async function sent(d: SavedDocument, value: boolean) {
    try {
      const next = await send<SavedDocument>('POST', `/api/tailor/documents/${d.id}/sent`, { sent: value })
      onChange(docs.map((x) => (x.id === d.id ? next : x)))
    } catch (err) {
      setError((err as Error).message)
    }
  }
  async function remove(d: SavedDocument) {
    try {
      await send('DELETE', `/api/tailor/documents/${d.id}`)
      onChange(docs.filter((x) => x.id !== d.id))
    } catch (err) {
      setError((err as Error).message)
    }
  }
  if (!docs.length) return null
  return (
    <section className="card">
      <h2>Saved versions for this job</h2>
      <p className="muted small">
        Mark the version you send with your application. A sent version is kept exactly as it was.
      </p>
      {error && <p className="result error">{error}</p>}
      <ul className="facts">
        {docs.map((d) => (
          <li key={d.id} className="fact">
            <div className="fact-main">
              <span className="strong">Saved {ago(d.created_at)}</span>
              {d.sent_at && <span className="pill pill-ok">Sent {ago(d.sent_at)}</span>}
            </div>
            <div className="fact-actions">
              <a className="button-link" href={`/api/tailor/documents/${d.id}/resume.pdf`} target="_blank" rel="noreferrer">
                PDF
              </a>
              <label className="check">
                <input type="checkbox" checked={!!d.sent_at} onChange={(e) => sent(d, e.target.checked)} />
                Sent with my application
              </label>
              {!d.sent_at && (
                <button className="link danger" onClick={() => remove(d)}>
                  Delete
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

export default function TailorPage() {
  const { id } = useParams()
  const jobId = Number(id)
  const [preview, setPreview] = useState<TailorPreview | null>(null)
  const [plan, setPlan] = useState<TailorPlan | null>(null)
  const [data, setData] = useState<ResumeData | null>(null)
  const [gap, setGap] = useState<GapReport | null>(null)
  const [docs, setDocs] = useState<SavedDocument[]>([])
  const [useOriginal, setUseOriginal] = useState<Set<string>>(new Set())
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  const show = useCallback((p: TailorPreview) => {
    setPreview(p)
    setPlan(p.plan)
    setData(p.tailored)
    setGap(p.gap)
    setDocs(p.documents)
    setUseOriginal(new Set())
  }, [])

  useEffect(() => {
    let live = true
    send<TailorPreview>('POST', `/api/tailor/jobs/${jobId}/preview`)
      .then((p) => live && show(p))
      .catch((err) => live && setError((err as Error).message))
    return () => {
      live = false
    }
  }, [jobId, show])

  async function run() {
    setError('')
    setNotice('')
    setPreview(null)
    try {
      show(await send<TailorPreview>('POST', `/api/tailor/jobs/${jobId}/preview`))
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const key = (c: BulletChange) => String(c.fact_id ?? 'summary')

  async function update(next: TailorPlan) {
    setPlan(next)
    try {
      const r = await send<RenderedPlan>('POST', `/api/tailor/jobs/${jobId}/render`, next)
      setData(r.data)
      setGap(r.gap)
      setError('')
    } catch (err) {
      setError((err as Error).message)
    }
  }

  function toggleOriginal(c: BulletChange) {
    if (!plan || !preview) return
    const set = new Set(useOriginal)
    const k = key(c)
    const back = !set.has(k)
    if (back) set.add(k)
    else set.delete(k)
    setUseOriginal(set)
    const text = back ? c.original : c.text
    if (c.fact_id === null) {
      update({ ...plan, summary: text, summary_fact_ids: back ? [] : preview.plan.summary_fact_ids })
    } else {
      update({
        ...plan,
        items: plan.items.map((i) => ({
          ...i,
          bullets: i.bullets.map((b) => (b.fact_id === c.fact_id ? { ...b, text } : b)),
        })),
      })
    }
  }

  function toggleExtra(term: string) {
    if (!plan) return
    const has = plan.extra_skills.includes(term)
    update({ ...plan, extra_skills: has ? plan.extra_skills.filter((t) => t !== term) : [...plan.extra_skills, term] })
  }

  async function save() {
    if (!plan) return
    setBusy(true)
    try {
      const doc = await send<SavedDocument>('POST', `/api/tailor/jobs/${jobId}/documents`, plan)
      setDocs([doc, ...docs.filter((d) => d.id !== doc.id)])
      setNotice('Saved. Download the PDF below, and tick “Sent” once you apply with it.')
      setError('')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function pdf() {
    if (!plan) return
    try {
      await openPdf(`/api/tailor/jobs/${jobId}/resume.pdf`, plan)
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const changed = preview ? preview.changes.filter((c) => c.text !== c.original) : []
  const turnedDown = preview ? preview.changes.filter((c) => c.note) : []
  const kept = new Set(plan ? plan.items.flatMap((i) => i.bullets.map((b) => b.text)) : [])
  const originals = new Set(
    plan && preview
      ? plan.items.flatMap((i) =>
          i.bullets.map((b) => preview.changes.find((c) => c.fact_id === b.fact_id)?.original ?? b.text),
        )
      : [],
  )
  const changedTexts = new Set(changed.filter((c) => !useOriginal.has(key(c))).map((c) => c.text))

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="small">
            <Link to="/jobs">← Jobs</Link>
          </p>
          <h1>Tailored resume</h1>
          <p className="muted">
            {preview ? (
              <>
                For <span className="strong">{preview.title}</span> at {preview.company}. Built only from your fact bank:
                every line comes from a fact, and rewrites that add anything are turned down.
              </>
            ) : (
              'Picking the facts that fit this job and rewriting them in its terms. This takes up to a minute.'
            )}
          </p>
        </div>
        {preview && (
          <div className="actions">
            <button className="secondary" onClick={run}>
              Tailor again
            </button>
            <button className="secondary" onClick={pdf}>
              Preview PDF
            </button>
            <button className="primary" onClick={save} disabled={busy}>
              {busy ? 'Saving…' : 'Approve and save'}
            </button>
          </div>
        )}
      </div>
      {error && <p className="result error">{error}</p>}
      {notice && (
        <p className="result ok" role="status">
          {notice}
        </p>
      )}
      {!preview && !error && <p className="muted">Tailoring…</p>}
      {preview && plan && data && gap && (
        <>
          {preview.warnings.length > 0 && (
            <ul className="warnings">
              {preview.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          <Gap gap={gap} extra={plan.extra_skills} onToggle={toggleExtra} />
          <section className="card">
            <h2>What changed</h2>
            {changed.length === 0 && (
              <p className="muted small">
                No wording changed{preview.used_ai ? '' : ' (no AI model)'}. Facts were picked and ordered for this job.
              </p>
            )}
            <ul className="facts">
              {changed.map((c) => (
                <li key={key(c)} className="fact">
                  <div className="fact-main small">
                    {c.fact_id === null && <span className="pill">Summary</span>}{' '}
                    {useOriginal.has(key(c)) ? c.original : <Diff before={c.original} after={c.text} />}
                  </div>
                  <label className="check small">
                    <input type="checkbox" checked={useOriginal.has(key(c))} onChange={() => toggleOriginal(c)} />
                    Keep my wording
                  </label>
                </li>
              ))}
            </ul>
            {turnedDown.length > 0 && (
              <details className="small">
                <summary className="muted">{turnedDown.length} rewrites turned down by the truth check</summary>
                <ul>
                  {turnedDown.map((c) => (
                    <li key={key(c)}>
                      {c.original} <span className="muted">— {c.note}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>
          <div className="side-by-side">
            <section className="card">
              <h2>Master resume</h2>
              <Resume data={preview.master} mark={(b) => (originals.has(b) || kept.has(b) ? '' : 'left-out')} />
            </section>
            <section className="card">
              <h2>Tailored for this job</h2>
              <Resume data={data} mark={(b) => (changedTexts.has(b) ? 'changed' : '')} />
            </section>
          </div>
          <Versions docs={docs} onChange={setDocs} />
        </>
      )}
    </div>
  )
}
