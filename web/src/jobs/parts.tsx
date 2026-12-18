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
  const level = job.score >= 70 ? 'high' : job.score >= 45 ? 'mid' : 'low'
  const how = job.score_source === 'ai' ? 'from the AI’s reading of the description' : 'from keywords in the text'
  return (
    <span className={`score score-${level}`} title={`Fit score ${job.score} of 100, ${how}`}>
      {job.score}
    </span>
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
