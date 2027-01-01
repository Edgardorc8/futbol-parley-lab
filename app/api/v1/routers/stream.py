"""Router SSE en tiempo real por partido /api/v1/stream/odds (AGENTS.md §17)."""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import re
import threading
from collections.abc import AsyncIterator
from typing import Any, cast

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

import historial as H
from app.core.errors import AppError
from app.core.security import require_active_subscription_v1

router = APIRouter(tags=["stream"])

_RE_GAME_ID = re.compile(r"^[A-Za-z0-9._:\-]{1,80}$")

_ODDS_COLUMNS = (
    "id, fecha, game_id, mercado, seleccion, linea, bookmaker, fuente, "
    "cuota, captured_at_utc, estado_mercado, es_valida_clv"
)

SubscriberEntry = tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]


class OddsStreamBroker:
    """Broker pub/sub en memoria segmentado por game_id para streams SSE de cuotas."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, set[SubscriberEntry]] = {}

    def subscribe(self, game_id: str) -> SubscriberEntry:
        """Registra un suscriptor asyncio para un game_id concreto."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        entry: SubscriberEntry = (loop, queue)
        with self._lock:
            self._subscribers.setdefault(game_id, set()).add(entry)
        return entry

    def unsubscribe(self, game_id: str, entry: SubscriberEntry) -> None:
        """Elimina al suscriptor cuando el cliente cierra la vista del partido."""
        with self._lock:
            bucket = self._subscribers.get(game_id)
            if not bucket:
                return
            bucket.discard(entry)
            if not bucket:
                self._subscribers.pop(game_id, None)

    def publish(self, game_id: str, payload: dict[str, Any]) -> int:
        """Publica una actualización de cuotas de forma segura desde cualquier hilo."""
        with self._lock:
            targets = list(self._subscribers.get(game_id, ()))
        delivered = 0
        for loop, queue in targets:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(_enqueue_latest, queue, payload)
                delivered += 1
            except RuntimeError:
                continue
        return delivered

    def active_count(self, game_id: str | None = None) -> int:
        """Cuenta conexiones SSE activas (global o por partido)."""
        with self._lock:
            if game_id is not None:
                return len(self._subscribers.get(game_id, ()))
            return sum(len(s) for s in self._subscribers.values())


def _enqueue_latest(queue: asyncio.Queue[dict[str, Any]], item: dict[str, Any]) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(item)


_ODDS_BROKER = OddsStreamBroker()


def get_odds_stream_broker() -> OddsStreamBroker:
    """Devuelve la instancia compartida del broker SSE de cuotas."""
    return _ODDS_BROKER


def fetch_latest_odds_snapshots(game_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
    """Consulta las capturas recientes de odds_snapshots para un partido (dual SQLite/PG16)."""
    safe_lim = max(1, min(200, int(limit)))
    sql = (
        f"SELECT {_ODDS_COLUMNS} FROM odds_snapshots "
        "WHERE game_id = ? "
        "ORDER BY captured_at_utc DESC, id DESC "
        "LIMIT ?"
    )
    with H._conn() as conn:
        rows = conn.execute(sql, (game_id, safe_lim)).fetchall()

    snapshots: list[dict[str, Any]] = []
    for row in rows:
        snapshots.append(
            {
                "id": int(row["id"]),
                "fecha": str(row["fecha"])[:10] if row["fecha"] else "",
                "game_id": str(row["game_id"] or game_id),
                "mercado": str(row["mercado"] or ""),
                "seleccion": str(row["seleccion"] or ""),
                "linea": float(row["linea"]) if row["linea"] is not None else None,
                "bookmaker": str(row["bookmaker"]) if row["bookmaker"] is not None else None,
                "fuente": str(row["fuente"]) if row["fuente"] is not None else None,
                "cuota": float(row["cuota"]) if row["cuota"] is not None else None,
                "captured_at_utc": str(row["captured_at_utc"] or ""),
                "estado_mercado": (
                    str(row["estado_mercado"]) if row["estado_mercado"] is not None else None
                ),
                "es_valida_clv": bool(row["es_valida_clv"]),
            }
        )
    return snapshots


@router.get("/stream/odds")
async def stream_odds_v1(
    request: Request,
    game_id: str = Query(default=""),
    once: bool = Query(default=False),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> StreamingResponse:
    """Stream SSE de cuotas por partido con cierre limpio al salir de la vista (§17)."""
    _ = user
    gid = game_id.strip()
    if not _RE_GAME_ID.match(gid):
        raise AppError(
            "ERR_VALIDACION_GAME_ID",
            "El parámetro game_id es obligatorio y debe tener formato válido.",
            status_code=400,
            accion="Proporciona un identificador de partido válido.",
            detalles={"game_id": "Requerido (1-80 caracteres alfanuméricos)."},
        )

    broker = get_odds_stream_broker()
    entry = broker.subscribe(gid)
    _, queue = entry

    async def _event_generator() -> AsyncIterator[str]:
        try:
            initial_snaps = fetch_latest_odds_snapshots(gid, limit=100)
            initial_payload = {
                "game_id": gid,
                "count": len(initial_snaps),
                "updated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
                "snapshots": initial_snaps,
            }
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
            broker.unsubscribe(gid, entry)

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
