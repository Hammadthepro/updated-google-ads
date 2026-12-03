"""A workspace's own Google connections (Ads, GA4, Search Console): status, connect, select, reconnect, disconnect."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.api.routers.integrations import _origin
from app.db.session import get_db
from app.models import User
from app.services.saas import google_connect as gc

router = APIRouter(prefix="/connect/google", tags=["google connections"])


@router.get("")
def status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return gc.status(db, user)


@router.post("/all/start")
def start_all(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """One Google consent for Ads + GA4 + Search Console together."""
    return gc.start(db, user, gc.ALL, _origin(request))


@router.post("/{provider}/connect/start")
def start(provider: str, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return gc.start(db, user, provider, _origin(request))


@router.get("/{provider}/options")
def options(provider: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return gc.options(db, user, provider)


class SelectIn(BaseModel):
    value: str


@router.post("/{provider}/select")
def select(provider: str, body: SelectIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return gc.choose(db, user, provider, body.value)


@router.post("/{provider}/disconnect")
def disconnect(provider: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return gc.disconnect(db, user, provider)
