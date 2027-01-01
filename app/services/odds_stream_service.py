"""Servicio OOP y broker pub/sub SSE de cuotas por partido (AGENTS.md §17)."""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import re
import threading
from typing import Any

from app.core.errors import AppError
from app.domain.ports.repositories import OddsRepositoryPort

_RE_GAME_ID = re.compile(r"^[A-Za-z0-9._:\-]{1,80}$")

SubscriberEntry = tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]


class OddsStreamBroker:
    """Broker pub/sub thread-safe en memoria segmentado por game_id."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, set[SubscriberEntry]] = {}

    def subscribe(self, game_id: str) -> SubscriberEntry:
        """Registra un suscriptor asyncio para un partido concreto."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        entry: SubscriberEntry = (loop, queue)
        with self._lock:
            self._subscribers.setdefault(game_id, set()).add(entry)
        return entry

    def unsubscribe(self, game_id: str, entry: SubscriberEntry) -> None:
        """Limpia el suscriptor al desconectarse el cliente o cambiar de ruta."""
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
        """Cuenta conexiones SSE activas (global o por game_id)."""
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


_SHARED_ODDS_BROKER = OddsStreamBroker()


def get_odds_stream_broker() -> OddsStreamBroker:
    """Devuelve la instancia singleton del broker SSE de cuotas."""
    return _SHARED_ODDS_BROKER


class OddsStreamService:
    """Orquesta validación de game_id, carga inicial desde repositorio y suscripción SSE."""

    def __init__(
        self,
        odds_repo: OddsRepositoryPort,
        broker: OddsStreamBroker | None = None,
    ) -> None:
        self._odds_repo = odds_repo
        self._broker = broker or get_odds_stream_broker()

    @property
    def broker(self) -> OddsStreamBroker:
        return self._broker

    @staticmethod
    def validate_game_id(game_id: str) -> str:
        """Valida formato de game_id o lanza ERR_VALIDACION_GAME_ID."""
        gid = game_id.strip()
        if not _RE_GAME_ID.match(gid):
            raise AppError(
                "ERR_VALIDACION_GAME_ID",
                "El parámetro game_id es obligatorio y debe tener formato válido.",
                status_code=400,
                accion="Proporciona un identificador de partido válido.",
                detalles={"game_id": "Requerido (1-80 caracteres alfanuméricos)."},
            )
        return gid

    def build_initial_snapshot_event(self, game_id: str, *, limit: int = 100) -> dict[str, Any]:
        """Construye el evento inicial odds_snapshot desde el repositorio."""
        entities = self._odds_repo.list_latest_by_game(game_id, limit=limit)
        snapshots = [e.to_stream_dict() for e in entities]
        return {
            "game_id": game_id,
            "count": len(snapshots),
            "updated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "snapshots": snapshots,
        }
