// Reads the job on the page the user has open. Runs only when they click the extension; it
// changes nothing on the page, follows no links and makes no requests.
//
// Each field comes from the first of these that has it: what the user selected (description
// only), the site's own layout (LinkedIn, Naukri, Indeed), the schema.org JobPosting data that
// job pages carry for search engines, then the page's headings and main text.
;(() => {
  const MIN_DESCRIPTION = 200
  const MAX_DESCRIPTION = 60000
  const SKIP = 'script,style,noscript,template,svg,button,input,select,textarea,[hidden],.visually-hidden,.sr-only'
  const BLOCK = new Set(
    'ADDRESS ARTICLE ASIDE BLOCKQUOTE DD DIV DL DT FIGURE FOOTER FORM H1 H2 H3 H4 H5 H6 HEADER HR LI MAIN NAV OL P PRE SECTION TABLE TR UL'.split(' '),
  )

  const squash = (s) => (s || '').replace(/\s+/g, ' ').trim()

  /** Readable text of an element, keeping paragraph and list breaks. */
  function textOf(root) {
    let out = ''
    const walk = (node) => {
      if (node.nodeType === 3) {
        out += node.data.replace(/\s+/g, ' ')
        return
      }
      if (node.nodeType !== 1 || node.matches(SKIP)) return
      if (node.tagName === 'BR') {
        out += '\n'
        return
      }
      const block = BLOCK.has(node.tagName)
      if (block) out += '\n'
      if (node.tagName === 'LI') out += '- '
      node.childNodes.forEach(walk)
      if (block) out += '\n'
    }
    if (root) walk(root)
    return out
      .split('\n')
      .map(squash)
      .join('\n')
      .replace(/^- *\n+/gm, '- ')
      .replace(/\n{3,}/g, '\n\n')
      .replace(/^(- .*)\n\n(?=- )/gm, '$1\n')
      .trim()
  }

  /** Text of an HTML string. Parsing it this way runs no scripts and loads no images. */
  function htmlToText(html) {
    const parse = (s) => new DOMParser().parseFromString(s, 'text/html').body
    if (!html.includes('<') && html.includes('&lt;')) html = parse(html).textContent
    return html.includes('<') ? textOf(parse(html)) : html.trim()
  }

  function first(doc, selectors) {
    for (const s of selectors) {
      for (const el of doc.querySelectorAll(s)) {
        const text = textOf(el)
        if (text) return text
      }
    }
    return ''
  }
  const line = (doc, selectors) => squash(first(doc, selectors))

  // --- schema.org data ---------------------------------------------------------------------

  function postings(doc) {
    const found = []
    const walk = (node) => {
      if (Array.isArray(node)) node.forEach(walk)
      else if (node && typeof node === 'object') {
        if ([].concat(node['@type']).includes('JobPosting')) found.push(node)
        if (node['@graph']) walk(node['@graph'])
      }
    }
    for (const script of doc.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        walk(JSON.parse(script.textContent))
      } catch {
        // Broken data on the page: the other ways of reading it still apply.
      }
    }
    return found
  }

  function place(loc) {
    const names = []
    for (const item of [].concat(loc || [])) {
      const a = item?.address
      const country = a?.addressCountry?.name ?? a?.addressCountry
      const name = typeof a === 'string' ? a : [a?.addressLocality, a?.addressRegion, country].flat().filter(Boolean).join(', ')
      if (name && !names.includes(name)) names.push(name)
    }
    return names.join(' / ')
  }

  function fromData(doc, title) {
    let found = postings(doc)
    // A list page carries many. A single-page site can also leave the previous job's behind.
    const same = (p) => squash(p.title).toLowerCase() === title.toLowerCase()
    if (title && (found.length > 1 || found.some(same))) found = found.filter(same)
    else if (title && found.length === 1 && siteOf(doc)) return {}
    if (found.length !== 1) return {}
    const p = found[0]
    const org = p.hiringOrganization
    const where = place(p.jobLocation)
    const remote = String(p.jobLocationType || '').toUpperCase() === 'TELECOMMUTE'
    return {
      title: squash(htmlToText(String(p.title || ''))),
      company: squash(typeof org === 'string' ? org : org?.name),
      location: remote ? (where ? `${where} (Remote)` : 'Remote') : where,
      jd_html: String(p.description || ''),
    }
  }

  // --- the sites whose pages the app never fetches -----------------------------------------

  let pageUrl
  const siteOf = () => {
    const host = pageUrl.hostname
    return Object.keys(SITES).find((s) => new RegExp(`(^|\\.)${s}\\.`).test(host))
  }

  function linkedin(doc) {
    const main = doc.querySelector('main') || doc.body
    const id = (pageUrl.searchParams.get('currentJobId') || pageUrl.pathname.match(/(\d{6,})\/?$/)?.[1] || '').replace(/\D/g, '')
    // "Backend Engineer | Acme | LinkedIn", or "Acme hiring Backend Engineer in Pune | LinkedIn"
    const tab = squash(doc.title).replace(/^\(\d+\+?\) /, '').split(' | ')
    const hiring = tab[0].match(/^(.+?) hiring (.+?)(?: in (.+))?$/)
    const named = tab.length === 3 && tab[2] === 'LinkedIn'
    const title =
      line(doc, ['.job-details-jobs-unified-top-card__job-title', '.jobs-unified-top-card__job-title', '.top-card-layout__title']) ||
      (named ? tab[0] : hiring?.[2]) ||
      (id && line(main, [`a[href*="/jobs/view/${id}"]`]))
    const company =
      line(doc, ['.job-details-jobs-unified-top-card__company-name', '.jobs-unified-top-card__company-name', '.topcard__org-name-link', '.topcard__flavor']) ||
      (named ? tab[1] : hiring?.[1]) ||
      (pageUrl.pathname.startsWith('/jobs/view') ? line(main, ['a[href*="/company/"]']) : '')
    // "Pune, Maharashtra, India · 2 weeks ago · Over 100 applicants"
    const card = line(doc, ['.job-details-jobs-unified-top-card__primary-description-container', '.jobs-unified-top-card__primary-description'])
    const facts = card || textOf(main).split('\n').find((l) => / · .*(\bago\b|applicant|clicked apply)/.test(l)) || ''
    let where = squash(facts.split('·')[0]) || line(doc, ['.topcard__flavor--bullet']) || hiring?.[3] || ''
    const mode = [...main.querySelectorAll('button, span, li, a')].map((el) => squash(el.textContent)).find((t) => /^(On-site|Hybrid|Remote)$/.test(t))
    if (mode && where && !where.includes(mode)) where = `${where} (${mode})`
    else if (!where && mode === 'Remote') where = mode
    return {
      title,
      company,
      location: where,
      jd_text: first(doc, ['#job-details', '.jobs-description__content', '.show-more-less-html__markup']) || under(main, /^about the job$/i),
    }
  }

  /** The section that starts with a heading, for pages whose class names mean nothing. */
  function under(root, heading) {
    const el = [...root.querySelectorAll('h1,h2,h3,h4,p,span,div')].find((e) => heading.test(squash(e.textContent)))
    for (let node = el?.parentElement; node && node !== root.parentElement; node = node.parentElement) {
      const text = textOf(node)
      if (text.length >= MIN_DESCRIPTION) return text.replace(/^about the job\s*/i, '')
    }
    return ''
  }

  function naukri(doc) {
    const jd = first(doc, ['[class*="JDC__dang-inner-html"]', '[class*="job-desc-container"]', '.job-desc'])
    const skills = [...doc.querySelectorAll('[class*="key-skill"] a')].map((a) => squash(a.textContent)).filter(Boolean)
    const years = line(doc, ['[class*="jhc__exp"]'])
    // Both sit outside the description on Naukri, and the fit score needs them.
    const extra = [years && `Experience: ${years}`, skills.length && `Key skills: ${[...new Set(skills)].join(', ')}`]
    return {
      title: line(doc, ['[class*="jd-header-title"]']),
      company: line(doc, ['[class*="jd-header-comp-name"] > a', '[class*="jd-header-comp-name"]']),
      location: line(doc, ['[class*="jhc__location"]', '[class*="jhc__loc"]']),
      jd_text: jd,
      extra: extra.filter(Boolean).join('\n'),
    }
  }

  function indeed(doc) {
    return {
      title: line(doc, ['[data-testid="jobsearch-JobInfoHeader-title"]', '.jobsearch-JobInfoHeader-title']).replace(/ - job post$/i, ''),
      company: line(doc, ['[data-testid="inlineHeader-companyName"]', '[data-company-name="true"]']),
      location: line(doc, ['[data-testid="inlineHeader-companyLocation"]', '[data-testid="job-location"]', '#jobLocationText']),
      jd_text: first(doc, ['#jobDescriptionText']),
    }
  }

  const SITES = { linkedin, naukri, indeed }

  // --- any other page ----------------------------------------------------------------------

  const HIRING_HOSTS = /(greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|smartrecruiters\.com|myworkdayjobs\.com|zohorecruit\.\w+|keka\.com|darwinbox\.\w+)$/

  function fromPage(doc) {
    const meta = (name) => squash(doc.querySelector(`meta[property="${name}"],meta[name="${name}"]`)?.content)
    const heads = [...doc.querySelectorAll('h1')].map((h) => squash(textOf(h))).filter(Boolean)
    const tab = squash(doc.title)
    const title = (heads.length === 1 && heads[0]) || (meta('og:title') || tab).split(/ [|–—-] /)[0] || heads[0] || ''
    const at = tab.match(/ at ([^|–—]+?)(?: [|–—-] .*)?$/)?.[1]
    const host = pageUrl.hostname.replace(/^(www|careers?|jobs?|apply)\./, '')
    const label = HIRING_HOSTS.test(host) ? '' : host.split('.')[0]
    const company = at || meta('og:site_name').replace(/\s*\b(careers?|jobs?)\b.*$/i, '') || label.charAt(0).toUpperCase() + label.slice(1)
    let jd = ''
    for (const s of ['[itemprop="description"]', '[class*="job-description" i]', '[id*="job-description" i]', '[class*="jobdescription" i]', '[id*="jobdescription" i]', '[data-automation-id="jobPostingDescription"]', '[class*="job_description" i]']) {
      jd = [...doc.querySelectorAll(s)].map(textOf).find((t) => t.length >= MIN_DESCRIPTION) || ''
      if (jd) return { title, company, jd_text: jd }
    }
    for (const s of ['article', 'main', '[role="main"]', 'body']) {
      jd = [...doc.querySelectorAll(s)].map(textOf).find((t) => t.length >= MIN_DESCRIPTION) || ''
      if (jd) break
    }
    return { title, company, jd_text: jd, rough: true }
  }

  function readPage(doc = document, url = location.href, selected = String(getSelection?.() ?? '')) {
    pageUrl = new URL(url)
    const site = siteOf()
    const own = site ? SITES[site](doc) : {}
    const data = fromData(doc, own.title || '')
    const page = fromPage(doc)
    const long = (s) => (s && s.length >= MIN_DESCRIPTION ? s : '')
    const selection = long(selected.trim())
    const specific = long(own.jd_text) || long(htmlToText(data.jd_html || ''))
    let jd = selection || specific || page.jd_text
    if (own.extra && jd) jd = `${own.extra}\n\n${jd}`
    // On LinkedIn, Naukri and Indeed the page's heading or tab name is often a search, not a job.
    return {
      url,
      title: own.title || data.title || (site ? '' : page.title),
      company: own.company || data.company || (site ? '' : page.company),
      location: own.location || data.location || '',
      jd_text: jd.slice(0, MAX_DESCRIPTION),
      from: selection ? 'selection' : specific ? 'job' : page.rough ? 'page' : 'job',
      isApp: doc.querySelector('meta[name="application-name"]')?.content === 'EmployExpress',
    }
  }

  globalThis.eeReadPage = readPage
})()
