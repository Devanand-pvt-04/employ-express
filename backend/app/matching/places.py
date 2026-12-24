"""Reading a posting's location: is it in a place the user wants, and is a remote job open to
people in their country? Generic geography, nothing about a user."""

import re
from collections.abc import Callable
from functools import lru_cache

from app.discovery.text import fold

REMOTE_WORDS = {"remote", "anywhere", "work from home", "wfh"}
_CITY_ALIASES = {
    "bangalore": "bengaluru", "gurgaon": "gurugram", "bombay": "mumbai", "madras": "chennai",
    "calcutta": "kolkata", "new delhi": "delhi", "trivandrum": "thiruvananthapuram",
    "cochin": "kochi", "ncr": "delhi ncr", "pune city": "pune",
}  # fmt: skip
# So that a location preference of a country matches postings that name only a city.
COUNTRY_CITIES = {
    "india": {
        "bengaluru", "mumbai", "delhi", "gurugram", "noida", "hyderabad", "chennai", "pune",
        "kolkata", "ahmedabad", "kochi", "thiruvananthapuram", "jaipur", "chandigarh",
        "coimbatore", "indore", "mysuru", "mysore", "nagpur", "bhubaneswar", "vadodara",
        "visakhapatnam", "lucknow", "goa", "navi mumbai", "thane", "mohali", "surat",
    },
}  # fmt: skip
# Country codes to names, spelled as the startup list spells its regions.
COUNTRY_NAMES = {
    "in": "India", "us": "United States of America", "gb": "United Kingdom", "ca": "Canada",
    "de": "Germany", "fr": "France", "sg": "Singapore", "au": "Australia", "nl": "Netherlands",
    "es": "Spain", "br": "Brazil", "mx": "Mexico", "ae": "United Arab Emirates", "se": "Sweden",
    "ch": "Switzerland", "ie": "Ireland", "id": "Indonesia", "pk": "Pakistan", "ng": "Nigeria",
}  # fmt: skip
# Other ways postings write a country.
_COUNTRY_ALIASES = {
    "us": ("united states", "usa", "us", "u s"),
    "gb": ("uk", "england", "scotland"),
    "ae": ("uae",),
}
# Regions a remote job may be open to, by the countries they take in.
_REGIONS = {
    "apac": {"in", "sg", "au", "id", "pk"},
    "asia": {"in", "sg", "id", "pk", "ae"},
    "emea": {"gb", "de", "fr", "nl", "es", "se", "ch", "ie", "ae", "ng"},
    "europe": {"gb", "de", "fr", "nl", "es", "se", "ch", "ie"},
    "eu": {"de", "fr", "nl", "es", "se", "ie"},
    "north america": {"us", "ca", "mx"},
    "americas": {"us", "ca", "mx", "br"},
    "latam": {"br", "mx"},
    "latin america": {"br", "mx"},
}
_WORLDWIDE = re.compile(
    r"\b(?:worldwide|global|globally|anywhere(?! (?:in|within)\b)|international)\b"
)
# More places that show a remote job is tied to somewhere.
_ELSEWHERE = {
    "poland", "portugal", "italy", "romania", "israel", "japan", "south korea", "china",
    "philippines", "vietnam", "argentina", "colombia", "chile", "new zealand", "austria",
    "belgium", "denmark", "norway", "finland", "czech republic", "czechia", "hungary", "greece",
    "ukraine", "turkey", "south africa", "kenya", "egypt", "malaysia", "thailand", "taiwan",
    "costa rica", "cyprus", "turkiye", "ksa",
    "saudi arabia", "luxembourg", "bermuda", "croatia", "hong kong", "houston", "dallas", "anz",
    "serbia", "bulgaria", "estonia", "lithuania", "san francisco", "new york",
    "california", "texas", "seattle", "boston", "chicago", "austin", "denver", "atlanta",
    "washington", "london", "berlin", "munich", "paris", "amsterdam", "dublin", "toronto",
    "vancouver", "ontario", "sydney", "melbourne", "tokyo", "seoul", "tel aviv", "sao paulo",
}  # fmt: skip
_US_STATES = {
    "alabama", "alaska", "arizona", "arkansas", "colorado", "connecticut", "delaware", "florida",
    "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky",
    "louisiana", "maine", "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
    "missouri", "montana", "nebraska", "nevada", "new hampshire", "new jersey", "new mexico",
    "north carolina", "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania",
    "rhode island", "south carolina", "south dakota", "tennessee", "utah", "vermont", "virginia",
    "west virginia", "wisconsin", "wyoming", "sf", "nyc", "bay area", "west coast", "east coast",
}  # fmt: skip
# State codes, as written in capitals. Without IN (India too) and OR (the word).
_US_CODES = re.compile(
    r"\b(?:AL|AK|AZ|AR|CA|CO|CT|DC|DE|FL|GA|HI|IA|ID|IL|KS|KY|LA|MA|MD|ME|MI|MN|MO|MS|MT|NC|ND|"
    r"NE|NH|NJ|NM|NV|NY|OH|OK|PA|RI|SC|SD|TN|TX|UT|VA|VT|WA|WI|WV|WY)\b"
)
_VAGUE = {
    "hybrid", "onsite", "on", "site", "in", "office", "multiple", "various", "locations",
    "location", "flexible", "and", "or", "pan", "across", "the",
}  # fmt: skip


