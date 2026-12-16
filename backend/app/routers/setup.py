from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import connections
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Credential, Preference, SetupProgress, User, utcnow
from app.schemas import (
    CheckResult,
    ConnectionIn,
    ConnectionKind,
    ConnectionOut,
    SetupStepOut,
    SetupStepUpdate,
)
from app.security import EncryptionKeyMissing, current_user, decrypt_secret, encrypt_secret
from app.setup_steps import AUTO_STEP_FOR_KIND, STEPS, STEPS_BY_KEY

router = APIRouter(prefix="/api/setup", tags=["setup"])


# --- checklist -----------------------------------------------------------------


def _progress(db: Session, user: User) -> dict[str, bool]:
    rows = db.scalars(select(SetupProgress).where(SetupProgress.user_id == user.id))
    return {r.step_key: r.done for r in rows}


def _mark(db: Session, user: User, key: str, done: bool) -> None:
    row = db.scalar(
        select(SetupProgress).where(SetupProgress.user_id == user.id, SetupProgress.step_key == key)
    )
    if row is None:
        db.add(SetupProgress(user_id=user.id, step_key=key, done=done))
    else:
        row.done = done


@router.get("/steps", response_model=list[SetupStepOut])
def list_steps(user: User = Depends(current_user), db: Session = Depends(get_db)):
    done = _progress(db, user)
    return [SetupStepOut(**{**s.__dict__, "done": done.get(s.key, False)}) for s in STEPS]


@router.patch("/steps/{key}", response_model=SetupStepOut)
def update_step(
    key: str,
    body: SetupStepUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    step = STEPS_BY_KEY.get(key)
    if step is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such setup step")
    _mark(db, user, key, body.done)
    db.commit()
    return SetupStepOut(**{**step.__dict__, "done": body.done})


# --- connections -----------------------------------------------------------------


def _defaults(kind: str, settings: Settings) -> dict:
    d = dict(connections.DEFAULTS[kind])
    if kind == "llm":
        d["base_url"] = settings.llm_base_url
        d["model"] = settings.llm_model
    return d


def _get(db: Session, user: User, kind: str) -> Credential | None:
    return db.scalar(
        select(Credential).where(Credential.user_id == user.id, Credential.kind == kind)
    )


def _out(kind: str, cred: Credential | None, settings: Settings) -> ConnectionOut:
    merged = {**_defaults(kind, settings), **(cred.settings if cred else {})}
    return ConnectionOut(
        kind=kind,
        settings=merged,
        has_secret=bool(cred and cred.secret_encrypted),
        last_test_ok=cred.last_test_ok if cred else None,
        last_test_message=cred.last_test_message if cred else None,
        last_tested_at=cred.last_tested_at if cred else None,
    )


@router.get("/connections", response_model=list[ConnectionOut])
def list_connections(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    return [_out(k, _get(db, user, k), settings) for k in connections.DEFAULTS]


@router.put("/connections/{kind}", response_model=ConnectionOut)
def save_connection(
    kind: ConnectionKind,
    body: ConnectionIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    unknown = set(body.settings) - connections.ALLOWED_FIELDS[kind]
    if unknown:
        raise HTTPException(422, f"Unknown fields: {', '.join(sorted(unknown))}")
    cred = _get(db, user, kind)
    if cred is None:
        cred = Credential(user_id=user.id, kind=kind, settings={})
        db.add(cred)
    cleaned = {k: v.strip() if isinstance(v, str) else v for k, v in body.settings.items()}
    cred.settings = {**(cred.settings or {}), **cleaned}
    if body.secret is not None:
        if connections.SECRET_LABEL[kind] is None:
            raise HTTPException(422, f"{kind} takes no secret")
        secret = body.secret.replace(" ", "") if kind in ("imap", "smtp") else body.secret.strip()
        try:
            cred.secret_encrypted = encrypt_secret(secret, settings) if secret else None
        except EncryptionKeyMissing as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    # Settings changed, so the last result no longer applies.
    cred.last_test_ok = None
    cred.last_test_message = None
    db.commit()
    return _out(kind, cred, settings)


def _secret(cred: Credential | None, settings: Settings) -> str | None:
    if cred is None or not cred.secret_encrypted:
        return None
    return decrypt_secret(cred.secret_encrypted, settings)


def _llm_key(cred: Credential | None, settings: Settings) -> str | None:
    """The user's own API key, else the instance-wide one."""
    return _secret(cred, settings) or settings.llm_api_key or None


@router.post("/connections/{kind}/test", response_model=CheckResult)
async def test_connection(
    kind: ConnectionKind,
    send_email: bool = False,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    cred = _get(db, user, kind)
    conf = {**_defaults(kind, settings), **(cred.settings if cred else {})}
    try:
        secret = _secret(cred, settings)
    except EncryptionKeyMissing as exc:
        return CheckResult(ok=False, message=str(exc))
    timeout = settings.connection_timeout

    if kind == "imap":
        result = await run_in_threadpool(connections.test_imap, conf, secret, timeout)
    elif kind == "smtp":
        to = conf.get("username") if send_email else None
        result = await run_in_threadpool(connections.test_smtp, conf, secret, timeout, to)
    elif kind == "telegram":
        result = await run_in_threadpool(connections.test_telegram, conf, secret, timeout)
    elif kind in ("adzuna", "jooble"):
        pref = db.get(Preference, user.id)
        country = (pref.search_country if pref else "") or "in"
        result = await run_in_threadpool(
            connections.test_job_search, kind, conf, secret, timeout, country
        )
    else:
        key = _llm_key(cred, settings)
        result = await run_in_threadpool(connections.test_llm, conf, key, timeout)

    if cred is None:
        cred = Credential(user_id=user.id, kind=kind, settings={})
        db.add(cred)
    cred.last_test_ok = result.ok
    cred.last_test_message = result.message
    cred.last_tested_at = utcnow()
    if result.ok and kind in AUTO_STEP_FOR_KIND:
        _mark(db, user, AUTO_STEP_FOR_KIND[kind], True)
    db.commit()
    return result


@router.post("/connections/telegram/find-chat", response_model=ConnectionOut)
async def find_telegram_chat(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    cred = _get(db, user, "telegram")
    try:
        secret = _secret(cred, settings)
    except EncryptionKeyMissing as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    chat_id, result = await run_in_threadpool(
        connections.find_telegram_chat_id, secret, settings.connection_timeout
    )
    if chat_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, result.message)
    assert cred is not None  # a secret implies a row
    cred.settings = {**(cred.settings or {}), "chat_id": chat_id}
    db.commit()
    return _out("telegram", cred, settings)
