import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ago, api, send, STATE_LABELS, when } from '../api'
import type { Home, JobItem } from '../api'
import { useAuth } from '../auth'
import { Reasons, ScoreBadge } from '../jobs/parts'
import { useToast } from '../toast'
import ApplyButton from '../tracker/ApplyButton'

function greeting(): string {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'
}

function Stat({ n, label, to, tone }: { n: number; label: string; to: string; tone?: 'warn' | 'bad' | 'ok' }) {
  return (
    <Link to={to} className={`stat ${n && tone ? `stat-${tone}` : ''}`}>
      <span className="stat-n">{n}</span>
      <span className="stat-label">{label}</span>
    </Link>
  )
}

function Match({ job, onChanged }: { job: JobItem; onChanged: (job: JobItem, removed: boolean) => void }) {
  const toast = useToast()

  async function set(status: 'saved' | 'dismissed' | 'shown') {
    await send('PATCH', `/api/discovery/jobs/${job.id}`, { status })
    onChanged(job, status === 'dismissed')
    if (status === 'dismissed')
      toast(`Dismissed ${job.title}.`, {
        action: {
          label: 'Undo',
          run: async () => {
            await send('PATCH', `/api/discovery/jobs/${job.id}`, { status: 'shown' })
            onChanged(job, false)
          },
        },
      })
    else if (status === 'saved') toast(`Saved ${job.title}. It's in your tracker's Saved column.`)
  }

  return (
    <li className={`job ${job.status === 'new' ? 'unread' : ''}`}>
      <ScoreBadge job={job} />
      <div className="job-main">
        <Link to={`/jobs?q=${encodeURIComponent(job.title)}&open=${job.id}`} className="job-title">
          {job.title}
        </Link>
        <div className="muted small">
          <span className="strong">{job.company}</span>
          {job.location && ` · ${job.location}`} · found {ago(job.first_seen)}
        </div>
        <Reasons reasons={job.reasons.filter((r) => r.kind !== 'place')} limit={2} />
      </div>
      <div className="row-actions">
        <ApplyButton
          jobId={job.id}
          url={job.url}
          state={job.application_state}
          applicationId={job.application_id}
          onChange={() => onChanged(job, true)}
        />
        <Link to={`/jobs/${job.id}/tailor`} className="button-link">
          Tailor
        </Link>
        <button className="link" onClick={() => set('saved')}>
          Save
        </button>
        <button className="link danger" onClick={() => set('dismissed')}>
          Dismiss
        </button>
      </div>
    </li>
  )
}

