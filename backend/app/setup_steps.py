"""The week-one setup checklist (SET-2).

These are instructions, not user settings: which roles, stacks and locations to
search for always come from the user's Preferences.
Steps with `auto` set are ticked automatically when that connection test passes.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Step:
    key: str
    group: str
    title: str
    why: str
    how_to: list[str]
    links: list[dict[str, str]] = field(default_factory=list)
    optional: bool = False
    auto: str | None = None


STEPS: list[Step] = [
    # --- Job inbox -----------------------------------------------------------
    Step(
        key="job_gmail",
        group="Job inbox",
        title="Create a dedicated job-search Gmail",
        why="All job alerts and recruiter replies land in one inbox that EmployExpress can "
        "read, without touching your personal mail.",
        how_to=[
            "Create a new Gmail account just for your job search.",
            "Use it as the contact email on job sites from the steps below.",
        ],
        links=[{"label": "Create a Google account", "url": "https://accounts.google.com/signup"}],
    ),
    Step(
        key="gmail_2sv",
        group="Job inbox",
        title="Turn on 2-Step Verification",
        why="Google only offers app passwords on accounts with 2-Step Verification.",
        how_to=[
            "Sign in to the job Gmail and open Google Account > Security.",
            "Turn on 2-Step Verification and add your phone.",
        ],
        links=[
            {"label": "Google Account security", "url": "https://myaccount.google.com/security"}
        ],
    ),
    Step(
        key="gmail_app_password",
        group="Job inbox",
        title="Create an app password",
        why="EmployExpress signs in to IMAP and SMTP with an app password, never your real one. "
        "You can revoke it at any time.",
        how_to=[
            "Open the App passwords page while signed in to the job Gmail.",
            "Name it EmployExpress and create it.",
            "Copy the 16-character code into the IMAP and SMTP sections below. "
            "Google shows it only once.",
        ],
        links=[{"label": "App passwords", "url": "https://myaccount.google.com/apppasswords"}],
    ),
    Step(
        key="forward_alerts",
        group="Job inbox",
        title="Forward existing alerts from your main email",
        why="If a site already sends alerts to your personal email, a filter can forward them "
        "instead of changing the account email.",
        how_to=[
            "In your personal Gmail, go to Settings > Forwarding and POP/IMAP and add the job "
            "Gmail as a forwarding address, then confirm it from the job Gmail.",
            "Create a filter (for example From: jobalerts-noreply@linkedin.com) with the action "
            "Forward to the job Gmail.",
        ],
        links=[
            {
                "label": "Gmail: forward specific messages",
                "url": "https://support.google.com/mail/answer/10957",
            }
        ],
        optional=True,
    ),
    # --- Connections -----------------------------------------------------------
    Step(
        key="imap_test",
        group="Connections",
        title="Connect the job inbox (IMAP)",
        why="Reads job alert emails and recruiter replies. Access is read-only.",
        how_to=["Fill in the IMAP section below with the job Gmail and app password, then Test."],
        auto="imap",
    ),
    Step(
        key="smtp_test",
        group="Connections",
        title="Connect outgoing email (SMTP)",
        why="Sends your daily digest from the job Gmail.",
        how_to=["Fill in the SMTP section below, then Test. Gmail uses smtp.gmail.com port 465."],
        auto="smtp",
    ),
    Step(
        key="telegram_bot",
        group="Connections",
        title="Create a Telegram bot",
        why="The Telegram app gives you free phone push for digests and interview alerts.",
        how_to=[
            "In Telegram, open @BotFather, send /newbot and follow the prompts.",
            "Copy the bot token BotFather gives you into the Telegram section below.",
            "Open your new bot and send it /start, then use Find my chat ID below.",
        ],
        links=[{"label": "Open BotFather", "url": "https://t.me/BotFather"}],
    ),
    Step(
        key="telegram_test",
        group="Connections",
        title="Test Telegram",
        why="Confirms the bot can reach you.",
        how_to=["Press Test in the Telegram section. You should get a message from your bot."],
        auto="telegram",
    ),
    Step(
        key="llm_key",
        group="Connections",
        title="Get a free Groq API key",
        why="A hosted model does the parsing, scoring and tailoring. Groq's free plan covers a "
        "few users and doesn't need a card.",
        how_to=[
            "Sign in to the Groq console and open API Keys.",
            "Create a key named EmployExpress and paste it into the AI model section below.",
            "Any OpenAI-compatible provider works too: change the API URL and model to match.",
        ],
        links=[{"label": "Groq API keys", "url": "https://console.groq.com/keys"}],
    ),
    Step(
        key="llm_test",
        group="Connections",
        title="Test the AI model",
        why="Checks the key works and your chosen model is available.",
        how_to=["Press Test in the AI model section below."],
        auto="llm",
    ),
    # --- Job sources -------------------------------------------------------------
    Step(
        key="naukri_profile",
        group="Job alerts",
        title="Set up Naukri profile and alerts",
        why="Naukri's alert and recommendation emails are a main source of Indian listings.",
        how_to=[
            "Create or update your Naukri profile using the job Gmail (or forward its alerts).",
            "Fill in key skills, current role, notice period and preferred locations.",
            "Search for each target role from your Preferences and save it as a job alert.",
            "EmployExpress never logs in to Naukri. It only reads the emails.",
        ],
        links=[{"label": "Naukri", "url": "https://www.naukri.com/"}],
    ),
    Step(
        key="linkedin_alerts",
        group="Job alerts",
        title="Turn on LinkedIn job alerts",
        why="LinkedIn alert emails cover many listings that never reach company boards.",
        how_to=[
            "On LinkedIn Jobs, search each target role and location, then switch on Set alert.",
            "Under Settings > Communications, make sure job alert emails are on.",
            "If LinkedIn uses your personal email, forward the alerts with a Gmail filter.",
            "EmployExpress never logs in to LinkedIn. It only reads the emails.",
        ],
        links=[{"label": "LinkedIn Jobs", "url": "https://www.linkedin.com/jobs/"}],
    ),
    Step(
        key="wellfound_alerts",
        group="Job alerts",
        title="Wellfound (startups)",
        why="Startup roles, often with salary ranges shown.",
        how_to=[
            "Create a candidate profile with the job Gmail.",
            "Set your roles, locations and remote preference, and keep job emails on.",
        ],
        links=[{"label": "Wellfound", "url": "https://wellfound.com/"}],
        optional=True,
    ),
    Step(
        key="instahyre_alerts",
        group="Job alerts",
        title="Instahyre",
        why="Curated Indian tech roles; recruiters reach out by email.",
        how_to=["Create a profile with the job Gmail and keep email notifications on."],
        links=[{"label": "Instahyre", "url": "https://www.instahyre.com/"}],
        optional=True,
    ),
    Step(
        key="cutshort_alerts",
        group="Job alerts",
        title="Cutshort",
        why="Tech roles at Indian startups with skill-based matching.",
        how_to=["Create a profile with the job Gmail and keep job match emails on."],
        links=[{"label": "Cutshort", "url": "https://cutshort.io/"}],
        optional=True,
    ),
    Step(
        key="waas_alerts",
        group="Job alerts",
        title="Work at a Startup (YC)",
        why="Roles at Y Combinator companies, many open to remote or India-based hires.",
        how_to=["Create a profile with the job Gmail and turn on job match emails."],
        links=[{"label": "Work at a Startup", "url": "https://www.workatastartup.com/"}],
        optional=True,
    ),
]

STEPS += [
    # --- Job sites the app searches (DISC-8) ------------------------------------------------
    Step(
        key="adzuna_key",
        group="Job sites the app searches",
        title="Get a free Adzuna API key",
        why="Adzuna gathers jobs from thousands of Indian career sites and job boards. With a "
        "key, the app searches it once a day for your target roles in your locations, with no "
        "alert emails needed.",
        how_to=[
            "Register on the Adzuna developer site with the job Gmail. It's free and needs no "
            "card.",
            "Open your dashboard's API access details and copy the app ID and the app key.",
            "Paste both in the Adzuna section on this page and press Save and test.",
        ],
        links=[{"label": "Adzuna developer sign-up", "url": "https://developer.adzuna.com/signup"}],
        optional=True,
        auto="adzuna",
    ),
    Step(
        key="jooble_key",
        group="Job sites the app searches",
        title="Get a free Jooble API key",
        why="Jooble is another large job aggregator. Its free key allows 100 searches a day; "
        "the app uses a few.",
        how_to=[
            "Open Jooble's API page for your country (in.jooble.org for India) and send the "
            "short form with the job Gmail. The key arrives by email.",
            "Paste it in the Jooble section on this page. Keep the site as jooble.org unless "
            "the email says to use your country's site.",
        ],
        links=[{"label": "Jooble API (India)", "url": "https://in.jooble.org/api/about"}],
        optional=True,
        auto="jooble",
    ),
]

STEPS += [
    # --- Browser extension (DISC-11) ---------------------------------------------------------
    Step(
        key="browser_extension",
        group="Browser extension",
        title="Save job pages from your browser",
        why="LinkedIn, Naukri and Indeed alerts leave the description out, so those jobs stay "
        '"Not checked" and score 50 at most. '
        "Open the job, click the extension, and it's saved with its full "
        "description. Works in Chrome, Edge and Brave on a computer.",
        how_to=[
            "Download the extension below and unzip it into a folder you'll keep.",
            "Open chrome://extensions (edge://extensions in Edge) and turn on Developer mode.",
            "Press Load unpacked and pick the unzipped folder. Pin EmployExpress from the "
            "puzzle-piece menu.",
            "Come back to this page, click the extension and press Connect. It uses your "
            "sign-in here, so there's no key to copy.",
            "On any job page, click it (or press Alt+Shift+S), check what it read, and press Save.",
        ],
        links=[{"label": "Download the extension", "url": "/employexpress-extension.zip"}],
        optional=True,
    ),
]

STEPS_BY_KEY = {s.key: s for s in STEPS}
AUTO_STEP_FOR_KIND = {s.auto: s.key for s in STEPS if s.auto}
