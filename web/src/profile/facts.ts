import type { Fact, FactDraft, FactFields, FactKind } from '../api'

export const KINDS: { kind: FactKind; label: string; add: string }[] = [
  { kind: 'role', label: 'Experience', add: 'Add a role' },
  { kind: 'project', label: 'Projects', add: 'Add a project' },
  { kind: 'skill', label: 'Skills', add: 'Add a skill group' },
  { kind: 'education', label: 'Education', add: 'Add education' },
  { kind: 'certification', label: 'Certifications', add: 'Add a certification' },
  { kind: 'achievement', label: 'Other achievements', add: 'Add an achievement' },
  { kind: 'link', label: 'Links', add: 'Add a link' },
]

export const KIND_NAME: Record<FactKind, string> = {
  role: 'Role',
  project: 'Project',
  achievement: 'Achievement',
  skill: 'Skill group',
  education: 'Education',
  link: 'Link',
  certification: 'Certification',
}

export const SOURCE_NAME = {
  resume: 'from resume',
  linkedin: 'from LinkedIn',
  user: 'added by you',
  claude: 'from Claude',
} as const

export const emptyFact = (kind: FactKind): FactFields => ({
  kind,
  title: '',
  org: '',
  location: '',
  start: '',
  end: '',
  current: false,
  text: '',
  metrics: [],
  url: '',
  tags: [],
  in_resume: true,
})

/** Only the editable fields, e.g. to send a fact back in a PATCH. */
export const fieldsOf = (f: Fact | FactDraft | FactFields): FactFields => ({
  kind: f.kind,
  title: f.title,
  org: f.org,
  location: f.location,
  start: f.start,
  end: f.end,
  current: f.current,
  text: f.text,
  metrics: f.metrics,
  url: f.url,
  tags: f.tags,
  in_resume: f.in_resume,
})

const MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')
const month = (v: string) => (v.length === 7 ? `${MONTHS[Number(v.slice(5)) - 1]} ${v.slice(0, 4)}` : v)

export function dates(f: FactFields): string {
  const start = month(f.start)
  const end = f.current ? 'Present' : month(f.end)
  if (start && end && start !== end) return `${start} – ${end}`
  return start || end
}

/** One line that names a fact, for lists and change previews. */
export function headline(f: FactFields): string {
  switch (f.kind) {
    case 'achievement':
      return f.text || f.title
    case 'skill':
      return `${f.title || 'Skills'}: ${f.tags.join(', ')}`
    case 'link':
      return `${f.title || 'Link'}: ${f.url}`
    default:
      return [f.title, f.org].filter(Boolean).join(', ') || f.text
  }
}

export const shortDate = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : ''