/** The home screen: what needs you today, in the order you'd act on it. */
export default function TodayPage() {
  const { user } = useAuth()
  const [home, setHome] = useState<Home | null>(null)
  const [error, setError] = useState('')

  const load = useCallback(
    () =>
      api<Home>('/api/home')
        .then(setHome)
        .catch((e) => setError((e as Error).message)),
    [],
  )
  useEffect(() => {
    load()
  }, [load])

  if (error) return <div className="page"><p className="result error">{error}</p></div>
  if (!home) return <div className="page"><p className="muted">Loading…</p></div>

  const { counts, setup, digest, inbox } = home
  const name = (user?.display_name || '').split(' ')[0]
  const setupLeft = setup.required - setup.done
  const nothingYet = counts.good_matches === 0 && counts.active_applications === 0

  const summary: string[] = []
  if (counts.unread_matches) summary.push(`${counts.unread_matches} new ${counts.unread_matches === 1 ? 'match' : 'matches'}`)
  if (counts.upcoming_interviews) summary.push(`${counts.upcoming_interviews} interview${counts.upcoming_interviews === 1 ? '' : 's'} coming up`)
  if (counts.follow_ups_due) summary.push(`${counts.follow_ups_due} follow-up${counts.follow_ups_due === 1 ? '' : 's'} due`)
  if (counts.review) summary.push(`${counts.review} email${counts.review === 1 ? '' : 's'} to review`)

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>
            {greeting()}
            {name ? `, ${name}` : ''}
          </h1>
          <p className="muted">
            {summary.length ? `You have ${summary.join(', ')}.` : 'Nothing needs you right now.'}
          </p>
        </div>
      </div>

      {!setup.has_roles && (
        <div className="callout">
          <div>
            <strong>Tell the app what you're looking for.</strong>
            <p className="muted small">
              Add your target roles, skills and locations. Jobs are found and scored against them.
            </p>
          </div>
          <Link to="/settings/search" className="button-link primary">
            Set target roles
          </Link>
        </div>
      )}
      {setupLeft > 0 && (
        <div className="callout">
          <div>
            <strong>
              Finish setup: {setup.done} of {setup.required} steps done.
            </strong>
            {setup.next_title && <p className="muted small">Next: {setup.next_title}.</p>}
            <div className="bar">
              <div style={{ width: `${(100 * setup.done) / setup.required}%` }} />
            </div>
          </div>
          <Link to="/settings/connections" className="button-link primary">
            Continue setup
          </Link>
        </div>
      )}

      <div className="stats">
        <Stat n={counts.good_matches} label={`matches ${home.threshold}+`} to="/jobs" tone="ok" />
        <Stat n={counts.upcoming_interviews} label="interviews soon" to="/tracker" tone="ok" />
        <Stat n={counts.follow_ups_due} label="follow-ups due" to="/tracker" tone="warn" />
        <Stat n={counts.review} label="emails to review" to="/tracker/review" tone="bad" />
        <Stat n={counts.active_applications} label="active applications" to="/tracker" />
      </div>

      <div className="today-grid">
        <section className="card">
          <div className="conn-head">
            <h2>Best new matches</h2>
            <Link to="/jobs" className="small">
              See all
            </Link>
          </div>
          {home.top_matches.length === 0 ? (
            <p className="muted small">
              {nothingYet
                ? 'No jobs above your threshold yet. They arrive with the hourly check once your inbox is connected and you watch a few companies.'
                : `No new jobs above ${home.threshold} right now. Lower the threshold in Settings, or check the full list.`}
            </p>
          ) : (
            <ul className="jobs">
              {home.top_matches.map((j) => (
                <Match key={j.id} job={j} onChanged={() => load()} />
              ))}
            </ul>
          )}
        </section>

        <div>
          {home.interviews.length > 0 && (
            <section className="card">
              <h2>Coming up</h2>
              <ul className="plain-list">
                {home.interviews.map((i, n) => (
                  <li key={n}>
                    <Link to={`/tracker?app=${i.application_id}`} className="strong">
                      {when(i.at)}
                    </Link>
                    <div className="small">
                      {i.round || 'Interview'}: {i.title} at {i.company}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {home.follow_ups.length > 0 && (
            <section className="card">
              <h2>Time to follow up</h2>
              <ul className="plain-list">
                {home.follow_ups.map((a) => (
                  <li key={a.application_id}>
                    <Link to={`/tracker?app=${a.application_id}`} className="strong">
                      {a.title}
                    </Link>
                    <div className="muted small">
                      {a.company}
                      {a.state !== 'applied' && ` · ${STATE_LABELS[a.state]}`}
                      {a.applied_at && ` · applied ${ago(a.applied_at)}`}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className="card">
            <h2>Keeping watch</h2>
            <ul className="plain-list small">
              <li>
                <span className="strong">Job inbox: </span>
                {!inbox.configured ? (
                  <>
                    not connected. <Link to="/settings/connections">Connect it</Link>
                  </>
                ) : (
                  <span className={inbox.last_ok === false ? 'error' : ''}>
                    read {ago(inbox.last_run_at)}
                    {inbox.last_ok === false && inbox.message ? `: ${inbox.message}` : ''}
                  </span>
                )}
              </li>
              <li>
                <span className="strong">Daily digest: </span>
                {!digest.enabled ? (
                  <>
                    off. <Link to="/settings/search">Turn it on</Link>
                  </>
                ) : digest.channels.length === 0 ? (
                  <>
                    no channel connected yet. <Link to="/settings/connections">Connect email or Telegram</Link>
                  </>
                ) : (
                  <>
                    next {digest.next_at ? when(digest.next_at) : 'soon'} by {digest.channels.join(' and ')}
                    {digest.ok === false && <span className="error">. The last one failed: {digest.message}</span>}
                  </>
                )}
              </li>
              <li>
                <span className="strong">AI model: </span>
                {home.ai_available ? (
                  'connected'
                ) : (
                  <>
                    not set, so jobs are scored on keywords only. <Link to="/settings/connections">Add a free key</Link>
                  </>
                )}
              </li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  )
}
