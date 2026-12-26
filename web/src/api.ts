export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

function detailToMessage(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => {
        const field = d.loc?.filter((p) => p !== 'body').join(' › ')
        const msg = (d.msg ?? '').replace(/^Value error, /, '')
        return field ? `${field}: ${msg}` : msg
      })
      .join('; ')
  }
  return 'Something went wrong'
}

/** Fired when the session cookie has expired, so the app can show the sign-in page instead of
 * a page full of errors. */
export const UNAUTHORIZED_EVENT = 'ee:unauthorized'

function checkSession(path: string, res: Response) {
  if (res.status === 401 && !path.startsWith('/api/auth/')) {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
  }
}

/** Fired after any change that can move the tracker's counts (applying, resolving a review,
 * saving a job), so the nav badge refreshes then instead of on every page change. */
export const TRACKER_CHANGED_EVENT = 'ee:tracker-changed'

function changesTracker(path: string, method: string): boolean {
  return method !== 'GET' && (path.startsWith('/api/tracker/') || path.startsWith('/api/discovery/jobs'))
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    credentials: 'same-origin',
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
  })
  checkSession(path, res)
  if (res.ok && changesTracker(path, (init.method ?? 'GET').toUpperCase())) {
    window.dispatchEvent(new Event(TRACKER_CHANGED_EVENT))
  }
  if (res.status === 204) return undefined as T
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(res.status, detailToMessage(body.detail))
  return body as T
}

export const send = <T>(method: string, path: string, body?: unknown) =>
  api<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) })

// --- types mirrored from backend/app/schemas.py ---

export type User = { id: number; email: string; display_name: string; timezone: string }
export type InstanceInfo = { users: number; max_users: number; signup_open: boolean }

export type WorkMode = 'remote' | 'hybrid' | 'onsite'
export type Role = { title: string; synonyms: string[] }

export type Preferences = {
  roles: Role[]
  stacks: string[]
  exp_min: number | null
  exp_max: number | null
  locations: string[]
  work_modes: WorkMode[]
  notice_period_days: number | null
  currency: string
  current_ctc: number | null
  expected_ctc: number | null
  include_keywords: string[]
  exclude_keywords: string[]
  excluded_companies: string[]
  score_threshold: number
  digest_size: number
  digest_time: string
  notify_email: boolean
  notify_telegram: boolean
  ghosted_after_days: number
  follow_up_after_days: number
  auto_move_status: boolean
  notify_instant: boolean
  notify_matches: boolean
  alert_threshold: number
  discover_search: boolean
  discover_explore: boolean
  discover_startups: boolean
  search_country: string
  updated_at?: string | null
}

export type SetupStep = {
  key: string
  group: string
  title: string
  why: string
  how_to: string[]
  links: { label: string; url: string }[]
  optional: boolean
  auto: string | null
  done: boolean
}

export type ConnectionKind = 'imap' | 'smtp' | 'telegram' | 'llm' | 'adzuna' | 'jooble'

export type Connection = {
  kind: ConnectionKind
  settings: Record<string, string | number | boolean | null>
  has_secret: boolean
  last_test_ok: boolean | null
  last_test_message: string | null
  last_tested_at: string | null
}

export type CheckResult = { ok: boolean; message: string; detail: string | null }

/** POST a file as multipart form data (the JSON helpers above can't). */
export async function upload<T>(path: string, form: FormData): Promise<T> {
  const res = await fetch(path, { method: 'POST', credentials: 'same-origin', body: form })
  checkSession(path, res)
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(res.status, detailToMessage(body.detail))
  return body as T
}

// --- profile (Milestone 2) ---

export type FactKind =
  | 'role'
  | 'project'
  | 'achievement'
  | 'skill'
  | 'education'
  | 'link'
  | 'certification'
export type FactSource = 'resume' | 'linkedin' | 'user' | 'claude'

export type FactFields = {
  kind: FactKind
  title: string
  org: string
  location: string
  start: string
  end: string
  current: boolean
  text: string
  metrics: string[]
  url: string
  tags: string[]
  in_resume: boolean
}

