"""Pruebas de contratos /api/v1/ (Fase 1 — AGENTS.md §§14, 15, 16, 17, 19 y 20)."""
from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient

import auth_service as AUTH
import historial as H
import server as S
from app.api.v1.routers.stream import get_odds_stream_broker


@contextmanager
def _isolated_v1_env() -> Iterator[TestClient]:
    """Crea una BD temporal aislada (SQLite local) y un TestClient HTTPS para cookies Secure."""
    prev_db = H.DB
    prev_url = os.environ.pop("DATABASE_URL", None)
    try:
        with tempfile.TemporaryDirectory() as td:
            H.DB = Path(td) / "fase1_v1.db"
            H.migrar_esquema(H.DB)
            with TestClient(S.app, base_url="https://testserver") as client:
                yield client
    finally:
        H.DB = prev_db
        if prev_url is not None:
            os.environ["DATABASE_URL"] = prev_url


def _seed_admin_and_user() -> tuple[dict, dict]:
    adm = AUTH.registrar_usuario(
        email="admin.v1@parley.test",
        nombre="Admin V1",
        password="Password123!",
        role="admin",
        status="ACTIVE",
        plan_solicitado="vip",
    )
    usr = AUTH.registrar_usuario(
        email="user.v1@parley.test",
        nombre="Usuario V1",
        password="Password123!",
        role="user",
        status="ACTIVE",
        plan_solicitado="pro",
    )
    with H._conn() as c:
        c.execute(
            "UPDATE subscriptions SET status='ACTIVE', expires_at='2099-01-01T00:00:00+00:00' WHERE user_id=?",
            (int(usr["id"]),),
        )
    return adm, AUTH.obtener_usuario_completo(int(usr["id"])) or usr


def test_01_auth_v1_cookie_httponly_refresh_y_logout() -> None:
    with _isolated_v1_env() as client:
        _seed_admin_and_user()

        r_login = client.post(
            "/api/v1/auth/login",
            json={"email": "admin.v1@parley.test", "password": "Password123!"},
        )
        assert r_login.status_code == 200, r_login.text
        data = r_login.json()
        assert data["access_token"]
        assert data["token_type"] == "bearer"
        assert data["expires_in"] > 0
        assert data["expires_at"] > 0
        assert "refresh_token" not in data, "refresh_token no debe exponerse en JSON (§14)"

        set_cookie = r_login.headers.get("set-cookie", "")
        assert "fpl_refresh_token=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "secure" in set_cookie.lower()
        assert "samesite=strict" in set_cookie.lower()
        assert "path=/api/v1/auth/refresh" in set_cookie.lower()

        old_cookie_val = client.cookies.get("fpl_refresh_token")
        assert old_cookie_val

        # /api/v1/auth/me devuelve el recurso directamente (sin envelope)
        r_me = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {data['access_token']}"},
        )
        assert r_me.status_code == 200
        assert r_me.json()["email"] == "admin.v1@parley.test"

        # Refresh vía cookie httpOnly (sin body) rota el token
        r_ref = client.post("/api/v1/auth/refresh")
        assert r_ref.status_code == 200, r_ref.text
        ref_data = r_ref.json()
        assert ref_data["access_token"]
        assert "refresh_token" not in ref_data
        new_cookie_val = client.cookies.get("fpl_refresh_token")
        assert new_cookie_val and new_cookie_val != old_cookie_val

        # Replay con el refresh token anterior ya revocado debe fallar con 401 ERR_AUTH_REFRESH_INVALID
        with TestClient(S.app, base_url="https://testserver") as replay_client:
            replay_client.cookies.set(
                "fpl_refresh_token",
                old_cookie_val,
                domain="testserver",
                path="/api/v1/auth/refresh",
            )
            r_replay = replay_client.post("/api/v1/auth/refresh")
            assert r_replay.status_code == 401
            err_body = r_replay.json()
            assert err_body["ok"] is False
            assert err_body["error"]["codigo"] == "ERR_AUTH_REFRESH_INVALID"
            assert err_body["request_id"].startswith("req_")

        # Logout revoca sesiones en BD y limpia cookie
        r_out = client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {ref_data['access_token']}"},
        )
        assert r_out.status_code == 200
        assert r_out.json() == {"revoked": True}

        # Intentar refrescar tras logout con el token que era válido debe devolver 401
        with TestClient(S.app, base_url="https://testserver") as post_logout_client:
            post_logout_client.cookies.set(
                "fpl_refresh_token",
                new_cookie_val,
                domain="testserver",
                path="/api/v1/auth/refresh",
            )
            r_after = post_logout_client.post("/api/v1/auth/refresh")
            assert r_after.status_code == 401
            assert r_after.json()["error"]["codigo"] == "ERR_AUTH_REFRESH_INVALID"


