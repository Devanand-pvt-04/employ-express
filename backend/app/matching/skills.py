"""Skill names: one canonical spelling per skill, and finding skills in free text."""

import re
from functools import lru_cache

# Spellings of the same skill, mapped to one canonical name (lowercase). Generic knowledge about
# technology names, not anything about a user.
ALIASES = {
    "js": "javascript", "ecmascript": "javascript", "es6": "javascript",
    "ts": "typescript",
    "node": "node.js", "nodejs": "node.js", "node js": "node.js",
    "reactjs": "react", "react.js": "react", "react js": "react",
    "vuejs": "vue", "vue.js": "vue", "vue js": "vue",
    "nextjs": "next.js", "next js": "next.js",
    "angularjs": "angular", "angular.js": "angular",
    "expressjs": "express", "express.js": "express",
    "nestjs": "nest.js",
    "golang": "go",
    "postgres": "postgresql", "psql": "postgresql",
    "mongo": "mongodb",
    "k8s": "kubernetes",
    "amazon web services": "aws",
    "gcp": "google cloud", "google cloud platform": "google cloud",
    "ms azure": "azure", "microsoft azure": "azure",
    "mssql": "sql server", "ms sql": "sql server", "microsoft sql server": "sql server",
    "c sharp": "c#", "csharp": "c#",
    "dotnet": ".net", "dot net": ".net", ".net core": ".net",
    "cpp": "c++",
    "springboot": "spring boot",
    "rest": "rest api", "rest apis": "rest api", "restful": "rest api",
    "restful api": "rest api", "restful apis": "rest api", "restful services": "rest api",
    "graph ql": "graphql",
    "ci cd": "ci/cd", "cicd": "ci/cd", "ci/cd pipelines": "ci/cd",
    "ml": "machine learning",
    "dsa": "data structures and algorithms",
    "data structures": "data structures and algorithms",
    "algorithms": "data structures and algorithms",
    "tailwindcss": "tailwind", "tailwind css": "tailwind",
    "html5": "html", "css3": "css",
    "elastic search": "elasticsearch",
    "rabbit mq": "rabbitmq",
    "apache kafka": "kafka",
    "apache spark": "spark", "pyspark": "spark",
    "sklearn": "scikit-learn",
    "llms": "llm", "large language models": "llm",
    "micro services": "microservices", "microservice": "microservices",
    "unit tests": "unit testing",
}  # fmt: skip

# Short names that are also everyday words or letters: matched only when written Capitalized or
# in CAPITALS, so "go to market" isn't the Go language and "the rest" isn't REST.
_CASE_SENSITIVE = {"go", "c", "r", "d", "rest", "rust", "swift", "dart", "spring", "express"}
_EDGE = r"a-z0-9+#"


def canon(name: str) -> str:
    """The canonical lowercase name of a skill."""
    key = re.sub(r"\s*\(.*?\)\s*", " ", (name or "").lower())  # "Amazon Web Services (AWS)"
    key = re.sub(r"\s+", " ", key).strip(" ,;:").rstrip(".")
    return ALIASES.get(key, key)


@lru_cache(maxsize=4096)
def _pattern(name: str) -> re.Pattern | None:
    c = canon(name)
    if not c:
        return None
    variants = {c} | {k for k, v in ALIASES.items() if v == c}
    parts = []
    for v in sorted(variants, key=len, reverse=True):
        if v in _CASE_SENSITIVE:
            parts.append(f"(?-i:{re.escape(v.capitalize())}|{re.escape(v.upper())})")
        else:
            parts.append(r"[\s\-]+".join(re.escape(w) for w in v.split()))
    return re.compile(rf"(?<![{_EDGE}.])(?:{'|'.join(parts)})(?![{_EDGE}])", re.I)


def in_text(name: str, text: str) -> bool:
    pat = _pattern(name)
    return bool(pat and text and pat.search(text))


def find_in_text(names: dict[str, str], text: str) -> list[str]:
    """Which of the skills (canonical name -> display name) the text mentions, as displayed."""
    return [shown for c, shown in names.items() if in_text(c, text)]