export type Fact = FactFields & {
  id: number
  parent_id: number | null
  sort_order: number
  source: FactSource
  verified_at: string | null
  updated_at: string | null
}

export type FactDraft = FactFields & { children: FactDraft[] }

export type Contact = {
  full_name: string
  headline: string
  email: string
  phone: string
  location: string
  summary: string
}

export type Profile = { contact: Contact; facts: Fact[] }

export type ImportPreview = {
  source: FactSource
  contact: Contact
  facts: FactDraft[]
  used_ai: boolean
  warnings: string[]
}

export type ApplyResult = { added: number; updated: number; deleted: number }

export type ProposedChange = {
  op: 'add' | 'update' | 'delete'
  fact_id: number | null
  before: Fact | null
  after: FactDraft | null
  parent_id: number | null
  reason: string
  warnings: string[]
}

export type PromptReplyPreview = { changes: ProposedChange[]; errors: string[] }

// --- discovery (Milestone 3) ---

export type AtsKind = 'greenhouse' | 'lever' | 'ashby' | 'workable' | 'smartrecruiters'

export type WatchedCompany = {
  id: number
  name: string
  careers_url: string
  ats: AtsKind | null
  ats_label: string | null
  board_token: string | null
  board_url: string | null
  last_polled_at: string | null
  next_poll_at: string | null
  poll_ok: boolean | null
  poll_message: string
  open_jobs: number
}

export type WatchResult = { company: WatchedCompany; message: string; new_jobs: number }
export type Suggestion = {
  company: WatchedCompany
  alert_jobs: number
  found_via: 'alert' | 'search' | 'startups' | 'companies' | 'explore' | ''
}

export type MatchStatus = 'new' | 'shown' | 'saved' | 'dismissed'
export type JobSource = { source: string; site: string; label: string; url: string }

export type JobItem = {
  id: number
  title: string
  company: string
  company_id: number
  location: string
  work_mode: WorkMode | null
  url: string
  partial: boolean
  posted_at: string | null
  first_seen: string
  changed_at: string | null
  closed_at: string | null
  status: MatchStatus
  via: string
  sources: JobSource[]
  score: number | null
  score_source: 'ai' | 'keywords' | null
  /** The job's requirements are known; otherwise the score is a guess, 50 at most. */
  checked: boolean
  /** The score under the rules before December 2026. */
  previous_score: number | null
  filtered: boolean
  reasons: Reason[]
  application_id: number | null
  application_state: AppState | null
}

export type Reason = { good: boolean; text: string; kind?: string; filter?: boolean }

export type ParsedJD = {
  required_skills: string[]
  /** Missing on jobs read before core skills were asked for. */
  core_skills?: string[]
  nice_to_have_skills: string[]
  years_min: number | null
  years_max: number | null
  location: string
  work_mode: string
  salary: { min: number | null; max: number | null; currency: string; period: string } | null
  seniority: string
}

export type JobDetail = JobItem & { jd_text: string; parsed: ParsedJD | null }
export type JobPage = { items: JobItem[]; total: number }
export type BulkResult = { updated: number }

export type DiscoveryStatus = {
  inbox: {
    configured: boolean
    last_run_at: string | null
    last_ok: boolean | null
    last_message: string
    emails_read: number
    alerts_parsed: number
    jobs_found: number
    unparsed: { subject: string; from: string; at: string }[]
  }
  adapters: { ats: AtsKind; label: string; companies: number; failing: number; last_polled_at: string | null }[]
  ai_available: boolean
  sources: SourceHealth[]
  explore: {
    enabled: boolean
    companies: number
    startups_listed: number
    startups_with_board: number
    jobs: number
  } | null
}

export type SourceHealth = {
  source: 'adzuna' | 'jooble' | 'himalayas' | 'startups' | 'companies'
  label: string
  enabled: boolean
  needs_key: boolean
  has_key: boolean
  last_run_at: string | null
  next_run_at: string | null
  last_ok: boolean | null
  last_message: string
  results: number
  added: number
}

export type MatchingStatus = {
  scored: number
  unscored: number
  ai_read: number
  above_threshold: number
  ai_available: boolean
  email_ready: boolean
  telegram_ready: boolean
  last_scored_at: string | null
  digest_sent_at: string | null
  digest_ok: boolean | null
  digest_message: string
  next_digest_at: string | null
  digest_due: boolean
}

