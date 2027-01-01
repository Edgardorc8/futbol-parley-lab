"""Controlador MVC SSE /api/v1/stream/* inyectado con OddsStreamService (§17)."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, cast

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_odds_stream_service
from app.core.security import require_active_subscription_v1
from app.services.odds_stream_service import (
    OddsStreamBroker,
    OddsStreamService,
    get_odds_stream_broker,
)

router = APIRouter(tags=["stream"])

__all__ = ["OddsStreamBroker", "get_odds_stream_broker", "router"]


@router.get("/stream/odds")
async def stream_odds_v1(
    request: Request,
    game_id: str = Query(default=""),
    once: bool = Query(default=False),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
    service: OddsStreamService = Depends(get_odds_stream_service),
) -> StreamingResponse:
    """Stream SSE de cuotas por partido con limpieza automática al desconectar (§17)."""
    _ = user
    gid = service.validate_game_id(game_id)
    entry = service.broker.subscribe(gid)
    _, queue = entry

    async def _event_generator() -> AsyncIterator[str]:
        try:
            initial_payload = service.build_initial_snapshot_event(gid, limit=100)
            yield (
                "event: odds_snapshot\n"
                f"data: {json.dumps(initial_payload, ensure_ascii=False)}\n\n"
            )
            if once:
                return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    update = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield (
                        "event: odds_update\n"
                        f"data: {json.dumps(update, ensure_ascii=False)}\n\n"
                    )
                except TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            service.broker.unsubscribe(gid, entry)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/stream/sync")
async def stream_sync_v1(request: Request, once: bool = False) -> StreamingResponse:
    """Alias versionado del stream SSE global de sincronización de jornada."""
    import server as legacy_server

    resp = await legacy_server.api_sync_stream(request=request, once=once)
    return cast(StreamingResponse, resp)


@router.get("/sync/estado")
def sync_estado_v1() -> dict[str, Any]:
    """Estado ligero de sincronización bajo /api/v1/."""
    import server as legacy_server

    result: dict[str, Any] = legacy_server.api_sync_estado()
    return result