# Named after another skill, but not a part of it.
_OWN_THING = {"react native", "sql server"}
# Knowing the first means knowing the second.
_IMPLIES = {
    "typescript": ("javascript",), "react": ("javascript",), "angular": ("javascript",),
    "vue": ("javascript",), "next.js": ("react", "javascript"), "react native": ("react",),
    "node.js": ("javascript",), "express": ("node.js", "javascript"),
    "nest.js": ("node.js", "javascript"), "django": ("python",), "flask": ("python",),
    "fastapi": ("python", "rest api"), "pandas": ("python",), "pytorch": ("python",),
    "spring boot": ("spring", "java"), "spring": ("java",), "hibernate": ("java",),
    "rails": ("ruby",), "laravel": ("php",), "postgresql": ("sql",), "mysql": ("sql",),
    "sqlite": ("sql",), "sql server": ("sql",), "github actions": ("ci/cd",),
    "jenkins": ("ci/cd",), "tailwind": ("css",), "flutter": ("dart",),
}  # fmt: skip


def knows(job_skill: str, have: dict[str, str]) -> bool:
    """Like covers, for matching: also counts what a skill implies (PostgreSQL means SQL), and
    any one of several alternatives ("Java / Python / Go"). Resumes use covers, which is
    stricter, so nothing implied is ever claimed."""
    implied = {i: i for h in have for i in _IMPLIES.get(h, ())}
    everything = {**implied, **have}
    if covers(job_skill, everything):
        return True
    parts = re.split(r"\s*/\s*|\s+or\s+|\s*\|\s*", job_skill or "")
    return len(parts) > 1 and any(covers(x, everything) for x in parts)


# Close enough that knowing one is a real start on another: worth half.
_RELATED = [
    {"javascript", "typescript"}, {"react", "vue", "angular"}, {"django", "flask", "fastapi"},
    {"mysql", "postgresql", "sql server"}, {"aws", "azure", "google cloud"},
    {"express", "nest.js"},
]  # fmt: skip


def credit(job_skill: str, have: dict[str, str]) -> float:
    """How much of a skill a job asks for the user has: all, half for a close relative, none."""
    if knows(job_skill, have):
        return 1.0
    parts = {canon(x) for x in re.split(r"\s*/\s*|\s+or\s+|\s*\|\s*", job_skill or "")}
    parts.add(canon(job_skill))
    return 0.5 if any(parts & group and group & have.keys() for group in _RELATED) else 0.0


def covers(job_skill: str, have: dict[str, str]) -> bool:
    """Whether the user's skills (canonical name -> display name) cover a skill a job asks
    for: the same skill, or a broader one ("AWS" covers "AWS Lambda")."""
    c = canon(job_skill)
    if not c:
        return False
    if c in have:
        return True
    if c in _OWN_THING:
        return False
    words = set(c.split())
    return any(" " not in h and h in words for h in have) or any(
        " " in h and set(h.split()) <= words for h in have
    )


# Common technology names, so skills can be found in a description the AI hasn't read and in
# rewritten text. Generic knowledge, nothing about a user.
VOCABULARY = sorted(
    set(ALIASES.values())
    | {
        "python", "java", "javascript", "typescript", "go", "rust", "c++", "c#", "kotlin",
        "swift", "scala", "ruby", "php", "sql", "bash", "html", "css",
        "react", "angular", "vue", "next.js", "node.js", "express", "django", "flask",
        "fastapi", "spring", "spring boot", "hibernate", ".net", "rails", "laravel",
        "postgresql", "mysql", "sqlite", "mongodb", "redis", "cassandra", "dynamodb",
        "elasticsearch", "kafka", "rabbitmq", "celery", "graphql", "grpc", "rest api",
        "aws", "azure", "google cloud", "docker", "kubernetes", "terraform", "ansible",
        "jenkins", "github actions", "ci/cd", "linux", "git", "nginx",
        "microservices", "system design", "unit testing", "pytest", "junit", "selenium",
        "machine learning", "deep learning", "pytorch", "tensorflow", "pandas", "numpy",
        "spark", "airflow", "snowflake", "llm", "data structures and algorithms",
        "android", "ios", "flutter", "react native", "tailwind", "redux", "webpack",
        "oauth", "websockets", "agile", "jira", "figma",
    }
)  # fmt: skip
