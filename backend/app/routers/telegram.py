"""Where Telegram sends button presses. No login: Telegram proves itself with the bot's secret."""

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app import telegram_bot
from app.config import Settings, get_settings
from app.db import get_db

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


def bot_client() -> httpx.Client:
    return httpx.Client(timeout=10)


@router.post("/{user_id}")
def button_press(
    user_id: int,
    update: dict,
    x_telegram_bot_api_secret_token: str = Header(default=""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if not telegram_bot.authentic(db, user_id, x_telegram_bot_api_secret_token, settings):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not from your bot")
    with bot_client() as client:
        telegram_bot.press(db, user_id, update, settings, client)
    return {}
