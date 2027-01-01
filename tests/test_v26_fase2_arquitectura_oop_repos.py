"""Pruebas de arquitectura MVC/OOP, repositorios, inyección de dependencias y cero SELECT * (Fase 2)."""
from __future__ import annotations

import ast
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

import auth_service as AUTH
import historial as H
import server as S
from app.core.errors import AppError
from app.core.pagination import CursorToken
from app.domain.entities import (
    OddsSnapshotEntity,
    PickEntity,
    PlanEntity,
    TicketEntity,
    UserAccountEntity,
)
from app.repositories import BillingRepository, UserRepository
from app.services import (
    BillingApplicationService,
    OddsStreamBroker,
    OddsStreamService,
    PickQueryService,
    TicketApplicationService,
)

ROOT = Path(__file__).resolve().parent.parent
_SKIP_DIRS = {
    ".git",
    "__pycache__",
    "tests",
    "scripts",
    "backups",
    "cache",
    "db_schema_export",
    "entrada",
    "reportes",
    "frontend",
    ".venv",
    "venv",
}
_RE_SELECT_STAR = re.compile(r"\bSELECT\s+(?:[a-zA-Z_]\w*\.)?\*", re.IGNORECASE)


def test_01_cero_select_star_en_produccion() -> None:
    """Guardrail permanente AGENTS.md §9: cero SELECT * en código Python de producción."""
    hits: list[str] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            path = Path(dirpath) / fn
            src = path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(src)
            docstring_nodes: set[int] = set()
            for node in ast.walk(tree):
                if (
                    isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    docstring_nodes.add(id(node.body[0].value))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docstring_nodes
                    and _RE_SELECT_STAR.search(node.value)
                ):
                    rel = path.relative_to(ROOT).as_posix()
                    hits.append(f"{rel}:{node.lineno}: {node.value.strip()[:120]}")
    assert not hits, "Se encontraron consultas SELECT * prohibidas en producción:\n" + "\n".join(hits)


def test_02_entidades_dominio_oop_inmutables() -> None:
    pick = PickEntity(
        id=10,
        fecha="2026-12-26",
        game_id="g1",
        mercado="1X2",
        seleccion="Local",
        cuota=2.10,
        prob_real=0.55,
        es_recomendado=True,
        resultado="PENDIENTE",
    )
    assert pick.expected_value() == round(0.55 * 2.10 - 1.0, 6)
    assert pick.is_actionable() is True

    tk = TicketEntity(
        id=7,
        user_id=3,
        fecha="2026-12-26",
        stake=15.0,
        cuota_total=2.45,
        prob_conjunta=0.48,
        resultado="PENDIENTE",
    )
    assert tk.potential_payout() == 36.75
    assert tk.is_settled() is False

    admin_u = UserAccountEntity(
        id=1, email="a@b.com", nombre="Admin", role="admin", status="ACTIVE", acceso_activo=False
    )
    assert admin_u.is_admin() is True
    assert admin_u.has_active_access() is True

    snap = OddsSnapshotEntity(
        id=99,
        fecha="2026-12-26",
        game_id="g1",
        mercado="1X2",
        seleccion="Local",
        cuota=2.10,
        captured_at_utc="2026-12-26T10:00:00+00:00",
    )
    assert snap.to_stream_dict()["cuota"] == 2.10


class _FakePickRepo:
    def __init__(self) -> None:
        self.last_kwargs: dict[str, Any] = {}

    def list_cursor_page(self, **kwargs: Any) -> tuple[list[PickEntity], str | None, bool]:
        self.last_kwargs = kwargs
        return (
            [
                PickEntity(
                    id=5,
                    fecha="2026-12-26",
                    game_id="g_mock",
                    liga="eng.1",
                    mercado="1X2",
                    seleccion="Local",
                )
            ],
            None,
            False,
        )


class _FakeTicketRepo:
    def list_cursor_page(
        self,
        *,
        user_id: int,
        limit: int,
        cursor: CursorToken | None = None,
        fecha_desde: str | None = None,
        fecha_hasta: str | None = None,
        resultado: str | None = None,
        solo_activos: bool = True,
    ) -> tuple[list[TicketEntity], str | None, bool]:
        _ = (limit, cursor, fecha_desde, fecha_hasta, resultado, solo_activos)
        return (
            [
                TicketEntity(
                    id=12,
                    user_id=user_id,
                    fecha="2026-12-26",
                    stake=10.0,
                    cuota_total=2.0,
                    prob_conjunta=0.5,
                )
            ],
            None,
            False,
        )

    def list_exposures_by_user(self, user_id: int, *, limit: int = 200) -> list[dict[str, Any]]:
        return [{"user_id": user_id, "limit": limit}]