def test_02_error_envelope_request_id_y_roles() -> None:
    with _isolated_v1_env() as client:
        _, usr = _seed_admin_and_user()

        # 401 sin token
        r_unauth = client.get("/api/v1/auth/me")
        assert r_unauth.status_code == 401
        body = r_unauth.json()
        assert body["ok"] is False
        assert body["error"]["codigo"] == "ERR_AUTH_REQUIRED"
        assert body["error"]["mensaje"]
        assert body["request_id"].startswith("req_")
        assert r_unauth.headers.get("x-request-id") == body["request_id"]

        # 422 Pydantic validation envelope con detalles por campo
        r_val = client.post("/api/v1/auth/login", json={"email": "x"})
        assert r_val.status_code == 422
        v_body = r_val.json()
        assert v_body["ok"] is False
        assert v_body["error"]["codigo"] == "ERR_VALIDACION_PAYLOAD"
        assert isinstance(v_body["error"]["detalles"], dict)
        assert "password" in v_body["error"]["detalles"]

        # 401 credenciales inválidas
        r_bad = client.post(
            "/api/v1/auth/login",
            json={"email": "user.v1@parley.test", "password": "WrongPassword!"},
        )
        assert r_bad.status_code == 401
        assert r_bad.json()["error"]["codigo"] == "ERR_AUTH_INVALID_CREDENTIALS"

        # 403 usuario normal intentando entrar a /api/v1/admin/*
        usr_tok = AUTH.crear_access_token(usr)
        r_forb = client.get(
            "/api/v1/admin/metrics",
            headers={"Authorization": f"Bearer {usr_tok}"},
        )
        assert r_forb.status_code == 403
        assert r_forb.json()["error"]["codigo"] == "ERR_AUTH_FORBIDDEN"


