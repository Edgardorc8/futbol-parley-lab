"""Suite de pruebas V16: Fix liquidación Bzzoiro notstarted, auto-recuperación, respaldo congelado y Perfil IA por Usuario."""
import json
import re
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import agente_ia as AI
import auth_service as AUTH
import billing_admin_service as BILL
import gestion_riesgo as GR
import historial as H
import server as S

HTML_PATH = ROOT / "static" / "index.html"


def _fixture_jornada_v16(fecha: str) -> dict:
    return {
        "res": {
            "fecha": fecha,
            "partidos": [{
                "g": {
                    "id": "215607", "liga": "por.1", "liga_nombre": "Liga Portugal",
                    "hora": "02:45 PM", "inicio_iso": f"{fecha}T18:45:00Z",
                    "partido": "BRA vs ACA", "estado": "Scheduled",
                    "home": {"id": "h1", "nombre": "Sporting Braga"},
                    "away": {"id": "a1", "nombre": "Académico Viseu FC"},
                },
                "sh": {"pj": 12, "gf_pg": 2.0, "gc_pg": 0.9},
                "sa": {"pj": 12, "gf_pg": 1.3, "gc_pg": 1.4},
                "proy": {"cal_h": 1.95, "cal_a": 1.05, "total": 3.00},
                "sel": [{
                    "tipo": "Total OVER 1.5", "seleccion": "Over 1.5 Goles", "linea_alt": 1.5,
                    "probabilidad_final": 0.78, "prob": 0.78,
                    "mejor_cuota_ejecutable": 1.25, "cuota": 1.25,
                    "bookmaker_ejecutable": "bet365", "fuente_cuota": "bzzoiro",
                    "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                    "cuota_fresca": True, "cuota_est": False, "ev_real": 0.05,
                    "autorizado_operativamente": True, "stake_aprobado": 2.0, "estado": "LUZ VERDE",
                }],
            }],
        },
        "path": "", "hora": "12:00 PM", "bankroll": 100.0,
    }


def _crear_cliente(email: str, *, role: str = "user") -> tuple[TestClient, dict]:
    H.migrar_esquema(H.DB)
    try:
        adm = AUTH.registrar_usuario(email="adm_v16@parley.local", nombre="Admin V16", password="Password123", role="admin", status="ACTIVE")
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email='adm_v16@parley.local'").fetchone()
            adm = AUTH.obtener_usuario_completo(int(r["id"]))
    usr = AUTH.registrar_usuario(email=email, nombre=email.split("@")[0], password="Password123", role=role, status="ACTIVE", plan_solicitado="vip")
    if role != "admin":
        BILL.aprobar_o_renovar_usuario(int(adm["id"]), int(usr["id"]), plan_code="vip", dias=30)
    usr = AUTH.obtener_usuario_completo(int(usr["id"]))
    tok = AUTH.crear_access_token(usr)
    return TestClient(S.app, headers={"Authorization": f"Bearer {tok}"}), usr


def test_01_bzzoiro_notstarted_nunca_marca_revision_manual():
    """Los estados pre-partido/en vivo de Bzzoiro y ESPN siempre devuelven PENDIENTE, nunca REVISION_MANUAL."""
    for st in ("notstarted", "not_started", "not started", "ns", "upcoming", "inprogress", "1st_half", "2nd_half", "ht", "scheduled", "live"):
        r = GR.liquidar_mercado_asiatico(
            mercado="Total OVER 2.5",
            seleccion="Over 2.5 Goles",
            linea=2.5,
            marcador_final=None,
            cuota=1.80,
            stake=1.0,
            estado_evento=st,
        )
        assert r["estado_liquidacion"] == "PENDIENTE", f"Estado {st!r} devolvió {r['estado_liquidacion']}"

    for st_bad in ("postponed", "cancelled", "suspended", "abandoned"):
        r_bad = GR.liquidar_mercado_asiatico(
            mercado="Total OVER 2.5", seleccion="Over 2.5 Goles", linea=2.5,
            marcador_final=None, cuota=1.80, stake=1.0, estado_evento=st_bad,
        )
        assert r_bad["estado_liquidacion"] == "REVISION_MANUAL"