export type DigestPreview = { subject: string; text: string; jobs: number; more: number }

/** "3 h ago", "2 days ago": for times the server sends in UTC ISO format. */
export function ago(iso: string | null): string {
  if (!iso) return 'never'
  const t = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z').getTime()
  const s = Math.max(0, (Date.now() - t) / 1000)
  if (s < 90) return 'just now'
  if (s < 5400) return `${Math.round(s / 60)} min ago`
  if (s < 129600) return `${Math.round(s / 3600)} h ago`
  return `${Math.round(s / 86400)} days ago`
}

/** POST a JSON body and open the PDF it returns in a new tab. */
export async function openPdf(path: string, body: unknown): Promise<void> {
  const tab = window.open('', '_blank')
  const res = await fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    tab?.close()
    const err = await res.json().catch(() => ({}))
    throw new ApiError(res.status, detailToMessage(err.detail))
  }
  const url = URL.createObjectURL(await res.blob())
  if (tab) tab.location.href = url
  else window.location.href = url
}

// --- tailoring (Milestone 5) ---

export type PlanBullet = { fact_id: number; text: string }
export type TailorPlan = {
  v: number
  summary: string
  summary_fact_ids: number[]
  items: { fact_id: number; bullets: PlanBullet[] }[]
  skills: { fact_id: number; tags: string[] }[]
  extra_skills: string[]
}
export type ResumeEntry = {
  title: string
  org: string
  location: string
  dates: string
  url: string
  text: string
  bullets: string[]
  tags: string[]
}
export type ResumeSection =
  | { kind: 'skill'; title: string; items: { title: string; tags: string[] }[] }
  | { kind: 'achievement'; title: string; items: string[] }
  | { kind: 'role' | 'project' | 'education' | 'certification'; title: string; items: ResumeEntry[] }
export type ResumeData = {
  name: string
  headline: string
  contact: string[]
  summary: string
  sections: ResumeSection[]
}
export type BulletChange = { fact_id: number | null; original: string; text: string; note: string }
export type GapTerm = { term: string; required: boolean; fact_ids: number[] }
export type GapReport = { present: GapTerm[]; missing_true: GapTerm[]; missing_untrue: GapTerm[] }
export type SavedDocument = {
  id: number
  kind: string
  job_id: number | null
  title: string
  created_at: string
  sent_at: string | null
}
export type TailorPreview = {
  job_id: number
  title: string
  company: string
  used_ai: boolean
  plan: TailorPlan
  master: ResumeData
  tailored: ResumeData
  changes: BulletChange[]
  gap: GapReport
  warnings: string[]
  documents: SavedDocument[]
}
export type RenderedPlan = { plan: TailorPlan; data: ResumeData; gap: GapReport }
export type TailoredDocument = SavedDocument & { plan: TailorPlan; data: ResumeData; gap: GapReport | null }

// --- LinkedIn coach (Milestone 5) ---

export type LinkedInPosition = {
  title: string
  company: string
  location: string
  start: string
  end: string
  current: boolean
  description: string
}
export type LinkedInProfile = {
  source: 'pdf' | 'export'
  name: string
  headline: string
  location: string
  about: string
  skills: string[]
  top_skills: string[]
  positions: LinkedInPosition[]
  education: string[]
  certifications: string[]
}
export type CoachEdit = {
  id: string
  section: string
  title: string
  current: string
  suggested: string
  why: string
  fact_ids: number[]
  applied_at: string | null
}
export type CoachIssue = {
  id: string
  area: string
  text: string
  linkedin: string
  fact_bank: string
  fact_ids: number[]
  add_skills: string[]
  add_role: LinkedInPosition | null
}
export type JdSkill = { skill: string; count: number; on_linkedin: boolean; in_fact_bank: boolean }
export type CoachAudit = {
  id: number
  created_at: string
  profile: LinkedInProfile
  edits: CoachEdit[]
  issues: CoachIssue[]
  jd_skills: JdSkill[]
  jd_basis: string
  notes: string[]
}
export type CoachStatus = { last_audit_at: string | null; applied: number; edits: number; reminder: string }

