import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { ago, api, send } from '../api'
import type { DiscoveryStatus, Suggestion, WatchResult, WatchedCompany } from '../api'

function BoardStatus({ c }: { c: WatchedCompany }) {
  if (!c.ats) return <span className="pill">No supported board</span>
  if (c.poll_ok === false) return <span className="pill pill-bad" title={c.poll_message}>Failing</span>
  if (c.poll_ok) return <span className="pill pill-ok">{c.open_jobs} open</span>
  return <span className="pill">Not checked yet</span>
}

const FOUND_VIA: Record<string, string> = {
  alert: 'in your alerts',
  search: 'from job-site searches',
  explore: 'found by exploring its board',
  startups: 'at this startup (from the startup list)',
  companies: 'at this company (from the company list)',
}

/** The company watch list (DISC-1), its board health and suggestions from alerts (DISC-6). */
export default function Companies() {
  const [companies, setCompanies] = useState<WatchedCompany[] | null>(null)
  const [suggestions, setSuggestions] = useState<Suggestion[]>([])
  const [status, setStatus] = useState<DiscoveryStatus | null>(null)
  const [name, setName] = useState('')
  const [link, setLink] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [result, setResult] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)

  const load = useCallback(
    () =>
      Promise.all([
        api<WatchedCompany[]>('/api/discovery/companies'),
        api<Suggestion[]>('/api/discovery/suggestions'),
        api<DiscoveryStatus>('/api/discovery/status'),
      ]).then(([c, s, st]) => {
        setCompanies(c)
        setSuggestions(s)
        setStatus(st)
      }),
    [],
  )

  useEffect(() => {
    load().catch((e) => setResult({ kind: 'error', text: e.message }))
  }, [load])

  async function act(key: string, fn: () => Promise<string>) {
    setBusy(key)
    setResult(null)
    try {
      setResult({ kind: 'ok', text: await fn() })
      await load()
    } catch (err) {
      setResult({ kind: 'error', text: (err as Error).message })
    } finally {
      setBusy(null)
    }
  }

  const add = (e: FormEvent) => {
    e.preventDefault()
    act('add', async () => {
      const r = await send<WatchResult>('POST', '/api/discovery/companies', { name, careers_url: link })
      setName('')
      setLink('')
      return r.message
    })
  }

  const watched = companies ?? []
  const adapters = status?.adapters.filter((a) => a.companies > 0) ?? []

  return (
    <>
      <section className="card">
        <h2>Add a company</h2>
        <p className="muted small">
          Paste its careers page or a link to one of its job postings, or just type its name. Boards on Greenhouse,
          Lever, Ashby, Workable and SmartRecruiters are read once a day through their public job feeds.
        </p>
        <form className="add-company" onSubmit={add}>
          <input placeholder="Company name" aria-label="Company name" value={name} onChange={(e) => setName(e.target.value)} />
          <input
            placeholder="Careers page or job link (optional)"
            aria-label="Careers page or job link"
            value={link}
            onChange={(e) => setLink(e.target.value)}
          />
          <button className="primary" disabled={busy !== null || (!name.trim() && !link.trim())}>
            {busy === 'add' ? 'Looking for its job board…' : 'Add'}
          </button>
        </form>
        {result && (
          <p className={`result ${result.kind}`} role="status">
            {result.text}
          </p>
        )}
      </section>

      {suggestions.length > 0 && (
        <section className="card">
          <h2>Suggested: companies where the app found jobs for you</h2>
          <p className="muted small">These companies showed up in your alert emails and have a board the app can read.</p>
          <ul className="company-list">
            {suggestions.map((s) => (
              <li key={s.company.id}>
                <div className="company-main">
                  <span className="strong">{s.company.name}</span>
                  <span className="muted small">
                    {s.company.ats_label} · {s.alert_jobs} {s.alert_jobs === 1 ? 'job' : 'jobs'} {FOUND_VIA[s.found_via] ?? 'found for you'}
                  </span>
                </div>
                <div className="fact-actions">
                  <button
                    className="secondary"
                    disabled={busy !== null}
                    onClick={() =>
                      act(`s${s.company.id}`, async () => {
                        const r = await send<WatchResult>('POST', `/api/discovery/suggestions/${s.company.id}/watch`)
                        return r.message
                      })
                    }
                  >
                    Watch
                  </button>
                  <button
                    className="link"
                    disabled={busy !== null}
                    onClick={() =>
                      act(`d${s.company.id}`, async () => {
                        await send('POST', `/api/discovery/suggestions/${s.company.id}/dismiss`)
                        return `Won't suggest ${s.company.name} again.`
                      })
                    }
                  >
                    Not interested
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="card">
        <div className="conn-head">
          <h2>Watch list</h2>
          <span className="muted small">{watched.length} companies</span>
        </div>
        {adapters.length > 0 && (
          <p className="muted small">
            {adapters
              .map((a) => `${a.label}: ${a.companies}${a.failing ? ` (${a.failing} failing)` : ''}, checked ${ago(a.last_polled_at)}`)
              .join(' · ')}
          </p>
        )}
        {companies === null && <p className="muted">Loading…</p>}
        {companies?.length === 0 && <p className="muted small">No companies yet. Startups count too.</p>}
        <ul className="company-list">
          {watched.map((c) => (
            <li key={c.id}>
              <div className="company-main">
                <div className="fact-line">
                  <span className="strong">{c.name}</span>
                  <BoardStatus c={c} />
                </div>
                <span className="muted small">
                  {c.board_url ? (
                    <a href={c.board_url} target="_blank" rel="noreferrer">
                      {c.ats_label} board
                    </a>
                  ) : (
                    c.careers_url || 'Jobs from your alerts still show up'
                  )}
                  {c.ats && ` · checked ${ago(c.last_polled_at)}`}
                  {c.poll_ok === false && ` · ${c.poll_message}`}
                </span>
              </div>
              <div className="fact-actions">
                {c.ats && (
                  <button
                    className="link"
                    disabled={busy !== null}
                    onClick={() =>
                      act(`c${c.id}`, async () => {
                        const r = await send<WatchResult>('POST', `/api/discovery/companies/${c.id}/check`)
                        return `${c.name}: ${r.message}`
                      })
                    }
                  >
                    {busy === `c${c.id}` ? 'Checking…' : 'Check now'}
                  </button>
                )}
                <button
                  className="link danger"
                  disabled={busy !== null}
                  onClick={() =>
                    act(`r${c.id}`, async () => {
                      await send('DELETE', `/api/discovery/companies/${c.id}`)
                      return `Removed ${c.name}.`
                    })
                  }
                >
                  Remove
                </button>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </>
  )
}
