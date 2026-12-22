"""Suite de pruebas V15: Tickets Libres (sin banca ni cap 5%), Multi-fecha y Seguimiento Automático Pata por Pata."""
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import auth_service as AUTH
import billing_admin_service as BILL
import historial as H
import server as S

HTML_PATH = ROOT / "static" / "index.html"


def _fixture_dia(fecha: str, gid: str, partido: str, home: str, away: str, liga: str = "eng.1") -> dict:
    return {
        "res": {
            "fecha": fecha,
            "partidos": [{
                "g": {
                    "id": gid, "liga": liga, "liga_nombre": "Premier League",
                    "hora": "15:00", "inicio_iso": f"{fecha}T19:00:00Z",
                    "partido": partido, "estado": "Scheduled",
                    "home": {"id": f"h{gid}", "nombre": home},
                    "away": {"id": f"a{gid}", "nombre": away},
                },
                "sh": {"pj": 12, "gf_pg": 2.0, "gc_pg": 0.9},
                "sa": {"pj": 12, "gf_pg": 1.3, "gc_pg": 1.2},
                "proy": {"cal_h": 1.85, "cal_a": 1.05, "total": 2.90},
                "sel": [
                    {
                        "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
                        "probabilidad_final": 0.60, "prob": 0.60,
                        "mejor_cuota_ejecutable": 1.90, "cuota": 1.90,
                        "bookmaker_ejecutable": "bet365", "fuente_cuota": "oddsapi",
                        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                        "cuota_fresca": True, "cuota_est": False, "ev_real": 0.14,
                        "autorizado_operativamente": True, "stake_aprobado": 2.5, "estado": "LUZ VERDE",
                    },
                    {
                        "tipo": "Doble Oportunidad", "seleccion": f"{home} o Empate (1X)", "linea_alt": None,
                        "probabilidad_final": 0.74, "prob": 0.74,
                        "mejor_cuota_ejecutable": 1.40, "cuota": 1.40,
                        "bookmaker_ejecutable": "bet365", "fuente_cuota": "oddsapi",
                        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                        "cuota_fresca": True, "cuota_est": False, "ev_real": 0.036,
                        "autorizado_operativamente": True, "stake_aprobado": 2.0, "estado": "LUZ VERDE",
                    },
                ],
            }],
        },
        "path": "", "hora": "12:00 PM", "bankroll": 100.0,
    }


def _crear_usuario_activo(email: str) -> tuple[TestClient, dict]:
    H.migrar_esquema(H.DB)
    try:
        adm = AUTH.registrar_usuario(email="adm_v15@parley.local", nombre="Admin V15", password="Password123", role="admin", status="ACTIVE")
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email='adm_v15@parley.local'").fetchone()
            adm = AUTH.obtener_usuario_completo(int(r["id"]))
    # Registro sin enviar campo bankroll (como la UI limpia V15)
    raw_c = TestClient(S.app)
    r_reg = raw_c.post("/api/auth/register", json={
        "nombre": "Usuario Libre",
        "email": email,
        "password": "Password123",
        "plan_solicitado": "vip",
    })
    assert r_reg.status_code == 200, f"Registro sin bankroll falló: {r_reg.text}"
    uid = int(r_reg.json()["user"]["id"])
    BILL.aprobar_o_renovar_usuario(int(adm["id"]), uid, plan_code="vip", dias=30)
    usr = AUTH.obtener_usuario_completo(uid)
    tok = AUTH.crear_access_token(usr)
    return TestClient(S.app, headers={"Authorization": f"Bearer {tok}"}), usr


