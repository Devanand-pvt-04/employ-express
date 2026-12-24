# Proactive discovery: how the app finds jobs on its own

Before this change, every job came from something you pointed the app at: a watched
company's board, an alert email in your job inbox, or a job you added. This change adds
discovery that needs no input beyond your target roles and locations in Preferences.

## How existing systems find jobs

| Approach | Who does it | How it works | Fit for EmployExpress |
| --- | --- | --- | --- |
| Employer feeds and structured data | Indeed, Google for Jobs, Adzuna, Jooble | Employers and boards push XML feeds; crawlers read schema.org `JobPosting` markup on career pages | Can't run a crawler like that for free, but Adzuna and Jooble resell the result through free search APIs |
| ATS crawling | hiring.cafe, Otta, Simplify, and most of the ATS job scrapers on Apify | Keep a large list of companies and their ATS board tokens (Greenhouse, Lever, Ashby, ...) and read every public board daily. There is no directory of tokens, so the list grows from careers-page links, sitemaps, and links seen elsewhere | Yes: the app already reads five ATS APIs. It only needed a way to grow the company list |
| Seed lists | Startup job boards, VC portfolio job boards | Start from a curated list of companies (YC, a VC's portfolio) and find each one's board | Yes: Y Combinator's directory is published daily as free JSON (yc-oss) |
| Search-engine queries | DIY tools, `site:jobs.lever.co "Bengaluru"` | Use a search API to find ATS postings by keyword | No: Google's Custom Search JSON API is closed to new customers and ends on 1 January 2027; Brave's is pay-as-you-go after $5 of monthly credit |
| Scraping job boards | JobSpy and similar | Scrape LinkedIn, Indeed, Naukri, Glassdoor | No: those sites police bots, and the project's ground rules rule it out |
| Saved searches | Every job board's alerts | Run the user's query daily and send what's new | Yes: the same thing, run by the app instead of by email |

## What the app does now

Three proactive sources, each switchable under **Preferences > Finding jobs on its own**.
All of them need at least one target role.

### 1. Search job sites (DISC-8)

Once a day per person, the hourly `tick` runs each target role (the first 3) in each location
(the first 3, or the whole country) against:

| Source | Key | Free limit | Notes |
| --- | --- | --- | --- |
| Adzuna | Free app ID and key from developer.adzuna.com | Per account | India supported (`/jobs/in/search`); results from the last 7 days, newest first |
| Jooble | Free key from Jooble's API page | 100 requests a day | Uses about 6 a day |
| Himalayas | None | Shared public allowance | Remote jobs open to people in your country. Only when remote work is one of your work modes. Sends the full description, and the apply link is often the company's own ATS |

Keys are entered under **Settings › Connections**, stored encrypted like the other secrets, and tested
with one small search.

### 2. Explore boards (DISC-9)

Every company with a readable ATS board that nobody watches is in the explore pool. It
grows from:

- companies in your alert emails and search results whose board was found (from an apply
  link that is an ATS link, the company's website, or likely board names),
- companies other people on the instance watch,
- startups from the startup list.

- tech companies with open postings in your country, from
  [open-jobs-data](https://github.com/ConorsCode/open-jobs-data) (MIT, updated daily, read
  weekly), which also names each company's board.

On a board nobody watches, only postings that fit someone are stored. Workday sites, which can
list thousands of jobs, are read only for the users' countries, up to 500 postings. Workday
doesn't document the JSON its careers sites use, so that adapter may need fixing if it changes.

These boards are read once a day, like watched ones, up to 30 an hour. A posting joins your
inbox only if its title fits one of your target roles and no hard filter rules it out
(excluded company or keyword, location, work mode, experience). At most 25 jobs from one
board are added per read. Companies where the app found jobs for you are suggested for the
watch list on the Companies tab.

### 3. Startup list (DISC-10)

Weekly, Y Combinator's list of hiring companies (yc-oss, about 1,500 companies) is filtered to
your country, plus fully remote ones when you want remote work. That's about 50 companies for
India. Each one's board is looked for on its website first, then by name, 12 companies an hour.

## Everything goes through the same pipeline

Proactive jobs are deduped against watched boards and alerts, scored, read by the AI within the
same daily limit, and sent in the same digest. They're marked in the inbox: search jobs show
"Adzuna search" (and so on) as their source, and explored ones show "Found by exploring". The
Jobs page shows each source's last run and how many jobs it has added.

## What stays the same

- No requests to LinkedIn, Naukri or Indeed. That's now enforced in the HTTP client itself, so
  a redirect from an aggregator's link to one of those sites is refused too.
- No new scheduled jobs: everything runs inside the hourly `tick`, within its time budget.
- No cost: all sources are free plans.

## Limits and next steps

- The APIs weren't reachable from the development sandbox, so the adapters are tested against
  fixtures built from their documentation. The first live run should be checked on the Jobs
  page (each source shows its last message).
- Adzuna and Jooble return snippets. The app tries the full description from the link
  (robots.txt allowing); otherwise the job is scored on the snippet.
- Possible additions: Hacker News "Who is hiring" threads (free API, needs the AI to read
  free-text posts), more seed lists (VC portfolio boards), and learning from which jobs you
  save or dismiss.
