from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.discovery.run import Budget
from app.matching import run as matching
from app.models import Preference, User
from app.schemas import PreferencesIn, PreferencesOut
from app.security import current_user

router = APIRouter(prefix="/api/preferences", tags=["preferences"])


def _get_or_create(db: Session, user: User) -> Preference:
    pref = db.get(Preference, user.id)
    if pref is None:
        pref = Preference(user_id=user.id)
        db.add(pref)
        db.commit()
    return pref


@router.get("", response_model=PreferencesOut)
def get_preferences(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _get_or_create(db, user)


@router.put("", response_model=PreferencesOut)
def put_preferences(
    body: PreferencesIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    pref = _get_or_create(db, user)
    for field, value in body.model_dump(mode="json").items():
        setattr(pref, field, value)
    db.commit()
    # Rescore with the new settings now, so the inbox reflects them; whatever doesn't fit in
    # the time is scored by the next hourly run.
    matching.score_user(db, user.id, Budget(15))
    db.refresh(pref)
    return pref