def test_01_ticket_libre_sin_monto_y_con_monto_libre_sin_cap():
    """Permite guardar tickets sin monto (solo seguimiento) o con cualquier monto libre sin cap 5%, manteniendo máx 1 pick por partido."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "v15_free.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            f1 = "2026-12-21"
            S.CACHE[f1] = _fixture_dia(f1, "9101", "ARS vs CHE", "Arsenal", "Chelsea")
            S._correr = lambda f, bankroll=None: S.CACHE[str(f)]

            client, _ = _crear_usuario_activo("libre1@parley.local")

            # 1. Guardar sin monto (stake omitido -> solo seguimiento)
            r_seg = client.post("/api/tickets", json={
                "fecha": f1,
                "notas": "Seguimiento Premier",
                "patas": [{"fecha": f1, "partido": "ARS vs CHE", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles"}],
            })
            assert r_seg.status_code == 200, r_seg.text
            b_seg = r_seg.json()
            assert b_seg["ok"] is True and b_seg["solo_seguimiento"] is True and b_seg["stake"] == 0.0
            assert b_seg["tipo"] == "SIMPLE" and abs(b_seg["cuota_total"] - 1.90) < 1e-4

            # 2. Guardar con monto libre de $500 (100x el viejo tope del 5%) -> permitido sin bloqueo
            r_big = client.post("/api/tickets", json={
                "fecha": f1,
                "stake": 500.0,
                "notas": "Monto libre alto",
                "patas": [{"fecha": f1, "partido": "ARS vs CHE", "mercado": "Doble Oportunidad", "seleccion": "Arsenal o Empate (1X)"}],
            })
            assert r_big.status_code == 200, r_big.text
            assert r_big.json()["stake"] == 500.0 and r_big.json()["solo_seguimiento"] is False

            # 3. Monto negativo rechazado
            r_neg = client.post("/api/tickets", json={
                "fecha": f1,
                "stake": -10,
                "patas": [{"fecha": f1, "partido": "ARS vs CHE", "mercado": "Total OVER 2.5"}],
            })
            assert r_neg.status_code == 400

            # 4. Opción B: máximo 1 selección por partido en el mismo ticket
            r_dup = client.post("/api/tickets", json={
                "fecha": f1,
                "patas": [
                    {"fecha": f1, "partido": "ARS vs CHE", "mercado": "Total OVER 2.5"},
                    {"fecha": f1, "partido": "ARS vs CHE", "mercado": "Doble Oportunidad"},
                ],
            })
            assert r_dup.status_code == 400 and "1 selección por partido" in r_dup.text
        finally:
            H.DB, H.BACKUPS, S._correr = orig_db, orig_bkp, orig_correr
            S.CACHE.clear()


def test_02_ticket_multifecha_y_liquidacion_parcial_y_final_con_marcador():
    """Combina partidos de 2 fechas distintas, persiste avance parcial (1/2) + marcador y liquida GANADA aun con stake=0."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "v15_multi.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            f1, f2 = "2026-12-21", "2026-12-22"
            S.CACHE[f1] = _fixture_dia(f1, "9101", "ARS vs CHE", "Arsenal", "Chelsea")
            S.CACHE[f2] = _fixture_dia(f2, "9102", "RMA vs BAR", "Real Madrid", "Barcelona", liga="esp.1")
            S._correr = lambda f, bankroll=None: S.CACHE[str(f)]

            client, usr = _crear_usuario_activo("multi@parley.local")
            patas_req = [
                {"fecha": f1, "partido": "ARS vs CHE", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles"},
                {"fecha": f2, "partido": "RMA vs BAR", "mercado": "Doble Oportunidad", "seleccion": "Real Madrid o Empate (1X)"},
            ]

            # Evaluar multi-fecha sin monto
            r_ev = client.post("/api/tickets/evaluar", json={"fecha": f1, "stake": "", "patas": patas_req})
            assert r_ev.status_code == 200
            ev = r_ev.json()
            assert ev["valido"] is True and ev["solo_seguimiento"] is True and ev["modo_libre"] is True
            assert abs(ev["cuota_total"] - round(1.90 * 1.40, 2)) < 1e-4

            # Guardar ticket multi-fecha en modo solo seguimiento
            r_tk = client.post("/api/tickets", json={"fecha": f1, "notas": "Parley 2 días", "patas": patas_req})
            assert r_tk.status_code == 200, r_tk.text
            tid = int(r_tk.json()["id"])

            # Avance parcial: termina partido 1 (2-1 -> Over 2.5 GANADA), partido 2 sigue pendiente
            H.liquidar_tickets_pendientes({"9101": {"completed": True, "marcador": (2, 1)}})
            tks1 = H.listar_tickets(user_id=int(usr["id"]))
            tk1 = next(t for t in tks1["tickets"] if t["id"] == tid)
            assert tk1["resultado"] == "PENDIENTE"
            pe1 = tk1.get("piernas_estado") or []
            assert len(pe1) == 2
            assert pe1[0]["estado_liquidacion"] == "GANADA" and pe1[0]["marcador"] == "2-1"
            assert pe1[1]["estado_liquidacion"] == "PENDIENTE"

            # Final: termina partido 2 (3-0 -> 1X GANADA) -> ticket completo GANADA incluso con stake=0
            H.liquidar_tickets_pendientes({"9102": {"completed": True, "marcador": (3, 0)}})
            tks2 = H.listar_tickets(user_id=int(usr["id"]))
            tk2 = next(t for t in tks2["tickets"] if t["id"] == tid)
            assert tk2["resultado"] == "GANADA", f"Esperado GANADA con stake=0, obtenido: {tk2['resultado']}"
            pe2 = tk2.get("piernas_estado") or []
            assert pe2[0]["marcador"] == "2-1" and pe2[1]["marcador"] == "3-0"
            assert pe2[1]["estado_liquidacion"] == "GANADA"
            assert tks2["tasa_acierto"] == 1.0 and tks2["con_monto"] == 0
        finally:
            H.DB, H.BACKUPS, S._correr = orig_db, orig_bkp, orig_correr
            S.CACHE.clear()


def test_03_ui_limpia_sin_banca_y_seguimiento_tickets():
    """Confirma que la UI eliminó banca/cap 5% de Mi Boleta, Registro y Mi Cuenta y agregó seguimiento visual."""
    html = HTML_PATH.read_text(encoding="utf-8")
    for prohibido in ("Banca canónica (solo lectura)", "Riesgo y Banca", "Disp. hoy:", "in-reg-banca", "inp-mi-banca"):
        assert prohibido not in html, f"Texto de banca aún presente en UI: {prohibido}"
    for requerido in ("Modo seguimiento", "Solo seguimiento", "Progreso del ticket", "fpl_boleta_draft_v1", "HIST_TK_FILTRO"):
        assert requerido in html, f"Falta funcionalidad V15 en UI: {requerido}"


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
    print(f"\nRESULTADO V15 TICKETS LIBRES: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
