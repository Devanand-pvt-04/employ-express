"""Calls to the user's OpenAI-compatible model (Groq by default) that must answer in JSON."""

import json
import re
from dataclasses import dataclass

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Credential, User
from app.security import EncryptionKeyMissing, decrypt_secret


class LLMError(RuntimeError):
    """The model couldn't be used. The message is shown to the user."""


@dataclass
class LLMConfig:
    base_url: str
    model: str
    api_key: str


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


def chat_json(
    conf: LLMConfig,
    system: str,
    user: str,
    timeout: float = 90.0,
    client: httpx.Client | None = None,
) -> dict:
    """Send one chat request in JSON mode and return the parsed object."""
    body = {
        "model": conf.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    own = client is None
    client = client or httpx.Client(timeout=timeout)
    try:
        try:
            resp = client.post(
                f"{conf.base_url}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {conf.api_key}"},
            )
            if resp.status_code == 400 and "response_format" in resp.text:
                # Some providers or models have no JSON mode; the prompt asks for JSON anyway.
                body.pop("response_format")
                resp = client.post(
                    f"{conf.base_url}/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {conf.api_key}"},
                )
        except httpx.HTTPError as exc:
            raise LLMError(f"Couldn't reach the AI model at {conf.base_url}.") from exc
    finally:
        if own:
            client.close()
    if resp.status_code in (401, 403):
        raise LLMError("The AI provider rejected the API key. Check it on the Setup screen.")
    if resp.status_code == 429:
        raise LLMError("The AI provider's free limit is used up for now. Try again later.")
    if resp.status_code == 413:
        raise LLMError("The document is too long for the AI model's limit.")
    if resp.status_code != 200:
        raise LLMError(f"The AI model answered with HTTP {resp.status_code}.")
    try:
        content = resp.json()["choices"][0]["message"]["content"] or ""
        data = parse_json_reply(content)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("The AI model's answer wasn't usable JSON.") from exc
    if not isinstance(data, dict):
        raise LLMError("The AI model's answer wasn't usable JSON.")
    return data
