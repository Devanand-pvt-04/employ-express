import type { JobItem, Reason } from '../api'

/** The 0 to 100 fit score, or why there isn't one. */
export function ScoreBadge({ job }: { job: JobItem }) {
  if (job.score === null) return <span className="score score-none" title="Not scored yet">–</span>
  if (job.filtered)
    return (
      <span className="score score-out" title={`Ruled out by your preferences (it would score ${job.score})`}>
        Out
      </span>
    )
  if (!job.checked)
    return (
      <span
        className="score score-unchecked"
        title={`Not checked: what this job requires isn't known, so ${job.score} is a guess from its title and a few words`}
      >
        {job.score}
      </span>
    )
  const level = job.score >= 60 ? 'high' : job.score >= 40 ? 'mid' : 'low'
  return (
    <span className={`score score-${level}`} title={`Fit score ${job.score} of 100, from the AI’s reading of the description`}>
      {job.score}
    </span>
  )
}

/** Why a job isn't checked yet, and what would change that. */
function uncheckedHint(job: JobItem): string {
  if (job.partial)
    return "Only the alert's snippet is known. Open the posting and save it with the browser extension to add the full description"
  if (job.score_source === 'ai') return "The description doesn't say which skills it requires"
  return 'The AI reads the most promising descriptions a few at a time and hasn’t read this one yet'
}

/** "Not checked", and the score under the old rules, to compare the two. */
export function ScorePills({ job }: { job: JobItem }) {
  if (job.score === null || job.filtered) return null
  return (
    <>
      {!job.checked && (
        <span className="pill" title={uncheckedHint(job)}>
          Not checked
        </span>
      )}
      {job.previous_score !== null && job.previous_score !== job.score && (
        <span className="pill" title="The score before the stricter rules of December 2026">
          Was {job.previous_score}
        </span>
      )}
    </>
  )
}

export function Reasons({ reasons, limit }: { reasons: Reason[]; limit?: number }) {
  const shown = limit ? reasons.slice(0, limit) : reasons
  if (!shown.length) return null
  return (
    <ul className="reasons">
      {shown.map((r, i) => (
        <li key={i} className={r.filter ? 'reason-out' : r.good ? 'reason-good' : 'reason-bad'}>
          {r.filter ? 'Ruled out: ' : ''}
          {r.text}
        </li>
      ))}
    </ul>
  )
}