def place(text: str) -> str:
    """Lowercase words, with cities under one name."""
    t = fold(text)
    for alias, city in _CITY_ALIASES.items():
        t = re.sub(rf"\b{alias}\b", city, t)
    return t


def _any(names) -> re.Pattern:
    return re.compile(rf"\b(?:{'|'.join(map(re.escape, sorted(names, key=len, reverse=True)))})\b")


def _names(code: str) -> set[str]:
    return ({fold(COUNTRY_NAMES.get(code, ""))} | set(_COUNTRY_ALIASES.get(code, ()))) - {""}


@lru_cache(maxsize=64)
def _country_pattern(code: str) -> re.Pattern | None:
    names = _names(code) | COUNTRY_CITIES.get(fold(COUNTRY_NAMES.get(code, "")), set())
    return _any(names) if names else None


def in_country(code: str) -> Callable[[str], bool]:
    """A test of whether a location names the country, or a city known to be in it."""
    pattern = _country_pattern(code)
    return lambda text: bool(pattern and pattern.search(place(text)))


@lru_cache(maxsize=64)
def _elsewhere(code: str) -> re.Pattern:
    names = set(_ELSEWHERE)
    for other in COUNTRY_NAMES:
        if other != code:
            names |= _names(other)
    if code != "us":
        names |= _US_STATES
    names |= {r for r, members in _REGIONS.items() if code not in members}
    return _any(names)


def remote_open_to(code: str, location: str) -> bool | None:
    """Whether a remote job is open to people in the country, from its location line: "Remote"
    and "Remote (India)" are, "Remote - US" isn't. None when it can't be told."""
    text = place(location)
    if _WORLDWIDE.search(text) or in_country(code)(text):
        return True
    if any(code in members and re.search(rf"\b{r}\b", text) for r, members in _REGIONS.items()):
        return True
    if _elsewhere(code).search(text) or code != "us" and _US_CODES.search(location or ""):
        return False
    rest = set(re.sub(r"\b(?:remote|work from home|wfh|home|based)\b", " ", text).split())
    return True if not rest - _VAGUE else None


def is_vague(location: str, code: str) -> bool:
    """A location that doesn't say which city: "Hybrid", "Multiple locations", "India"."""
    text = place(location)
    if names := _names(code):
        text = _any(names).sub(" ", text)
    return not {w for w in text.split() if not w.isdigit()} - _VAGUE


def wanted(places: list[str], location: str) -> bool:
    """Whether the location is one of the user's places (or in one that is a country)."""
    text = place(location)
    for pl in places:
        if re.search(rf"\b{re.escape(pl)}\b", text):
            return True
        cities = COUNTRY_CITIES.get(pl)
        if cities and _any(cities).search(text):
            return True
    return False
