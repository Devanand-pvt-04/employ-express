/* global chrome, eeReadPage */
// The popup: shows what was read from the open page, and sends it to EmployExpress when the user
// presses Save. It signs in with the login cookie of the user's own EmployExpress address.

const $ = (id) => document.getElementById(id)
const VIEWS = ['busy', 'connect', 'message', 'job', 'saved']
const FULL = 200 // shorter than this isn't a description the app can score on

function show(view) {
  for (const v of VIEWS) $(v).hidden = v !== view
}

function say(title, text) {
  $('message-title').textContent = title
  $('message-text').textContent = text
  show('message')
}

/** Show a note, with an optional link after the text. */
function note(id, text, link) {
  const el = $(id)
  el.replaceChildren(text)
  if (link) {
    const a = document.createElement('a')
    a.href = link.url
    a.target = '_blank'
    a.textContent = link.label
    el.append(' ', a)
  }
  el.hidden = !text
}

const pattern = (origin) => {
  const { protocol, hostname } = new URL(origin)
  return `${protocol}//${hostname}/*`
}

async function connectedTo() {
  const { app } = await chrome.storage.local.get('app')
  if (!app) return null
  return (await chrome.permissions.contains({ origins: [pattern(app)] })) ? app : null
}

/** What the open tab shows, or null when the browser doesn't let extensions read it. */
async function readTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  if (!/^https?:/.test(tab?.url ?? '')) return null
  const run = async (target) => {
    await chrome.scripting.executeScript({ target, files: ['read-page.js'] })
    return chrome.scripting.executeScript({ target, func: () => eeReadPage() })
  }
  try {
    const frames = (await run({ tabId: tab.id, allFrames: true })).filter((f) => f.result)
    const page = frames.find((f) => f.frameId === 0)?.result
    if (!page) return null
    // Some pages show the posting in a frame of their own.
    const inner = frames.map((f) => f.result).find((r) => r !== page && r.from !== 'page' && r.jd_text.length >= FULL)
    if (page.from === 'page' && inner) {
      return { ...page, title: inner.title || page.title, company: page.company || inner.company, location: inner.location || page.location, jd_text: inner.jd_text, from: inner.from }
    }
    return page
  } catch {
    return null
  }
}

let app = null
let page = null

async function api(path, options = {}) {
  let res
  try {
    res = await fetch(app + path, { credentials: 'include', signal: AbortSignal.timeout(90000), ...options })
  } catch {
    throw new Error("EmployExpress didn't answer. Check your connection and try again.")
  }
  if (res.ok && res.headers.get('content-type')?.includes('json')) return res.json()
  if (res.status === 401) throw Object.assign(new Error("You're signed out of EmployExpress."), { signIn: true })
  if (res.ok || res.status === 404 || res.status === 405) {
    throw new Error('This EmployExpress is too old for the extension. Deploy its latest version, then try again.')
  }
  const { detail } = await res.json().catch(() => ({}))
  if (typeof detail === 'string') throw new Error(detail)
  throw new Error(detail?.[0]?.msg ? `Couldn't save: ${detail[0].msg}` : `EmployExpress had a problem (${res.status}). Try again in a minute.`)
}

function showError(err) {
  note('job-error', err.message, err.signIn && { url: `${app}/login`, label: 'Sign in, then click the extension again' })
}

function showLength() {
  const n = $('jd').value.trim().length
  $('length').textContent = n ? `${n.toLocaleString()} characters` : ''
}

function showJob() {
  $('title').value = page.title.slice(0, 300)
  $('company').value = page.company.slice(0, 200)
  $('location').value = page.location.slice(0, 300)
  $('jd').value = page.jd_text
  showLength()
  let text = ''
  if (page.jd_text.length < FULL) text = 'No full description found. Paste it below, or select it on the page and click the extension again.'
  else if (page.from === 'page') text = "This page doesn't mark its job description, so the whole page was read. To save only the description, select it on the page and click the extension again."
  else if (!page.title || !page.company) text = "Couldn't read everything. Fill in what's missing."
  note('job-note', text)
  show('job')
  $(!page.title ? 'title' : !page.company ? 'company' : 'save').focus()
  // Finds a lapsed sign-in early, and wakes the server while the user looks the job over.
  api('/api/auth/me').catch((err) => err.signIn && showError(err))
}

