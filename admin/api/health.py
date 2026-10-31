from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.database import get_db

router = APIRouter(tags=["Health"])


@router.get("/healthz")
async def health_check(db: Session = Depends(get_db)):
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    return {
        "status": "ok" if db_ok else "degraded",
        "service": "vhps-canva-admin-api",
        "database": "ok" if db_ok else "error",
        "timestamp": datetime.now(UTC).isoformat(),
    }
