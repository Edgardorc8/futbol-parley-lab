"""Clase base de repositorios sobre el adaptador dual SQLite / PostgreSQL 16."""
from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import historial as H

ConnectionFactory = Callable[[], AbstractContextManager[Any]]


class BaseRepository:
    """Provee acceso transaccional dual y helpers seguros de deserialización."""

    def __init__(self, conn_factory: ConnectionFactory | None = None) -> None:
        self._conn_factory: ConnectionFactory = conn_factory or H._conn

    def _connect(self) -> AbstractContextManager[Any]:
        return self._conn_factory()

    @staticmethod
    def _to_float(value: Any) -> float | None:
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _to_str(value: Any) -> str | None:
        if value is None:
            return None
        txt = str(value).strip()
        return txt or None

    @staticmethod
    def _parse_json_list(raw: Any) -> list[dict[str, Any]]:
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)]
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [x for x in parsed if isinstance(x, dict)]
            except Exception:
                return []
        return []

    @staticmethod
    def _parse_json_dict(raw: Any) -> dict[str, Any]:
        if isinstance(raw, dict):
            return dict(raw)
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                return {}
        return {}
