"""Router de salud del sistema: GET /api/v1/health."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

import historial as H
from api.app_meta import construir_estado_salud

router = APIRouter(tags=["health"])


@router.get("/health")
def get_health_v1() -> dict[str, Any]:
    """Retorna el estado de identidad, motor BD activo y aislamiento del entorno."""
    return construir_estado_salud(H.DB)
