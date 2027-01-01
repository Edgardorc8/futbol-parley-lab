"""Paginación por cursor opaco y validación de filtros de consulta (AGENTS.md §16)."""
from __future__ import annotations

import base64
import datetime as dt
import json
from dataclasses import dataclass

from app.core.errors import AppError

MAX_PAGE_LIMIT = 200
DEFAULT_PAGE_LIMIT = 50


@dataclass(frozen=True)
class CursorToken:
    """Cursor compuesto estable (fecha, id) para paginación keyset sin duplicados ni saltos."""

    fecha: str
    row_id: int


def encode_cursor(fecha: str, row_id: int) -> str:
    """Codifica un par (fecha, id) en un cursor opaco base64url sin relleno."""
    payload = json.dumps({"f": str(fecha)[:10], "id": int(row_id)}, separators=(",", ":")).encode(
        "utf-8"
    )
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def decode_cursor(cursor: str) -> CursorToken:
    """Decodifica y valida un cursor opaco; lanza AppError(ERR_VALIDACION_CURSOR) si es inválido."""
    raw = str(cursor or "").strip()
    if not raw or len(raw) > 256:
        raise AppError(
            "ERR_VALIDACION_CURSOR",
            "El cursor de paginación no es válido.",
            status_code=400,
            accion="Reinicia la consulta sin cursor.",
            detalles={"cursor": "Formato inválido."},
        )
    try:
        padded = raw + "=" * (-len(raw) % 4)
        obj = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(obj, dict) or "f" not in obj or "id" not in obj:
            raise ValueError("missing fields")
        fecha_str = str(obj["f"])[:10]
        dt.date.fromisoformat(fecha_str)
        row_id = int(obj["id"])
        if row_id <= 0:
            raise ValueError("non-positive id")
        return CursorToken(fecha=fecha_str, row_id=row_id)
    except Exception as exc:
        raise AppError(
            "ERR_VALIDACION_CURSOR",
            "El cursor de paginación está dañado o expiró.",
            status_code=400,
            accion="Vuelve a solicitar la primera página.",
            detalles={"cursor": "No se pudo decodificar el cursor."},
        ) from exc


def validate_limit(limit: int, *, max_limit: int = MAX_PAGE_LIMIT) -> int:
    """Valida el parámetro limit exigiendo 1 <= limit <= 200 (AGENTS.md §16)."""
    if limit < 1 or limit > max_limit:
        raise AppError(
            "ERR_VALIDACION_LIMIT",
            f"El parámetro limit debe estar entre 1 y {max_limit}.",
            status_code=400,
            accion=f"Ajusta limit a un valor entre 1 y {max_limit}.",
            detalles={"limit": f"Valor recibido ({limit}) fuera de rango [1, {max_limit}]."},
        )
    return int(limit)


def validate_iso_date(value: str | None, field_name: str) -> str | None:
    """Valida una fecha opcional en formato estricto YYYY-MM-DD."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        parsed = dt.date.fromisoformat(cleaned)
    except ValueError as exc:
        raise AppError(
            "ERR_VALIDACION_FECHA",
            f"El parámetro {field_name} debe usar formato YYYY-MM-DD.",
            status_code=400,
            accion="Envía una fecha ISO válida (ej. 2026-12-26).",
            detalles={field_name: f"Fecha inválida: {cleaned}"},
        ) from exc
    return parsed.isoformat()
