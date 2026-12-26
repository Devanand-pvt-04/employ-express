import { useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { api, send } from '../api'
import type { Preferences, Role, User, WorkMode } from '../api'
import { useAuth } from '../auth'
import TagInput from '../components/TagInput'
import DigestPanel from '../matching/DigestPanel'

const WORK_MODES: { value: WorkMode; label: string }[] = [
  { value: 'remote', label: 'Remote' },
  { value: 'hybrid', label: 'Hybrid' },
  { value: 'onsite', label: 'On-site' },
]

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="card">
      <h2>{title}</h2>
      {hint && <p className="muted small">{hint}</p>}
      {children}
    </section>
  )
}

const num = (v: string): number | null => (v === '' ? null : Number(v))

/** Everything the search filters and scores on, and the daily digest (Settings › Search). */
export default function SearchSettings() {
  const { user, setUser } = useAuth()
  const [saved, setSaved] = useState<Preferences | null>(null)
  const [p, setP] = useState<Preferences | null>(null)
  const [tz, setTz] = useState(user?.timezone ?? '')
  const [status, setStatus] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api<Preferences>('/api/preferences').then((data) => {
      setSaved(data)
      setP(data)
    })
  }, [])

  const timezones = useMemo(() => {
    let zones: string[] = []
    try {
      zones = Intl.supportedValuesOf('timeZone')
    } catch {
      /* older browsers: fall back to the saved zone only */
    }
    // Some browsers leave UTC (or the saved zone) out of the list.
    return [...new Set([tz, 'UTC', ...zones].filter(Boolean))]
  }, [tz])

  const dirty = useMemo(
    () => JSON.stringify(p) !== JSON.stringify(saved) || tz !== user?.timezone,
    [p, saved, tz, user],
  )

  if (!p) return <p className="muted">Loading preferences…</p>

  const set = <K extends keyof Preferences>(key: K, value: Preferences[K]) => {
    setStatus(null)
    setP({ ...p, [key]: value })
  }

  const setRole = (i: number, role: Role) =>
    set(
      'roles',
      p.roles.map((r, j) => (j === i ? role : r)),
    )

  async function save() {
    if (!p) return
    setBusy(true)
    setStatus(null)
    try {
      const { updated_at: _updatedAt, ...body } = p
      const roles = body.roles.filter((r) => r.title.trim())
      const next = await send<Preferences>('PUT', '/api/preferences', { ...body, roles })
      setSaved(next)
      setP(next)
      if (tz !== user?.timezone) setUser(await send<User>('PATCH', '/api/auth/me', { timezone: tz }))
      setStatus({ kind: 'ok', text: 'Saved.' })
    } catch (err) {
      setStatus({ kind: 'error', text: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Section
        title="Target roles"
        hint="The job titles you want. Synonyms catch the same role under other names, for example SDE or Backend Developer."
      >
        {p.roles.length === 0 && <p className="muted small">No roles yet.</p>}
        {p.roles.map((role, i) => (
          <div className="role-row" key={i}>
            <input
              className="role-title"
              placeholder="Role title"
              aria-label="Role title"
              value={role.title}
              onChange={(e) => setRole(i, { ...role, title: e.target.value })}
            />
            <TagInput
              label="Synonyms"
              placeholder="Synonyms, press Enter after each"
              value={role.synonyms}
              onChange={(synonyms) => setRole(i, { ...role, synonyms })}
            />
            <button
              type="button"
              className="link danger"
              onClick={() =>
                set(
                  'roles',
                  p.roles.filter((_, j) => j !== i),
                )
              }
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          className="secondary"
          onClick={() => set('roles', [...p.roles, { title: '', synonyms: [] }])}
        >
          Add role
        </button>
      </Section>

      <Section title="Tech stacks and experience">
        <label>
          Tech stacks and skills
          <TagInput
            label="Tech stacks"
            placeholder="Languages, frameworks, tools. Press Enter after each"
            value={p.stacks}
            onChange={(v) => set('stacks', v)}
          />
        </label>
        <div className="row">
          <label>
            Experience from (years)
            <input
              type="number"
              min={0}
              max={50}
              step={0.5}
              value={p.exp_min ?? ''}
              onChange={(e) => set('exp_min', num(e.target.value))}
            />
          </label>
          <label>
            to (years)
            <input
              type="number"
              min={0}
              max={50}
              step={0.5}
              value={p.exp_max ?? ''}
              onChange={(e) => set('exp_max', num(e.target.value))}
            />
          </label>
        </div>
      </Section>

      <Section title="Locations and work mode">
        <label>
          Locations
          <TagInput
            label="Locations"
            placeholder="Cities or regions. Press Enter after each"
            value={p.locations}
            onChange={(v) => set('locations', v)}
          />
        </label>
        <fieldset className="checks">
          <legend>Work mode</legend>
          {WORK_MODES.map((m) => (
            <label key={m.value} className="check">
              <input
                type="checkbox"
                checked={p.work_modes.includes(m.value)}
                onChange={(e) =>
                  set(
                    'work_modes',
                    e.target.checked
                      ? [...p.work_modes, m.value]
                      : p.work_modes.filter((w) => w !== m.value),
                  )
                }
              />
              {m.label}
            </label>
          ))}
        </fieldset>
      </Section>

      <Section
        title="Finding jobs on its own"
        hint="Beyond your watch list and alert emails, the app can go looking: it searches job sites with your target roles and locations once a day, and reads the job boards of companies it comes across, keeping only postings whose title fits a target role and that your filters don't rule out. It needs at least one target role."
      >
        <fieldset className="checks">
          <label className="check">
            <input
              type="checkbox"
              checked={p.discover_search}
              onChange={(e) => set('discover_search', e.target.checked)}
            />
            Search job sites daily (Himalayas for remote jobs; Adzuna and Jooble with a free key from Connections)
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={p.discover_explore}
              onChange={(e) => set('discover_explore', e.target.checked)}
            />
            Explore the boards of companies found in alerts, searches and other people's watch lists
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={p.discover_startups}
              disabled={!p.discover_explore}
              onChange={(e) => set('discover_startups', e.target.checked)}
            />
            Add companies hiring in my country (from public lists of startups and tech companies) to the ones explored
          </label>
        </fieldset>
        <label className="narrow">
          Country to search in (two-letter code)
          <input
            value={p.search_country}
            maxLength={2}
            placeholder="in"
            onChange={(e) => set('search_country', e.target.value.toLowerCase())}
          />
        </label>
      </Section>

      <Section title="Notice period and pay" hint="Used to pre-fill applications later. Stays on this machine.">
        <div className="row">
          <label>
            Notice period (days)
            <input
              type="number"
              min={0}
              max={365}
              value={p.notice_period_days ?? ''}
              onChange={(e) => set('notice_period_days', num(e.target.value))}
            />
          </label>
          <label>
            Currency
            <input
              maxLength={3}
              value={p.currency}
              onChange={(e) => set('currency', e.target.value.toUpperCase())}
            />
          </label>
          <label>
            Current CTC (per year)
            <input
              type="number"
              min={0}
              value={p.current_ctc ?? ''}
              onChange={(e) => set('current_ctc', num(e.target.value))}
            />
          </label>
          <label>
            Expected CTC (per year)
            <input
              type="number"
              min={0}
              value={p.expected_ctc ?? ''}
              onChange={(e) => set('expected_ctc', num(e.target.value))}
            />
          </label>
        </div>
      </Section>

      <Section title="Keywords and exclusions">
        <label>
          Include keywords
          <span className="muted small"> Jobs mentioning these rank higher.</span>
          <TagInput
            label="Include keywords"
            value={p.include_keywords}
            onChange={(v) => set('include_keywords', v)}
          />
        </label>
        <label>
          Exclude keywords
          <span className="muted small"> Jobs mentioning these are hidden.</span>
          <TagInput
            label="Exclude keywords"
            value={p.exclude_keywords}
            onChange={(v) => set('exclude_keywords', v)}
          />
        </label>
        <label>
          Excluded companies
          <span className="muted small"> For example your current employer.</span>
          <TagInput
            label="Excluded companies"
            value={p.excluded_companies}
            onChange={(v) => set('excluded_companies', v)}
          />
        </label>
      </Section>

      <Section
        title="Daily digest"
        hint="Your best new matches, with their scores and reasons, and up to 5 jobs that couldn't be checked, once a day: by email from your job Gmail to itself, and by your Telegram bot."
      >
        <div className="row">
          <label>
            Minimum fit score: <strong>{p.score_threshold}</strong>
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              value={p.score_threshold}
              onChange={(e) => set('score_threshold', Number(e.target.value))}
            />
          </label>
          <label>
            Jobs per digest
            <input
              type="number"
              min={1}
              max={100}
              value={p.digest_size}
              onChange={(e) => set('digest_size', Number(e.target.value))}
            />
          </label>
          <label>
            Send at
            <input
              type="time"
              value={p.digest_time}
              onChange={(e) => set('digest_time', e.target.value)}
            />
          </label>
          <label>
            Timezone
            <select value={tz} onChange={(e) => {
                setStatus(null)
                setTz(e.target.value)
              }}>
              {timezones.map((z) => (
                <option key={z}>{z}</option>
              ))}
            </select>
          </label>
        </div>
        <fieldset className="checks">
          <legend>Send by</legend>
          <label className="check">
            <input
              type="checkbox"
              checked={p.notify_email}
              onChange={(e) => set('notify_email', e.target.checked)}
            />
            Email
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={p.notify_telegram}
              onChange={(e) => set('notify_telegram', e.target.checked)}
            />
            Telegram
          </label>
        </fieldset>
        <div className="row">
          <label>
            Mark as ghosted after (days without reply)
            <input
              type="number"
              min={1}
              max={180}
              value={p.ghosted_after_days}
              onChange={(e) => set('ghosted_after_days', Number(e.target.value))}
            />
          </label>
          <label>
            Remind me to follow up after (days, 0 for never)
            <input
              type="number"
              min={0}
              max={90}
              value={p.follow_up_after_days}
              onChange={(e) => set('follow_up_after_days', Number(e.target.value))}
            />
          </label>
        </div>
        <fieldset className="checks">
          <legend>Emails about applications</legend>
          <label className="check">
            <input
              type="checkbox"
              checked={p.auto_move_status}
              onChange={(e) => set('auto_move_status', e.target.checked)}
            />
            Move the status on its own when an email is clear (otherwise it waits for review)
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={p.notify_instant}
              onChange={(e) => set('notify_instant', e.target.checked)}
            />
            Telegram me right away for interview invites and offers
          </label>
        </fieldset>
        <fieldset className="checks">
          <legend>Strong new matches</legend>
          <label className="check">
            <input
              type="checkbox"
              checked={p.notify_matches}
              disabled={!p.notify_telegram}
              onChange={(e) => set('notify_matches', e.target.checked)}
            />
            Telegram me within the hour, with Save and Dismiss buttons (up to 10 a day, silent from 22:00 to 08:00)
          </label>
          <label className="narrow">
            Only at or above this score
            <input
              type="number"
              min={0}
              max={100}
              value={p.alert_threshold}
              disabled={!p.notify_telegram || !p.notify_matches}
              onChange={(e) => set('alert_threshold', Number(e.target.value))}
            />
          </label>
          <p className="muted small">
            Jobs from LinkedIn, Naukri and Indeed emails aren't alerted about, because those emails leave out the
            description. The ones whose title fits are listed as "Not checked" in the daily digest.
          </p>
        </fieldset>
        <DigestPanel dirty={dirty} />
      </Section>

      <div className={`savebar ${dirty || status ? 'show' : ''}`}>
        {status && <span className={status.kind === 'ok' ? 'ok' : 'error'}>{status.text}</span>}
        {dirty && !status && <span className="muted">Unsaved changes</span>}
        <button className="primary" onClick={save} disabled={busy || !dirty}>
          {busy ? 'Saving…' : 'Save preferences'}
        </button>
      </div>
    </>
  )
}