class _FakeOddsRepo:
    def list_latest_by_game(self, game_id: str, *, limit: int = 100) -> list[OddsSnapshotEntity]:
        _ = limit
        return [
            OddsSnapshotEntity(
                id=1,
                fecha="2026-12-26",
                game_id=game_id,
                mercado="1X2",
                seleccion="Local",
                cuota=1.95,
                captured_at_utc="2026-12-26T12:00:00+00:00",
            )
        ]


class _FakeBillingRepo:
    def list_active_plans(self) -> list[PlanEntity]:
        return [
            PlanEntity(
                code="pro",
                nombre="Plan Pro",
                precio_mensual_usd=19.99,
                ai_monthly_limit=60,
                max_tickets_diarios=50,
            )
        ]

    def list_user_payments(self, user_id: int, *, limit: int = 50) -> list[dict[str, Any]]:
        return [{"id": 1, "user_id": user_id, "limit": limit}]


def test_03_servicios_oop_desacoplados_via_protocol() -> None:
    """Demuestra inversión de dependencias (SOLID-D): servicios testeables sin BD real."""
    fake_picks = _FakePickRepo()
    pick_svc = PickQueryService(pick_repo=fake_picks)
    items, nxt, more, lim = pick_svc.list_page(
        user={"role": "user", "ligas_permitidas": ["eng.1", "esp.1"]},
        limit=25,
        liga=" eng.1 ",
        estado="ganada",
    )
    assert len(items) == 1 and nxt is None and more is False and lim == 25
    assert fake_picks.last_kwargs["allowed_leagues"] == ["eng.1", "esp.1"]
    assert fake_picks.last_kwargs["liga"] == "eng.1"
    assert fake_picks.last_kwargs["estado"] == "GANADA"

    tk_svc = TicketApplicationService(ticket_repo=_FakeTicketRepo())
    tks, _, _, _ = tk_svc.list_page(user_id=42, limit=10)
    assert tks[0].user_id == 42
    assert tk_svc.list_exposures(42, limit=50) == [{"user_id": 42, "limit": 50}]

    odds_svc = OddsStreamService(odds_repo=_FakeOddsRepo(), broker=OddsStreamBroker())
    ev = odds_svc.build_initial_snapshot_event(odds_svc.validate_game_id("match_77"))
    assert ev["game_id"] == "match_77"
    assert ev["count"] == 1
    try:
        odds_svc.validate_game_id("bad id with spaces!!")
        raise AssertionError("Debió rechazar game_id inválido")
    except AppError as err:
        assert err.codigo == "ERR_VALIDACION_GAME_ID"

    bill_svc = BillingApplicationService(billing_repo=_FakeBillingRepo())
    plans = bill_svc.list_active_plans()
    assert len(plans) == 1 and plans[0]["code"] == "pro"
    assert bill_svc.list_user_payments(9)[0]["user_id"] == 9


@contextmanager
def _isolated_db() -> Iterator[TestClient]:
    prev_db = H.DB
    prev_url = os.environ.pop("DATABASE_URL", None)
    try:
        with tempfile.TemporaryDirectory() as td:
            H.DB = Path(td) / "fase2_oop.db"
            H.migrar_esquema(H.DB)
            with TestClient(S.app, base_url="https://testserver") as client:
                yield client
    finally:
        H.DB = prev_db
        if prev_url is not None:
            os.environ["DATABASE_URL"] = prev_url


def test_04_repositorios_y_billing_v1_end_to_end() -> None:
    with _isolated_db() as client:
        usr = AUTH.registrar_usuario(
            email="fase2@parley.test",
            nombre="Usuario Fase2",
            password="Password123!",
            role="user",
            status="PENDING_APPROVAL",
            plan_solicitado="basico",
        )
        assert UserRepository().count_admins() == 0
        plans = BillingRepository().list_active_plans()
        assert len(plans) >= 1

        r_plans = client.get("/api/v1/billing/plans")
        assert r_plans.status_code == 200
        assert len(r_plans.json()["plans"]) >= 1

        hdr = {"Authorization": f"Bearer {AUTH.crear_access_token(usr)}"}
        r_rep = client.post(
            "/api/v1/billing/report_payment",
            headers=hdr,
            json={
                "plan_code": plans[0].code,
                "monto_usd": 10.0,
                "metodo": "BINANCE",
                "referencia": "TX-FASE2-001",
                "dias_solicitados": 30,
            },
        )
        assert r_rep.status_code == 201, r_rep.text

        r_my = client.get("/api/v1/billing/my_payments", headers=hdr)
        assert r_my.status_code == 200
        payments = r_my.json()["payments"]
        assert len(payments) == 1
        assert payments[0]["referencia"] == "TX-FASE2-001"
