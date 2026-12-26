# How the match score works

Every job gets a score from 0 to 100, worked out by plain code from your search settings and fact
bank. The AI only reads the description; it never picks the score. The same rules apply to every
source. The reasons under each job show what counted.

## 1. What rules a job out

These jobs are hidden, whatever they score:

- the company or a word in the posting is on one of your exclude lists
- its city isn't one of yours, or its work mode isn't
- it's remote but tied to another country ("Remote - US")
- it asks for more than a year above your experience band, or tops out more than a year below it

A location that names no city ("India", "Multiple locations") is unknown, not wrong.

## 2. What makes the score

Three essentials are multiplied, so a weak one pulls the whole score down and a strong title can't
make up for a missing skill:

**Score = 100 × role × experience × skills^0.75**, where **skills = 0.7 × core + 0.3 × other**

| Part | Value |
| --- | --- |
| Role | 1 if the title has every word of a target role (engineer and developer, SDE and software engineer, full stack and fullstack count as the same). 0.9 if it names one of your skills ("Python Developer"), 0.7 if it's close to a role. 0 if it isn't one of your roles, or is another kind of job (sales, support, testing) |
| Experience | 1 within your band, or entry level with no years stated. 0.8 if nothing is stated. 0.6 if up to a year outside your band |
| Core | The share you know of the 1 to 4 skills the job is really about, such as Java and Spring Boot. The AI picks them out of the description |
| Other | The share you know of the other required skills, such as Git or SQL beside a main language |

- **A close relative counts half:** JavaScript for TypeScript, FastAPI for Django, AWS for Azure.
- **Implied skills count:** PostgreSQL means you know SQL. One of several alternatives is enough.
  This is for matching only; resumes never claim an implied skill.
- **City and work mode earn nothing.** They only rule jobs out.
- **Nice-to-have skills, include keywords and pay** only order jobs with the same score.

## 3. What limits the score

| Limit | When |
| --- | --- |
| 20 | Only current students can apply (unless a target role is an internship) |
| 35 | You know fewer than half of the core skills |
| 45 | The title or description reads senior and your band ends below 4 years, even if the years asked for look close |
| 45 | It's an internship, no years are stated and your band starts at 1 year or more |
| 50 | It's **Not checked** (below) |

The default digest cutoff is 60, so none of these reach the matches.

## 4. Not checked

What a job requires isn't always known. Until it is, the job scores 50 at most and is marked
**Not checked**:

- only a snippet is known, as with most LinkedIn, Naukri and Indeed alerts. Saving the page with the
  browser extension fixes that
- the AI hasn't read the description yet. It reads a few an hour, the best-looking ones first
- the description names no required skills

Up to 5 of them whose title is an exact match are listed in their own group in the digest, once
each. A full description waits two days for the AI before it's listed there. If a listed job is
checked later and scores well, it's still sent as a match. Not checked jobs are never sent as
instant alerts and aren't among the top matches on Today.

## 5. Comparing with the old score

Jobs scored before these rules (December 2026) show their old score as "Was 75" on the Jobs page.
