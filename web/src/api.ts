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

export type ConnectionKind = 'imap' | 'smtp' | 'telegram' | 'llm'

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
