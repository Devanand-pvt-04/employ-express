import { useState } from 'react'
import type { FormEvent } from 'react'
import type { FactFields, FactKind } from '../api'
import TagInput from '../components/TagInput'
import { KIND_NAME } from './facts'

type Field = 'title' | 'org' | 'location' | 'dates' | 'text' | 'metrics' | 'url' | 'tags'

const LAYOUT: Record<FactKind, { fields: Field[]; labels: Partial<Record<Field, string>> }> = {
  role: {
    fields: ['title', 'org', 'location', 'dates', 'text', 'tags'],
    labels: { title: 'Job title', org: 'Company', text: 'Description (optional)', tags: 'Skills used' },
  },
  project: {
    fields: ['title', 'url', 'dates', 'text', 'tags'],
    labels: { title: 'Project name', text: 'What it is', tags: 'Tech used' },
  },
  achievement: {
    fields: ['text', 'metrics', 'tags'],
    labels: { text: 'What you did and the result', tags: 'Skills used' },
  },
  skill: { fields: ['title', 'tags'], labels: { title: 'Group name, e.g. Languages', tags: 'Skills' } },
  education: {
    fields: ['title', 'org', 'location', 'dates', 'text'],
    labels: { title: 'Degree', org: 'Institution', text: 'Grade or notes (optional)' },
  },
  certification: {
    fields: ['title', 'org', 'dates', 'url'],
    labels: { title: 'Certification', org: 'Issuer', url: 'Credential link' },
  },
  link: { fields: ['title', 'url'], labels: { title: 'Site, e.g. GitHub' } },
}

const DEFAULT_LABEL: Record<Field, string> = {
  title: 'Title',
  org: 'Organisation',
  location: 'Location',
  dates: 'Dates',
  text: 'Text',
  metrics: 'Numbers and results, e.g. 40% faster',
  url: 'Link',
  tags: 'Skills',
}

type Props = {
  initial: FactFields
  onSave: (fact: FactFields) => Promise<void>
  onCancel: () => void
  saveLabel?: string
}

export default function FactForm({ initial, onSave, onCancel, saveLabel = 'Save' }: Props) {
  const [f, setF] = useState<FactFields>(initial)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { fields, labels } = LAYOUT[f.kind]
  const label = (field: Field) => labels[field] ?? DEFAULT_LABEL[field]
  const set = <K extends keyof FactFields>(key: K, value: FactFields[K]) => setF({ ...f, [key]: value })

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      await onSave(f)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="fact-form" onSubmit={submit} aria-label={`${KIND_NAME[f.kind]} details`}>
      <div className="grid2">
        {fields.includes('title') && (
          <label>
            {label('title')}
            <input value={f.title} onChange={(e) => set('title', e.target.value)} />
          </label>
        )}
        {fields.includes('org') && (
          <label>
            {label('org')}
            <input value={f.org} onChange={(e) => set('org', e.target.value)} />
          </label>
        )}
        {fields.includes('location') && (
          <label>
            {label('location')}
            <input value={f.location} onChange={(e) => set('location', e.target.value)} />
          </label>
        )}
        {fields.includes('url') && (
          <label>
            {label('url')}
            <input type="url" value={f.url} placeholder="https://" onChange={(e) => set('url', e.target.value)} />
          </label>
        )}
      </div>
      {fields.includes('dates') && (
        <div className="row dates">
          <label>
            From
            <input placeholder="YYYY-MM" value={f.start} onChange={(e) => set('start', e.target.value)} />
          </label>
          <label>
            To
            <input
              placeholder="YYYY-MM"
              value={f.current ? '' : f.end}
              disabled={f.current}
              onChange={(e) => set('end', e.target.value)}
            />
          </label>
          <label className="check">
            <input type="checkbox" checked={f.current} onChange={(e) => set('current', e.target.checked)} />
            Ongoing
          </label>
        </div>
      )}
      {fields.includes('text') && (
        <label>
          {label('text')}
          <textarea rows={f.kind === 'achievement' ? 2 : 3} value={f.text} onChange={(e) => set('text', e.target.value)} />
        </label>
      )}
      {fields.includes('metrics') && (
        <label>
          {label('metrics')}
          <TagInput label={label('metrics')} placeholder="Press Enter after each" value={f.metrics} onChange={(v) => set('metrics', v)} />
        </label>
      )}
      {fields.includes('tags') && (
        <label>
          {label('tags')}
          <TagInput label={label('tags')} placeholder="Press Enter after each" value={f.tags} onChange={(v) => set('tags', v)} />
        </label>
      )}
      {error && <p className="error small">{error}</p>}
      <div className="actions">
        <button className="primary" type="submit" disabled={busy}>
          {busy ? 'Saving…' : saveLabel}
        </button>
        <button className="secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}
