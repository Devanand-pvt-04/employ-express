from datetime import datetime
from typing import Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

WorkMode = Literal["remote", "hybrid", "onsite"]


def _clean_list(values: list[str]) -> list[str]:
    """Trim, drop blanks and case-insensitive duplicates, keep order."""
    seen: set[str] = set()
    out: list[str] = []
    for v in values:
        v = v.strip()
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


# --- auth --------------------------------------------------------------------


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str
    timezone: str


class AccountUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        if v is not None and v not in available_timezones():
            raise ValueError("Unknown timezone")
        return v


class InstanceInfo(BaseModel):
    users: int
    max_users: int
    signup_open: bool


# --- preferences -------------------------------------------------------------


class Role(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    synonyms: list[str] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Role title can't be blank")
        return v

    @field_validator("synonyms")
    @classmethod
    def _syn(cls, v: list[str]) -> list[str]:
        return _clean_list(v)


class PreferencesIn(BaseModel):
    roles: list[Role] = Field(default_factory=list)
    stacks: list[str] = Field(default_factory=list)
    exp_min: float | None = Field(default=None, ge=0, le=50)
    exp_max: float | None = Field(default=None, ge=0, le=50)
    locations: list[str] = Field(default_factory=list)
    work_modes: list[WorkMode] = Field(default_factory=list)
    notice_period_days: int | None = Field(default=None, ge=0, le=365)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    current_ctc: float | None = Field(default=None, ge=0)
    expected_ctc: float | None = Field(default=None, ge=0)
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    excluded_companies: list[str] = Field(default_factory=list)
    score_threshold: int = Field(default=60, ge=0, le=100)
    digest_size: int = Field(default=15, ge=1, le=100)
    digest_time: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    notify_email: bool = True
    notify_telegram: bool = True
    ghosted_after_days: int = Field(default=21, ge=1, le=180)

    @field_validator(
        "stacks", "locations", "include_keywords", "exclude_keywords", "excluded_companies"
    )
    @classmethod
    def _lists(cls, v: list[str]) -> list[str]:
        return _clean_list(v)

    @field_validator("work_modes")
    @classmethod
    def _modes(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        return v.upper()

    @model_validator(mode="after")
    def _ranges(self) -> "PreferencesIn":
        if self.exp_min is not None and self.exp_max is not None and self.exp_min > self.exp_max:
            raise ValueError("Minimum experience can't be more than maximum experience")
        seen: set[str] = set()
        roles: list[Role] = []
        for r in self.roles:
            if r.title.lower() not in seen:
                seen.add(r.title.lower())
                roles.append(r)
        self.roles = roles
        return self


class PreferencesOut(PreferencesIn):
    model_config = ConfigDict(from_attributes=True)

    updated_at: datetime | None = None


# --- setup checklist ---------------------------------------------------------


class SetupStepOut(BaseModel):
    key: str
    group: str
    title: str
    why: str
    how_to: list[str]
    links: list[dict[str, str]]
    optional: bool
    auto: str | None  # connection kind that completes this step automatically
    done: bool


class SetupStepUpdate(BaseModel):
    done: bool


# --- connections -------------------------------------------------------------

ConnectionKind = Literal["imap", "smtp", "telegram", "ollama"]


class ConnectionIn(BaseModel):
    """Non-secret settings plus an optional new secret.

    Leave `secret` out to keep the stored one; send an empty string to clear it.
    """

    settings: dict[str, str | int | bool | None] = Field(default_factory=dict)
    secret: str | None = None


class ConnectionOut(BaseModel):
    kind: ConnectionKind
    settings: dict
    has_secret: bool
    last_test_ok: bool | None
    last_test_message: str | None
    last_tested_at: datetime | None


class CheckResult(BaseModel):
    ok: bool
    message: str
    detail: str | None = None
