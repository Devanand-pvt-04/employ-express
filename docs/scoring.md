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

## 2. What earns points

| Criterion | Weight | Full marks | Partial marks |
| --- | --- | --- | --- |
| Title | 25 | Has every word of a target role. Engineer and developer, SDE and software engineer, full stack and fullstack count as the same | 70% if it names one of your skills ("Python Developer"), 40% if it's close to a role |
| Skills | 40 | You know 80% of the required skills (nice-to-haves are 15% of this) | In proportion |
| Experience | 15 | Within your band | A third if just outside |
| Place | 10 | One of your cities, or remote and open to your country | |
| Include keywords | 10 | Mentions one. Counted only if you set some | |
| Pay | 10 | Reaches your expected pay. Counted only if both are known | Falls quickly below it |

- **Unknown is neutral.** What a posting doesn't say earns 60% of its weight.
- **What can't apply is left out**, and the rest is scaled to 100.
- **Implied skills count:** PostgreSQL means you know SQL. One of several alternatives is enough.
  This is for matching only; resumes never claim an implied skill.

## 3. What limits the score

| Limit | When |
| --- | --- |
| 30 | The title isn't one of your target roles, or is another kind of job (sales, support, testing) |
| 55 | The title reads senior, your band ends below 4 years, and no years are stated |
| 55 | You have fewer than a third of the required skills (when three or more are listed) |
| 55 | It's an internship and your band starts at 1 year or more |
| 75 | Only a snippet is known, as with most LinkedIn, Naukri and Indeed alerts (saving the page with the browser extension lifts it) |

The default digest cutoff is 60, so the first four never reach it.