def test_03_paginacion_cursor_picks_y_tickets_aislamiento() -> None:
    with _isolated_v1_env() as client:
        adm, usr_a = _seed_admin_and_user()
        usr_b = AUTH.registrar_usuario(
            email="userb.v1@parley.test",
            nombre="Usuario B",
            password="Password123!",
            role="user",
            status="ACTIVE",
            plan_solicitado="pro",
        )
        with H._conn() as c:
            c.execute(
                "UPDATE subscriptions SET status='ACTIVE', expires_at='2099-01-01T00:00:00+00:00' WHERE user_id=?",
                (int(usr_b["id"]),),
            )
            for idx in range(7):
                f_iso = "2026-12-26" if idx >= 3 else "2026-12-25"
                c.execute(
                    """INSERT INTO picks (
                           fecha, game_id, liga, partido, hora, mercado, mercado_canonico,
                           seleccion, linea_clave, cuota, cuota_ejecutable, prob_real,
                           categoria, es_recomendado, resultado
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        f_iso,
                        f"g_cur_{idx}",
                        "eng.1",
                        f"Home {idx} vs Away {idx}",
                        "12:00",
                        "1X2",
                        "1X2",
                        "Local",
                        "",
                        1.85,
                        1.85,
                        0.60,
                        "RECOMENDADO" if idx % 2 == 0 else "OBSERVADO",
                        1 if idx % 2 == 0 else 0,
                        "PENDIENTE",
                    ),
                )
            for idx in range(5):
                f_iso = "2026-12-26" if idx >= 2 else "2026-12-25"
                c.execute(
                    """INSERT INTO tickets (
                           user_id, fecha, stake, cuota_total, prob_conjunta,
                           patas_json, resultado, beneficio, importe_devuelto, notas, es_activo
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,1)""",
                    (
                        int(usr_a["id"]),
                        f_iso,
                        10.0,
                        2.10,
                        0.52,
                        json.dumps([{"partido": f"A-{idx}", "cuota": 2.10}]),
                        "PENDIENTE",
                        0.0,
                        0.0,
                        f"nota-a-{idx}",
                    ),
                )
            for idx in range(2):
                c.execute(
                    """INSERT INTO tickets (
                           user_id, fecha, stake, cuota_total, prob_conjunta,
                           patas_json, resultado, beneficio, importe_devuelto, notas, es_activo
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,1)""",
                    (
                        int(usr_b["id"]),
                        "2026-12-26",
                        25.0,
                        3.00,
                        0.35,
                        json.dumps([{"partido": f"B-{idx}", "cuota": 3.00}]),
                        "PENDIENTE",
                        0.0,
                        0.0,
                        f"nota-b-{idx}",
                    ),
                )

        adm_hdr = {"Authorization": f"Bearer {AUTH.crear_access_token(adm)}"}
        usr_a_hdr = {"Authorization": f"Bearer {AUTH.crear_access_token(usr_a)}"}

        # Validaciones §16: limit > 200, cursor inválido y fecha inválida
        r_lim = client.get("/api/v1/picks?limit=201", headers=adm_hdr)
        assert r_lim.status_code == 400
        assert r_lim.json()["error"]["codigo"] == "ERR_VALIDACION_LIMIT"

        r_cur = client.get("/api/v1/picks?cursor=invalido!!!", headers=adm_hdr)
        assert r_cur.status_code == 400
        assert r_cur.json()["error"]["codigo"] == "ERR_VALIDACION_CURSOR"

        r_date = client.get("/api/v1/picks?fecha_desde=2026-99-99", headers=adm_hdr)
        assert r_date.status_code == 400
        assert r_date.json()["error"]["codigo"] == "ERR_VALIDACION_FECHA"

        # Recorrido completo de picks con limit=3: cero duplicados, cero saltos
        seen_ids: list[int] = []
        cursor: str | None = None
        pages = 0
        while True:
            url = "/api/v1/picks?limit=3" + (f"&cursor={cursor}" if cursor else "")
            resp = client.get(url, headers=adm_hdr)
            assert resp.status_code == 200, resp.text
            page = resp.json()
            pages += 1
            seen_ids.extend(item["id"] for item in page["items"])
            if not page["has_more"]:
                assert page["next_cursor"] is None
                break
            cursor = page["next_cursor"]
            assert cursor
        assert pages == 3
        assert len(seen_ids) == 7
        assert len(set(seen_ids)) == 7

        # Recorrido de tickets del usuario A con limit=2: aislamiento multi-tenant total
        seen_tk_ids: list[int] = []
        seen_notas: list[str] = []
        cursor = None
        while True:
            url = "/api/v1/tickets?limit=2" + (f"&cursor={cursor}" if cursor else "")
            resp = client.get(url, headers=usr_a_hdr)
            assert resp.status_code == 200, resp.text
            page = resp.json()
            for tk in page["items"]:
                seen_tk_ids.append(tk["id"])
                seen_notas.append(tk["notas"])
            if not page["has_more"]:
                break
            cursor = page["next_cursor"]
        assert len(seen_tk_ids) == 5
        assert len(set(seen_tk_ids)) == 5
        assert all(n.startswith("nota-a-") for n in seen_notas)


def test_04_sse_odds_stream_por_partido() -> None:
    with _isolated_v1_env() as client:
        adm, _ = _seed_admin_and_user()
        hdr = {"Authorization": f"Bearer {AUTH.crear_access_token(adm)}"}

        with H._conn() as c:
            for idx, sel in enumerate(("Local", "Empate"), start=1):
                c.execute(
                    """INSERT INTO odds_snapshots (
                           fecha, game_id, liga, partido, mercado, seleccion, linea,
                           bookmaker, fuente, cuota, captured_at_utc, estado_mercado, es_valida_clv
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                    (
                        "2026-12-26",
                        "g_sse_001",
                        "eng.1",
                        "Arsenal vs Chelsea",
                        "1X2",
                        sel,
                        None,
                        "pinnacle",
                        "bzzoiro",
                        1.90 + idx * 0.1,
                        f"2026-12-26T15:0{idx}:00+00:00",
                        "PREMATCH",
                    ),
                )
            c.execute(
                """INSERT INTO odds_snapshots (
                       fecha, game_id, liga, partido, mercado, seleccion, linea,
                       bookmaker, fuente, cuota, captured_at_utc, estado_mercado, es_valida_clv
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                (
                    "2026-12-26",
                    "g_other_999",
                    "eng.1",
                    "Liverpool vs Everton",
                    "1X2",
                    "Local",
                    None,
                    "pinnacle",
                    "bzzoiro",
                    1.55,
                    "2026-12-26T15:05:00+00:00",
                    "PREMATCH",
                ),
            )

        # game_id vacío -> 400 ERR_VALIDACION_GAME_ID
        r_bad = client.get("/api/v1/stream/odds?game_id=", headers=hdr)
        assert r_bad.status_code == 400
        assert r_bad.json()["error"]["codigo"] == "ERR_VALIDACION_GAME_ID"

        # Stream válido con once=true devuelve solo los 2 snapshots del partido y limpia suscriptor
        r_sse = client.get("/api/v1/stream/odds?game_id=g_sse_001&once=true", headers=hdr)
        assert r_sse.status_code == 200
        assert "text/event-stream" in r_sse.headers.get("content-type", "")
        assert "event: odds_snapshot" in r_sse.text
        data_line = next(ln for ln in r_sse.text.splitlines() if ln.startswith("data: "))
        payload = json.loads(data_line[len("data: ") :])
        assert payload["game_id"] == "g_sse_001"
        assert payload["count"] == 2
        assert all(s["game_id"] == "g_sse_001" for s in payload["snapshots"])
        assert get_odds_stream_broker().active_count("g_sse_001") == 0


def test_05_observabilidad_errors_client_y_deprecation_legacy() -> None:
    with _isolated_v1_env() as client:
        # Reporte válido de error frontend
        r_ok = client.post(
            "/api/v1/errors/client",
            json={
                "codigo": "ERR_FRONTEND_RENDER",
                "mensaje": "TypeError: Cannot read properties of undefined",
                "stack": "at PickTable.tsx:42",
                "endpoint_o_vista": "/dashboard",
                "ruta": "/dashboard",
                "build_hash": "abc1234",
            },
            headers={"User-Agent": "Mozilla/5.0 TestBrowser"},
        )
        assert r_ok.status_code == 202, r_ok.text
        res = r_ok.json()
        assert res["accepted"] is True
        assert res["id"] is not None
        assert res["request_id"].startswith("req_")

        with H._conn() as c:
            row = c.execute(
                "SELECT origen, codigo, endpoint_o_vista, contexto_json FROM errores_sistema WHERE id=?",
                (int(res["id"]),),
            ).fetchone()
            assert row is not None
            assert row["origen"] == "frontend"
            ctx = json.loads(row["contexto_json"])
            assert ctx["ruta"] == "/dashboard"
            assert ctx["build_hash"] == "abc1234"
            assert "TestBrowser" in ctx["user_agent_resumido"]
            assert ctx["request_id"] == res["request_id"]

        # Ruido de extensión de navegador debe filtrarse
        r_ext = client.post(
            "/api/v1/errors/client",
            json={
                "mensaje": "Cannot access 'M_ID' before initialization",
                "stack": "at chrome-extension://abcdef/content.js:1:1",
            },
        )
        assert r_ext.status_code == 202
        assert r_ext.json()["filtered"] is True

        # Cabeceras Deprecation en legacy /api/health vs ausencia en /api/v1/health (§20)
        r_leg = client.get("/api/health")
        assert r_leg.status_code == 200
        assert r_leg.headers.get("deprecation") == "true"
        assert r_leg.headers.get("sunset")
        assert '/api/v1/health' in (r_leg.headers.get("link") or "")
        assert (r_leg.headers.get("x-request-id") or "").startswith("req_")

        r_v1 = client.get("/api/v1/health")
        assert r_v1.status_code == 200
        assert "deprecation" not in r_v1.headers
        assert (r_v1.headers.get("x-request-id") or "").startswith("req_")
