"""Password hashing, session cookies and secret encryption."""

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import User

SESSION_COOKIE = "ee_session"


# --- passwords ---------------------------------------------------------------


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


# --- sessions ----------------------------------------------------------------


def _serializer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.session_secret, salt="ee-session")


def make_session_token(user_id: int, settings: Settings) -> str:
    return _serializer(settings).dumps({"uid": user_id})


def read_session_token(token: str, settings: Settings) -> int | None:
    max_age = settings.session_max_age_days * 86400
    try:
        data = _serializer(settings).loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    uid = data.get("uid") if isinstance(data, dict) else None
    return uid if isinstance(uid, int) else None


def current_user(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    uid = read_session_token(token, settings) if token else None
    user = db.get(User, uid) if uid else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return user


# --- secret encryption (SET-4) ------------------------------------------------


class EncryptionKeyMissing(RuntimeError):
    pass


def _fernet(settings: Settings) -> Fernet:
    if not settings.encryption_key:
        raise EncryptionKeyMissing(
            "EE_ENCRYPTION_KEY is not set, so secrets can't be stored. "
            "Generate one and add it to your .env (see README)."
        )
    try:
        return Fernet(settings.encryption_key.encode())
    except ValueError as exc:
        raise EncryptionKeyMissing("EE_ENCRYPTION_KEY is not a valid Fernet key.") from exc


def encrypt_secret(plaintext: str, settings: Settings) -> str:
    return _fernet(settings).encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str, settings: Settings) -> str:
    try:
        return _fernet(settings).decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise EncryptionKeyMissing(
            "A stored secret can't be decrypted. EE_ENCRYPTION_KEY may have changed; "
            "re-enter the secret on the Setup screen."
        ) from exc