// --- application tracking (Milestone 6) ---

export type AppState =
  | 'saved'
  | 'applying'
  | 'applied'
  | 'screening'
  | 'interview'
  | 'offer'
  | 'rejected'
  | 'withdrawn'
  | 'ghosted'

/** Not submitted yet: removing or dismissing the job takes these off the tracker. */
export const NOT_APPLIED: AppState[] = ['saved', 'applying']

/** What dismissing a job says: one already applied to stays in the tracker. */
export function dismissedText(job: JobItem): string {
  const state = job.application_state
  return state && !NOT_APPLIED.includes(state)
    ? `Dismissed ${job.title}. It stays in your tracker as ${STATE_LABELS[state]}.`
    : `Dismissed ${job.title}.`
}

export const STATE_LABELS: Record<AppState, string> = {
  saved: 'Saved',
  applying: 'Applying',
  applied: 'Applied',
  screening: 'Screening',
  interview: 'Interview',
  offer: 'Offer',
  rejected: 'Rejected',
  withdrawn: 'Withdrawn',
  ghosted: 'Ghosted',
}

export type AppContact = { name: string; email: string; role: string }
export type AppInterview = { at: string; title: string; note: string }
export type AppDocument = { id: number; title: string; created_at: string; sent_at: string | null }

export type Application = {
  id: number
  job_id: number
  title: string
  company: string
  location: string
  url: string
  job_closed: boolean
  state: AppState
  applied_at: string | null
  last_event_at: string | null
  follow_up_at: string | null
  follow_up_due: boolean
  notes: string
  contacts: AppContact[]
  interviews: AppInterview[]
  document: AppDocument | null
  review: number
  created_at: string
}

export type AppEvent = {
  id: number
  application_id: number | null
  kind: 'email' | 'status_change' | 'reminder'
  from_state: string
  to_state: string
  source: string
  email_from: string
  email_subject: string
  email_snippet: string
  email_at: string | null
  classification: string
  confidence: number | null
  classified_by: string
  suggested_state: string
  needs_review: boolean
  resolution: string
  created_at: string
  can_undo: boolean
}

export type ApplicationDetail = Application & { events: AppEvent[]; documents: AppDocument[] }
export type SavedJob = { job_id: number; title: string; company: string; location: string; url: string; score: number | null }
export type TrackerBoard = { applications: Application[]; saved_jobs: SavedJob[]; review: number }
export type AppChoice = { id: number; label: string; state: string }
export type ReviewItem = AppEvent & { application: AppChoice | null; candidates: AppChoice[] }
export type TrackerSummary = { review: number; follow_ups_due: number }

export const EMAIL_KINDS: Record<string, string> = {
  received: 'Application received',
  rejection: 'Rejection',
  assessment: 'Assessment',
  interview: 'Interview invite',
  offer: 'Offer',
  other: 'Reply',
}

// --- Today page ---

export type HomeApp = {
  application_id: number
  title: string
  company: string
  state: AppState
  applied_at: string | null
  follow_up_at: string | null
}
export type HomeInterview = { application_id: number; title: string; company: string; at: string; round: string }
export type Home = {
  setup: { done: number; required: number; next_key: string | null; next_title: string | null; has_roles: boolean }
  counts: {
    good_matches: number
    unread_matches: number
    follow_ups_due: number
    review: number
    active_applications: number
    upcoming_interviews: number
  }
  top_matches: JobItem[]
  follow_ups: HomeApp[]
  interviews: HomeInterview[]
  digest: {
    enabled: boolean
    channels: string[]
    next_at: string | null
    sent_at: string | null
    ok: boolean | null
    message: string
  }
  inbox: { configured: boolean; last_run_at: string | null; last_ok: boolean | null; message: string }
  ai_available: boolean
  threshold: number
}

/** A server time (UTC ISO, with or without an offset) as a Date. */
export function parseTime(iso: string): Date {
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z')
}

/** "Fri 20 Dec, 3:00 pm" in the browser's timezone. */
export function when(iso: string): string {
  return parseTime(iso).toLocaleString(undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
  })
}