def test_02_autorecuperacion_revision_manual_y_respaldo_congelado():
    """Reproduce el caso real 2026-12-22: recupera REVISION_MANUAL sin marcador, usa predicciones_congeladas y empareja ESPN<->Bzzoiro."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "v16_rec.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)

            # 1. Insertar agente_pick en REVISION_MANUAL sin marcador (exacto al bug de 2026-12-22)
            with H._conn() as c:
                c.execute(
                    """INSERT INTO agente_picks
                       (fecha, game_id, liga, partido, mercado, seleccion, linea, cuota, probabilidad,
                        rol, perfil, home_nombre, away_nombre, resultado, marcador, beneficio_u, created_at)
                       VALUES ('2026-12-22','215607','por.1','BRA vs ACA','Total OVER 1.5','Over 1.5 Goles',1.5,1.20,0.76,
                               'TOP_PICK','seguro','Sporting Braga','Académico Viseu FC','REVISION_MANUAL','',0.0,'2026-12-22T00:24:04+00:00')"""
                )
            n_rec = H.liquidar_agente_picks_pendientes({
                "215607": {"completed": True, "estado_texto": "completed", "marcador": (3, 2), "home_nombre": "Sporting Braga", "away_nombre": "Académico Viseu FC"}
            })
            assert n_rec == 1
            with H._conn() as c:
                row = c.execute("SELECT resultado, marcador FROM agente_picks WHERE game_id='215607'").fetchone()
                assert row["resultado"] == "GANADA" and row["marcador"] == "3-2"

            # 2. Respaldo Prioridad 2 (predicciones_congeladas) cuando no existe en agente_picks ni picks
            H.congelar_prediccion_partido(
                "2026-12-22",
                "215608",
                {
                    "liga": "por.1",
                    "partido": "SCP vs EST",
                    "inicio_iso": "2026-12-22T20:45:00Z",
                    "pick_duro": {
                        "disponible": True,
                        "mercado": "Total OVER 2.5",
                        "seleccion": "Over 2.5 Goles",
                        "linea": 2.5,
                        "cuota_ejecutable": 1.33,
                        "probabilidad": 0.65,
                        "razon": "Pick congelado T-30m",
                    },
                },
            )
            # 3. Respaldo Prioridad 3 (cross-ID ESPN 401885999 en picks vs Bzzoiro 215609 en cards)
            with H._conn() as c:
                c.execute(
                    """INSERT INTO picks
                       (fecha, game_id, liga, partido, hora, mercado, mercado_canonico, seleccion, cuota, prob_real,
                        home_nombre, away_nombre, estado, resultado, marcador)
                       VALUES ('2026-12-22','401885999','por.1','POR vs BEN','16:00','1X2','1X2','FC Porto',0.0,0.68,
                               'FC Porto','Benfica','BLOQUEADO_SIN_CUOTA_REAL','GANADA','2-0 (2)')"""
                )

            cards = [
                {"game_id": "215607", "completado": True, "marcador_home": 3, "marcador_away": 2, "home": {"nombre": "Sporting Braga"}, "away": {"nombre": "Académico Viseu FC"}},
                {"game_id": "215608", "completado": True, "marcador_home": 3, "marcador_away": 1, "home": {"nombre": "Sporting CP"}, "away": {"nombre": "Estoril"}},
                {"game_id": "215609", "completado": True, "marcador_home": 2, "marcador_away": 0, "home": {"nombre": "FC Porto"}, "away": {"nombre": "Benfica"}},
            ]
            liq_map = H.obtener_picks_liquidados_partidos("2026-12-22", cards=cards)
            assert liq_map["215607"]["resultado"] == "GANADA" and liq_map["215607"]["origen"] == "agente"
            assert liq_map["215608"]["resultado"] == "GANADA" and liq_map["215608"]["origen"] == "congelado"
            assert liq_map["215609"]["resultado"] == "GANADA" and liq_map["215609"]["origen"] == "modelo"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_03_perfil_adaptativo_ia_umbral_3_y_aislamiento_usuarios():
    """Perfil IA se activa exactamente con >=3 tickets liquidados, aísla usuarios y no muta caché global."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "v16_prof.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)

            # Usuario 10: 2 tickets liquidados -> aún inactivo (<3)
            for idx in range(2):
                H.guardar_ticket({
                    "fecha": "2026-12-20", "modo_libre": True, "stake": 0.0,
                    "cuota_total": 1.75, "prob_conjunta": 0.62, "resultado": "GANADA",
                    "patas": [{"fecha": "2026-12-20", "liga": "eng.1", "liga_nombre": "Premier League", "partido": f"A{idx} vs B{idx}", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5", "cuota": 1.75, "estado_liquidacion": "GANADA"}],
                }, user_id=10)
            p2 = H.obtener_perfil_usuario_ia(10)
            assert p2["liquidados"] == 2 and p2["activo_ia"] is False

            # Tercer y cuarto ticket liquidados (2 ganadas en Goles, 2 perdidas en 1X2) -> activo_ia == True!
            for idx in range(2):
                H.guardar_ticket({
                    "fecha": "2026-12-21", "modo_libre": True, "stake": 0.0,
                    "cuota_total": 2.40, "prob_conjunta": 0.45, "resultado": "PERDIDA",
                    "patas": [{"fecha": "2026-12-21", "liga": "esp.1", "liga_nombre": "LaLiga", "partido": f"C{idx} vs D{idx}", "mercado": "1X2", "seleccion": "Visitante", "cuota": 2.40, "estado_liquidacion": "PERDIDA"}],
                }, user_id=10)
            p4 = H.obtener_perfil_usuario_ia(10)
            assert p4["liquidados"] == 4 and p4["activo_ia"] is True
            assert p4["tasa_acierto"] == 0.5
            assert any(m["mercado"] == "Goles Más/Menos" for m in p4["mercados_fuertes"])
            assert any(m["mercado"] == "1X2" for m in p4["mercados_debiles"])
            assert p4["resumen_prompt"]

            # Usuario 20 (sin tickets) -> completamente aislado
            p_other = H.obtener_perfil_usuario_ia(20)
            assert p_other["total_tickets"] == 0 and p_other["activo_ia"] is False

            # Personalización de respuesta Agente IA sin mutar caché global
            global_res = {
                "ok": True,
                "picks_oficiales": [
                    {"partido": "P1 vs P2", "mercado": "1X2", "seleccion": "Visitante", "cuota": 2.30, "probabilidad": 0.56},
                    {"partido": "P3 vs P4", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5", "cuota": 1.75, "probabilidad": 0.60},
                ],
            }
            pers = AI.personalizar_picks_agente_para_usuario(global_res, p4)
            assert "recomendacion_personal" not in global_res  # Caché global inmutable
            assert pers["adaptado_usuario"] is True
            assert pers["recomendacion_personal"]["picks_afines"][0]["mercado"] == "Total OVER 2.5"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_04_mi_ticket_del_dia_y_perfil_en_api_y_chat():
    """/api/centro_pronosticos devuelve mis_tickets_dia aislado por usuario y el Chat IA inyecta PERFIL_PERSONAL_USUARIO."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        orig_router = AI._llamar_router_json
        orig_provs = AI.detectar_proveedores_disponibles
        try:
            H.DB = Path(tmp) / "v16_api.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            f_str = "2099-12-22"
            S.CACHE[f_str] = _fixture_jornada_v16(f_str)
            S._correr = lambda f, bankroll=None: S.CACHE[f_str]

            c_a, u_a = _crear_cliente("ua_v16@parley.local")
            c_b, u_b = _crear_cliente("ub_v16@parley.local")

            # Usuario A guarda 1 ticket hoy + 3 liquidados previos -> activo_ia=True
            r_tk = c_a.post("/api/tickets", json={
                "fecha": f_str, "notas": "Mi ticket Portugal",
                "patas": [{"fecha": f_str, "partido": "BRA vs ACA", "mercado": "Total OVER 1.5", "seleccion": "Over 1.5 Goles"}],
            })
            assert r_tk.status_code == 200
            for idx in range(3):
                H.guardar_ticket({
                    "fecha": "2026-12-19", "modo_libre": True, "stake": 0.0,
                    "cuota_total": 1.65, "prob_conjunta": 0.66, "resultado": "GANADA",
                    "patas": [{"fecha": "2026-12-19", "liga": "por.1", "liga_nombre": "Liga Portugal", "partido": f"X{idx} vs Y{idx}", "mercado": "Total OVER 1.5", "seleccion": "Over 1.5", "cuota": 1.65, "estado_liquidacion": "GANADA"}],
                }, user_id=int(u_a["id"]))

            cp_a = c_a.get(f"/api/centro_pronosticos?fecha={f_str}").json()
            cp_b = c_b.get(f"/api/centro_pronosticos?fecha={f_str}").json()
            assert len(cp_a["mis_tickets_dia"]) == 1 and cp_a["mis_tickets_dia"][0]["notas"] == "Mi ticket Portugal"
            assert cp_a["perfil_usuario_ia"]["activo_ia"] is True
            assert len(cp_b["mis_tickets_dia"]) == 0
            assert cp_b["perfil_usuario_ia"]["activo_ia"] is False

            # Verificar GET /api/user/perfil_ia
            assert c_a.get("/api/user/perfil_ia").json()["perfil"]["activo_ia"] is True
            assert c_b.get("/api/user/perfil_ia").json()["perfil"]["activo_ia"] is False

            # Verificar que Chat IA inyecta PERFIL_PERSONAL_USUARIO en el prompt del usuario A
            captured_prompts = []

            def _fake_router(prompt, **kwargs):
                captured_prompts.append(prompt)
                return {"respuesta": "Recomendación adaptada a tus goles.", "picks_ids": ["M1"], "combinada_ids": [], "veredicto_boleta": None, "evaluacion_patas": []}, "mock-m", "gemini"

            AI.detectar_proveedores_disponibles = lambda check_local=False: {"activos": ["gemini"], "nube": ["gemini"], "locales": [], "detalle": {}}
            AI._llamar_router_json = _fake_router

            r_chat = c_a.post("/api/chat/preguntar", json={"fecha": f_str, "mensaje": "Qué pick seguro me recomiendas hoy?"})
            assert r_chat.status_code == 200, r_chat.text
            assert r_chat.json()["adaptado_usuario"] is True
            assert captured_prompts and "Goles Más/Menos" in captured_prompts[0]
        finally:
            H.DB, H.BACKUPS, S._correr = orig_db, orig_bkp, orig_correr
            AI._llamar_router_json = orig_router
            AI.detectar_proveedores_disponibles = orig_provs
            S.CACHE.clear()


def test_05_ui_mi_ticket_del_dia_y_etiqueta_adaptacion():
    """Verifica UI limpia con Mi Ticket del Día condicional, título 'Chat Analista', sin exponer 'Adaptado a tu historial' y sintaxis JS válida."""
    html = HTML_PATH.read_text(encoding="utf-8")
    for txt in ("renderBloqueMiTicketDelDia", "Mi Ticket del Día", "Chat Analista", "mis_tickets_dia"):
        assert txt in html, f"Falta en UI: {txt}"
    assert "Adaptado a tu historial" not in html, "La adaptación al usuario debe ser silenciosa en backend y no mostrarse en UI"
    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.S | re.I)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "v16_js.js"
        p.write_text(scripts[0], encoding="utf-8")
        r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, f"Error de sintaxis JS:\n{r.stderr}"


if __name__ == "__main__":
    pruebas = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    ok, fail = 0, 0
    for fn in pruebas:
        try:
            fn()
            print(f"  [PASS] {fn.__name__}")
            ok += 1
        except Exception as e:
            print(f"  [FAIL] {fn.__name__}: {e}")
            traceback.print_exc()
            fail += 1
    print(f"\nRESULTADO V16 LIQUIDACION Y PERFIL IA: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
