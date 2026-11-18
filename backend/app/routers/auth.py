from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import Preference, User
from app.schemas import AccountUpdate, InstanceInfo, LoginIn, RegisterIn, UserOut
from app.security import (
    SESSION_COOKIE,
    current_user,
    hash_password,
    make_session_token,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


def _set_cookie(response: Response, user: User, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        make_session_token(user.id, settings),
        max_age=settings.session_max_age_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
    )


@router.get("/instance", response_model=InstanceInfo)
def instance(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    users = _user_count(db)
    return InstanceInfo(
        users=users,
        max_users=settings.max_users,
        signup_open=settings.allow_signup and users < settings.max_users,
    )


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(
    body: RegisterIn,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if not settings.allow_signup:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign-up is turned off on this instance")
    if _user_count(db) >= settings.max_users:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"This instance already has {settings.max_users} users, the maximum",
        )
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
    user = User(
        email=email,
        display_name=body.display_name.strip(),
        password_hash=hash_password(body.password),
    )
    user.preference = Preference()
    db.add(user)
    db.commit()
    _set_cookie(response, user, settings)
    return user


@router.post("/login", response_model=UserOut)
def login(
    body: LoginIn,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    _set_cookie(response, user, settings)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.patch("/me", response_model=UserOut)
def update_me(
    body: AccountUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    if body.display_name is not None:
        user.display_name = body.display_name.strip()
    if body.timezone is not None:
        user.timezone = body.timezone
    db.commit()
    return user
