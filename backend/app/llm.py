"""Calls to the user's OpenAI-compatible model (Groq by default) that must answer in JSON."""

import json
import re
import time
from dataclasses import dataclass

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Credential, User
from app.security import EncryptionKeyMissing, decrypt_secret


class LLMError(RuntimeError):
    """The model couldn't be used. The message is shown to the user."""


class RateLimited(LLMError):
    """HTTP 429. retry_after is the provider's hint in seconds, when it gave one."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return float(resp.headers.get("retry-after", ""))
    except ValueError:
        return None


@dataclass
class LLMConfig:
    base_url: str
    model: str
    api_key: str


@dataclass
class Quota:
    """The provider's daily request limit, as its last answer reported it."""

    limit: int
    remaining: int
    at: float  # time.monotonic()


# Automatic work (reading job descriptions and alert emails) stops when less than this share of
# the day's requests is left, so what the user asks for (tailoring, imports) still works.
BACKGROUND_RESERVE = 0.25
QUOTA_STALE_S = 50 * 60  # an older report is checked again: the hourly run may try once
_quotas: dict[tuple[str, str, str], Quota] = {}


def _note_quota(conf: LLMConfig, resp: httpx.Response) -> None:
    """Groq reports its requests-per-day limit in these headers on every answer. Providers
    that don't send them are never held back."""
    try:
        limit = int(resp.headers["x-ratelimit-limit-requests"])
        remaining = int(resp.headers["x-ratelimit-remaining-requests"])
    except (KeyError, ValueError):
        return
    key = (conf.base_url, conf.model, conf.api_key)
    _quotas[key] = Quota(limit, remaining, time.monotonic())


def background_ok(conf: LLMConfig) -> bool:
    """Whether automatic work may use the model now, or should leave the rest of today's
    requests to the user."""
    q = _quotas.get((conf.base_url, conf.model, conf.api_key))
    if q is None or time.monotonic() - q.at > QUOTA_STALE_S:
        return True
    return q.remaining > q.limit * BACKGROUND_RESERVE


def config_for(db: Session, user: User, settings: Settings) -> LLMConfig | None:
    """The user's model settings from the Setup screen, falling back to the instance's.
    None when no API key is available."""
    cred = db.scalar(
        select(Credential).where(Credential.user_id == user.id, Credential.kind == "llm")
    )
    conf = cred.settings if cred else {}
    key = None
    if cred and cred.secret_encrypted:
        try:
            key = decrypt_secret(cred.secret_encrypted, settings)
        except EncryptionKeyMissing:
            key = None
    key = key or settings.llm_api_key
    if not key:
        return None
    return LLMConfig(
        base_url=(conf.get("base_url") or settings.llm_base_url).rstrip("/"),
        model=conf.get("model") or settings.llm_model,
        api_key=key,
    )


def parse_json_reply(text: str):
    """Read JSON from a model reply, tolerating ```json fences and words around it."""
    text = text.strip()
    if m := re.search(r"```(?:json)?\s*(.*?)```", text, re.S):
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    end = max(text.rfind("}"), text.rfind("]"))
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    raise ValueError("The reply isn't valid JSON")


def _error(resp: httpx.Response) -> dict:
    try:
        err = resp.json().get("error")
    except ValueError:
        return {"message": resp.text[:300]}
    return err if isinstance(err, dict) else {"message": str(err or resp.text[:300])}


def chat_json(
    conf: LLMConfig,
    system: str,
    user: str,
    timeout: float = 90.0,
    client: httpx.Client | None = None,
) -> dict:
    """Send one chat request in JSON mode and return the parsed object.

    JSON mode is strict on some providers: Groq answers HTTP 400 (json_validate_failed) when the
    model's output isn't valid JSON, which gpt-oss models do now and then. Then the rejected
    output is used if it parses, or the request is retried once without JSON mode, since the
    prompt asks for JSON anyway and the reader tolerates text around it.
    """
    body: dict = {
        "model": conf.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    if "gpt-oss" in conf.model:
        body["reasoning_effort"] = "low"  # extraction needs little thought; saves tokens
    headers = {"Authorization": f"Bearer {conf.api_key}"}
    own = client is None
    client = client or httpx.Client(timeout=timeout)
    try:
        try:
            resp = client.post(f"{conf.base_url}/chat/completions", json=body, headers=headers)
            if resp.status_code == 400:
                err = _error(resp)
                if failed := err.get("failed_generation"):
                    try:
                        data = parse_json_reply(failed)
                        if isinstance(data, dict):
                            return data
                    except ValueError:
                        pass
                body.pop("response_format")
                resp = client.post(f"{conf.base_url}/chat/completions", json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise LLMError(f"Couldn't reach the AI model at {conf.base_url}.") from exc
    finally:
        if own:
            client.close()
    _note_quota(conf, resp)
    if resp.status_code in (401, 403):
        raise LLMError("The AI provider rejected the API key. Check it on the Setup screen.")
    if resp.status_code == 429:
        raise RateLimited(
            "The AI provider's free limit is used up for now. Try again later.",
            _retry_after(resp),
        )
    if resp.status_code == 413:
        raise LLMError("The document is too long for the AI model's limit.")
    if resp.status_code != 200:
        message = str(_error(resp).get("message") or "")[:200]
        raise LLMError(f"The AI model answered with HTTP {resp.status_code}: {message}")
    try:
        content = resp.json()["choices"][0]["message"]["content"] or ""
        data = parse_json_reply(content)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("The AI model's answer wasn't usable JSON.") from exc
    if not isinstance(data, dict):
        raise LLMError("The AI model's answer wasn't usable JSON.")
    return data
