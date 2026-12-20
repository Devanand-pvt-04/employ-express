/** Grey placeholder blocks shaped like the page that's loading, so the layout doesn't jump. */
export function SkeletonLines({ rows = 3 }: { rows?: number }) {
  return (
    <div className="skeleton-rows" aria-hidden>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton-row">
          <span className="skeleton skeleton-badge" />
          <div className="skeleton-text">
            <span className="skeleton" style={{ width: `${60 - (i % 3) * 12}%` }} />
            <span className="skeleton skeleton-sm" style={{ width: `${38 + (i % 2) * 14}%` }} />
          </div>
        </div>
      ))}
    </div>
  )
}

export function PageSkeleton() {
  return (
    <div className="page" role="status" aria-label="Loading">
      <span className="skeleton skeleton-h1" />
      <span className="skeleton skeleton-sm" style={{ width: '40%' }} />
      <div className="card" style={{ marginTop: '1.25rem' }}>
        <SkeletonLines rows={4} />
      </div>
    </div>
  )
}
