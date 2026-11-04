import asyncio
import json
import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from core.auth import get_current_user
from core.events import broadcaster
from core.models import User
from core.scope import allowed_pools

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Stream"])


@router.get("/stream")
async def event_stream(
    request: Request,
    current_user: User = Depends(get_current_user),
):
    # Shop users only receive events of their own pools.
    allowed = allowed_pools(current_user)
    queue = broadcaster.subscribe()

    async def event_generator():
        try:
            # Send initial connected event
            yield f"event: connected\ndata: {json.dumps({'user': current_user.username})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    # Wait for next event or 15s timeout for heartbeat ping
                    data = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if allowed is not None and data.get("pool") not in allowed:
                        continue
                    yield f"event: canva_event\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                except TimeoutError:
                    # Send heartbeat
                    yield "event: ping\ndata: {}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            broadcaster.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
