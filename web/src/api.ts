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

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    credentials: 'same-origin',
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
  })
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
  found_via: 'alert' | 'search' | 'startups' | 'explore' | ''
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
  filtered: boolean
  reasons: Reason[]
}

export type Reason = { good: boolean; text: string; kind?: string; filter?: boolean }

export type ParsedJD = {
  required_skills: string[]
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
  source: 'adzuna' | 'jooble' | 'himalayas' | 'startups'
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