function showSaved(job) {
  $('saved-title').textContent = job.description_added ? 'Description added' : job.created ? 'Job saved' : 'Already in EmployExpress'
  const name = `${job.title} at ${job.company}`
  $('saved-text').textContent = job.description_added
    ? `${name} was already in your jobs. It now has its full description and a new score, and it's saved.`
    : job.created
      ? `${name}${job.partial ? ', without its full description.' : ''}`
      : `${name} is in your saved jobs.`
  $('score-line').hidden = job.score === null
  $('score').textContent = job.score
  $('reasons').replaceChildren(
    ...job.reasons.slice(0, 5).map((r) => {
      const li = document.createElement('li')
      li.textContent = r.text
      if (r.good) li.className = 'good'
      return li
    }),
  )
  // A job already applied to lives on the tracker.
  const applied = job.application_state && !['saved', 'applying'].includes(job.application_state)
  if (applied && !job.description_added) $('saved-text').textContent = `${name} is on your tracker: you've applied to it.`
  $('open').href = applied ? `${app}/tracker?app=${job.application_id}` : `${app}/jobs?open=${job.id}`
  show('saved')
  $('open').focus()
}

async function start() {
  ;[app, page] = await Promise.all([connectedTo(), readTab()])
  const here = page?.isApp ? new URL(page.url).origin : ''
  if (!app) {
    const { app: earlier } = await chrome.storage.local.get('app')
    $('address').value = here || earlier || ''
    if (here) $('connect-help').textContent = 'This is your EmployExpress. Connect to save job pages to it.'
    return show('connect')
  }
  $('connected').textContent = `Saves to ${new URL(app).host}`
  $('footer').hidden = false
  if (page?.isApp) return say('Connected', 'Open a job on LinkedIn, Naukri, Indeed or a company site, then click the extension there.')
  if (!page) return say("Can't read this page", 'Open a job page and click the extension there.')
  showJob()
}

$('connect').addEventListener('submit', async (e) => {
  e.preventDefault()
  let origin
  try {
    const typed = $('address').value.trim()
    const url = new URL(/^https?:\/\//.test(typed) ? typed : `https://${typed}`)
    if (url.protocol === 'http:' && !['localhost', '127.0.0.1'].includes(url.hostname)) url.protocol = 'https:'
    origin = url.origin
  } catch {
    return note('connect-error', "That isn't a web address.")
  }
  // Saved first: Chrome may close the popup while it asks for permission. Not awaited, so the
  // request still counts as part of the click.
  chrome.storage.local.set({ app: origin })
  const allowed = await chrome.permissions.request({ origins: [pattern(origin)] })
  if (!allowed) return note('connect-error', 'The browser needs your permission to reach that address.')
  note('connect-error', '')
  show('busy')
  start()
})

$('job').addEventListener('submit', async (e) => {
  e.preventDefault()
  note('job-error', '')
  $('save').disabled = true
  $('save').textContent = 'Saving and scoring…'
  try {
    showSaved(
      await api('/api/discovery/jobs/page', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: page.url, title: $('title').value, company: $('company').value, location: $('location').value, jd_text: $('jd').value }),
      }),
    )
  } catch (err) {
    showError(err)
  } finally {
    $('save').disabled = false
    $('save').textContent = 'Save job'
  }
})

$('jd').addEventListener('input', showLength)
$('change').addEventListener('click', () => {
  $('address').value = app
  $('footer').hidden = true
  show('connect')
})

start()
