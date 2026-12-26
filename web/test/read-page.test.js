// How the browser extension reads job pages, on small copies of each site's markup.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { JSDOM } from 'jsdom'

const script = readFileSync(new URL('../extension/read-page.js', import.meta.url), 'utf8')
const JD = 'You will build payment APIs in Python and FastAPI, with PostgreSQL on AWS. '.repeat(4)

function read(url, html, selected = '') {
  const { window } = new JSDOM(html, { url, runScripts: 'outside-only' })
  window.eval(script)
  return window.eeReadPage(window.document, url, selected)
}

const data = (over = {}) =>
  `<script type="application/ld+json">${JSON.stringify({
    '@type': 'JobPosting',
    title: 'Backend Engineer',
    hiringOrganization: { name: 'Acme Labs' },
    jobLocation: { address: { addressLocality: 'Pune', addressCountry: 'IN' } },
    description: `<p>${JD}</p><ul><li>Python</li><li>AWS</li></ul>`,
    ...over,
  })}</script>`

test('LinkedIn job page with named classes', () => {
  const p = read(
    'https://www.linkedin.com/jobs/view/4012345678/',
    `<title>(3) Backend Engineer | Acme Labs | LinkedIn</title><main>
     <div class="job-details-jobs-unified-top-card__company-name"><a href="/company/acme">Acme Labs</a></div>
     <div class="job-details-jobs-unified-top-card__job-title"><h1>Backend Engineer</h1></div>
     <div class="job-details-jobs-unified-top-card__primary-description-container"><span>Bengaluru, Karnataka, India</span> · <span>2 weeks ago</span> · <span>Over 100 applicants</span></div>
     <button><span>Hybrid</span></button>
     <div id="job-details"><h2>About the job</h2><p>${JD}</p></div></main>`,
  )
  assert.deepEqual([p.title, p.company, p.location, p.from], ['Backend Engineer', 'Acme Labs', 'Bengaluru, Karnataka, India (Hybrid)', 'job'])
  assert.match(p.jd_text, /payment APIs/)
})

test('LinkedIn job page whose class names mean nothing', () => {
  const p = read(
    'https://www.linkedin.com/jobs/view/4012345678/',
    `<title>Backend Engineer | Acme Labs | LinkedIn</title><main>
     <div class="_a1"><p>Pune, Maharashtra, India · Reposted 3 days ago · 40 applicants</p></div>
     <div class="_b2"><div><h2>About the job</h2></div><div><p>${JD}</p></div></div>
     <div><h2>More jobs</h2><p>${'Other job. '.repeat(40)}</p></div></main>`,
  )
  assert.deepEqual([p.title, p.company, p.location, p.from], ['Backend Engineer', 'Acme Labs', 'Pune, Maharashtra, India', 'job'])
  assert.ok(p.jd_text.startsWith('You will build') && !p.jd_text.includes('Other job'))
})

test('LinkedIn search page: the open job, not the search', () => {
  const p = read(
    'https://www.linkedin.com/jobs/search/?currentJobId=4012345678',
    `<title>(2) python jobs in Pune | LinkedIn</title><main>
     <a href="/jobs/view/4099999999/">Other Job</a>
     <a href="/jobs/view/4012345678/?x=1"><span aria-hidden="true">Backend Engineer</span><span class="visually-hidden">Backend Engineer with verification</span></a>
     <div id="job-details">${JD}</div></main>`,
  )
  assert.equal(p.title, 'Backend Engineer')
  assert.equal(p.company, '') // asked for, not guessed
})

test('LinkedIn page seen signed out', () => {
  const p = read(
    'https://in.linkedin.com/jobs/view/backend-engineer-at-acme-4012345678',
    `<title>Acme Labs hiring Backend Engineer in Pune, Maharashtra, India | LinkedIn</title><main><div class="show-more-less-html__markup">${JD}</div></main>`,
  )
  assert.deepEqual([p.title, p.company, p.location], ['Backend Engineer', 'Acme Labs', 'Pune, Maharashtra, India'])
})

test('Naukri: experience and key skills join the description', () => {
  const p = read(
    'https://www.naukri.com/job-listings-x-161226001234',
    `<h1 class="styles_jd-header-title__rZwM1">Backend Engineer</h1>
     <div class="styles_jd-header-comp-name__MvqAI"><a>Acme Labs</a><span>4.1 (20 reviews)</span></div>
     <div class="styles_jhc__exp__k_giM">0 - 2 years</div><span class="styles_jhc__location__W_pVs">Pune</span>
     <section class="styles_JDC__dang-inner-html__h0K4t"><p>${JD}</p></section>
     <div class="styles_key-skill__GIPn_"><a>Python</a><a>AWS</a></div>`,
  )
  assert.deepEqual([p.title, p.company, p.location], ['Backend Engineer', 'Acme Labs', 'Pune'])
  assert.ok(p.jd_text.startsWith('Experience: 0 - 2 years\nKey skills: Python, AWS\n\nYou will'))
})

test('Naukri with a new layout falls back to the page data', () => {
  const p = read('https://www.naukri.com/job-listings-x-161226001234', `<h1>Jobs</h1>${data()}`)
  assert.deepEqual([p.title, p.company, p.location, p.from], ['Backend Engineer', 'Acme Labs', 'Pune, IN', 'job'])
})

test('Indeed search page', () => {
  const p = read(
    'https://in.indeed.com/jobs?q=x&vjk=0123456789abcdef',
    `<h1>python jobs in Pune</h1><h2 data-testid="jobsearch-JobInfoHeader-title">Backend Engineer - job post</h2>
     <div data-testid="inlineHeader-companyName">Acme Labs</div><div data-testid="inlineHeader-companyLocation">Pune</div>
     <div id="jobDescriptionText">${JD}</div>`,
  )
  assert.deepEqual([p.title, p.company, p.location, p.from], ['Backend Engineer', 'Acme Labs', 'Pune', 'job'])
})

test('company page with job data', () => {
  const p = read('https://acme.com/jobs/1', `<h1>Careers</h1>${data({ jobLocationType: 'TELECOMMUTE' })}`)
  assert.deepEqual([p.title, p.company, p.location], ['Backend Engineer', 'Acme Labs', 'Pune, IN (Remote)'])
  assert.ok(p.jd_text.endsWith('\n- Python\n- AWS'))
})

test('a list of jobs, or broken data, is not mistaken for one job', () => {
  const p = read('https://acme.com/jobs', `<title>Open roles</title><main>${JD}</main>${data()}${data({ title: 'Data Analyst' })}<script type="application/ld+json">{oops</script>`)
  assert.deepEqual([p.title, p.company, p.from], ['Open roles', 'Acme', 'page'])
})

test('plain company page, and a selection on it', () => {
  const html = `<title>Backend Engineer at Acme Labs</title><nav>Home</nav><h1>Backend Engineer</h1><main><p>${JD}</p><script>x()</script></main>`
  const p = read('https://careers.acme.io/1', html)
  assert.deepEqual([p.title, p.company, p.from], ['Backend Engineer', 'Acme Labs', 'page'])
  assert.ok(!p.jd_text.includes('x()'))
  const chosen = 'Only this part. '.repeat(20)
  const s = read('https://careers.acme.io/1', html, chosen)
  assert.deepEqual([s.jd_text, s.from], [chosen.trim(), 'selection'])
})
