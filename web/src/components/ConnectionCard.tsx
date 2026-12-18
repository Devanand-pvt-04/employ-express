import { useState } from 'react'
import { send } from '../api'
import type { CheckResult, Connection, ConnectionKind } from '../api'

type Field = { key: string; label: string; type?: 'text' | 'number' | 'email'; placeholder?: string }

const CONFIG: Record<
  ConnectionKind,
  { title: string; blurb: string; fields: Field[]; secret?: { label: string; placeholder: string } }
> = {
  imap: {
    title: 'Job inbox (IMAP)',
    blurb: 'Reads alert emails and recruiter replies, read-only.',
    fields: [
      { key: 'username', label: 'Job Gmail address', type: 'email' },
      { key: 'host', label: 'Server' },
      { key: 'port', label: 'Port', type: 'number' },
    ],
    secret: { label: 'App password', placeholder: '16-character app password' },
  },
  smtp: {
    title: 'Outgoing email (SMTP)',
    blurb: 'Sends your daily digest from the job Gmail to itself.',
    fields: [
      { key: 'username', label: 'Job Gmail address', type: 'email' },
      { key: 'host', label: 'Server' },
      { key: 'port', label: 'Port', type: 'number' },
      { key: 'from_name', label: 'Sender name' },
    ],
    secret: { label: 'App password', placeholder: 'Same app password as IMAP is fine' },
  },
  telegram: {
    title: 'Telegram bot',
    blurb: 'Phone push for digests and interview alerts.',
    fields: [{ key: 'chat_id', label: 'Your chat ID', placeholder: 'Use Find my chat ID' }],
    secret: { label: 'Bot token', placeholder: '123456789:AA…' },
  },
  llm: {
    title: 'AI model',
    blurb:
      'A hosted model for parsing, scoring and tailoring. Any OpenAI-compatible API works; Groq is free. ' +
      'Leave the key empty to use the instance key, if your admin set one.',
    fields: [
      { key: 'base_url', label: 'API URL', placeholder: 'https://api.groq.com/openai/v1' },
      { key: 'model', label: 'Model', placeholder: 'openai/gpt-oss-20b' },
    ],
    secret: { label: 'API key', placeholder: 'gsk_…' },
  },
  adzuna: {
    title: 'Adzuna job search (optional)',
    blurb:
      'A free key lets the app search Adzuna once a day for your target roles in your locations. ' +
      'Get one at developer.adzuna.com.',
    fields: [{ key: 'app_id', label: 'App ID' }],
    secret: { label: 'App key', placeholder: '32-character app key' },
  },
  jooble: {
    title: 'Jooble job search (optional)',
    blurb: 'A free key (100 searches a day) lets the app search Jooble daily too. Request one from Jooble\'s API page.',
    fields: [{ key: 'host', label: 'Site', placeholder: 'jooble.org' }],
    secret: { label: 'API key', placeholder: 'Key from Jooble\'s email' },
  },
}

type Props = {
  conn: Connection
  onChange: (c: Connection) => void
  onTested: () => void
  /** Inside a setup step: no card frame. */
  bare?: boolean
}

export default function ConnectionCard({ conn, onChange, onTested, bare = false }: Props) {
  const cfg = CONFIG[conn.kind]
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(cfg.fields.map((f) => [f.key, String(conn.settings[f.key] ?? '')])),
  )
  const [secret, setSecret] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [result, setResult] = useState<CheckResult | null>(
    conn.last_test_ok === null
      ? null
      : { ok: conn.last_test_ok, message: conn.last_test_message ?? '', detail: null },
  )

  const dirty =
    secret !== '' || cfg.fields.some((f) => values[f.key] !== String(conn.settings[f.key] ?? ''))

  async function save(): Promise<Connection> {
    const settings = Object.fromEntries(
      cfg.fields.map((f) => [f.key, f.type === 'number' ? Number(values[f.key]) : values[f.key]]),
    )
    const saved = await send<Connection>('PUT', `/api/setup/connections/${conn.kind}`, {
      settings,
      ...(secret ? { secret } : {}),
    })
    setSecret('')
    onChange(saved)
    return saved
  }

  async function run(label: string, fn: () => Promise<void>) {
    setBusy(label)
    try {
      await fn()
    } catch (err) {
      setResult({ ok: false, message: (err as Error).message, detail: null })
    } finally {
      setBusy(null)
    }
  }

  const test = (sendEmail = false) =>
    run(sendEmail ? 'send' : 'test', async () => {
      if (dirty) await save()
      const q = sendEmail ? '?send_email=true' : ''
      setResult(await send<CheckResult>('POST', `/api/setup/connections/${conn.kind}/test${q}`))
      onTested()
    })

  const findChat = () =>
    run('find', async () => {
      if (dirty) await save()
      const updated = await send<Connection>('POST', '/api/setup/connections/telegram/find-chat')
      onChange(updated)
      setValues((v) => ({ ...v, chat_id: String(updated.settings.chat_id ?? '') }))
      setResult({ ok: true, message: 'Chat ID found. Press Test to get a message.', detail: null })
    })

  return (
    <section className={bare ? 'conn conn-bare' : 'card conn'}>
      <div className="conn-head">
        <h3>{cfg.title}</h3>
        <span
          className={`pill ${result === null ? '' : result.ok ? 'pill-ok' : 'pill-bad'}`}
          title={result?.message}
        >
          {result === null ? 'Not tested' : result.ok ? 'Working' : 'Failing'}
        </span>
      </div>
      {!bare && <p className="muted small">{cfg.blurb}</p>}
      <div className="grid2">
        {cfg.fields.map((f) => (
          <label key={f.key}>
            {f.label}
            <input
              type={f.type ?? 'text'}
              placeholder={f.placeholder}
              value={values[f.key]}
              onChange={(e) => setValues({ ...values, [f.key]: e.target.value })}
            />
          </label>
        ))}
        {cfg.secret && (
          <label>
            {cfg.secret.label}
            <input
              type="password"
              autoComplete="off"
              placeholder={conn.has_secret ? 'Saved. Type to replace' : cfg.secret.placeholder}
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
            />
          </label>
        )}
      </div>
      {result && (
        <div className={result.ok ? 'result ok' : 'result error'}>
          {result.message}
          {result.detail && <details><summary>Details</summary><code>{result.detail}</code></details>}
        </div>
      )}
      <div className="actions">
        <button className="secondary" disabled={!!busy || !dirty} onClick={() => run('save', async () => { await save(); setResult(null) })}>
          {busy === 'save' ? 'Saving…' : 'Save'}
        </button>
        <button className="primary" disabled={!!busy} onClick={() => test()}>
          {busy === 'test' ? 'Testing…' : dirty ? 'Save and test' : 'Test'}
        </button>
        {conn.kind === 'smtp' && (
          <button className="secondary" disabled={!!busy} onClick={() => test(true)}>
            {busy === 'send' ? 'Sending…' : 'Send me a test email'}
          </button>
        )}
        {conn.kind === 'telegram' && (
          <button className="secondary" disabled={!!busy} onClick={findChat}>
            {busy === 'find' ? 'Looking…' : 'Find my chat ID'}
          </button>
        )}
      </div>
    </section>
  )
}
