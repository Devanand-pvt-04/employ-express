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


def covers(job_skill: str, have: dict[str, str]) -> bool:
    """Whether the user's skills (canonical name -> display name) cover a skill a job asks
    for: the same skill, or a broader one ("AWS" covers "AWS Lambda")."""
    c = canon(job_skill)
    if not c:
        return False
    if c in have:
        return True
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
