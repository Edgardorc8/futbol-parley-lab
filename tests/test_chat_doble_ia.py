"""Pruebas automatizadas del Chatbox Interactivo Doble IA (validación de boleta, anti-alucinación, cuotas y aislamiento)."""
import datetime as dt
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import agente_ia as AI
import auth_service as AUTH
import billing_admin_service as BILL
import historial as H
import server as S


def _cliente(usr: dict) -> TestClient:
    return TestClient(S.app, headers={"Authorization": f"Bearer {AUTH.crear_access_token(usr)}"})


def _mock_jornada_chat(fecha: dt.date) -> dict:
    def _part(gid: str, liga: str, liga_nom: str, partido: str, hn: str, an: str):
        return {
            "g": {
                "id": gid, "liga": liga, "liga_nombre": liga_nom, "hora": "04:00 PM",
                "inicio_iso": "2099-12-21T20:00:00Z", "partido": partido, "estado": "Scheduled",
                "home": {"id": f"h{gid}", "abbr": partido.split(" vs ")[0], "nombre": hn, "logo": ""},
                "away": {"id": f"a{gid}", "abbr": partido.split(" vs ")[1], "nombre": an, "logo": ""},
                "dk": {"total": 2.5, "ml_home": 1.85, "ml_draw": 3.60, "ml_away": 4.20},
            },
            "sh": {"pj": 12, "gf_pg": 2.1, "gc_pg": 0.9},
            "sa": {"pj": 12, "gf_pg": 1.5, "gc_pg": 1.3},
            "proy": {"cal_h": 1.9, "cal_a": 1.1, "total": 3.0},
            "dias_h": 5, "dias_a": 5,
            "sel": [
                {
                    "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
                    "prob_modelo_esc1": 0.64, "prob_modelo_esc2": 0.62, "prob_modelo_conservadora": 0.62,
                    "prob_mercado_novig": 0.53, "probabilidad_final": 0.61, "prob": 0.61,
                    "cuota_referencia": 1.88, "mejor_cuota_ejecutable": 1.92, "cuota": 1.92,
                    "bookmaker_referencia": "pinnacle", "bookmaker_ejecutable": "bet365",
                    "ev_real": 0.1712, "ev_ajustado": 0.14, "autorizado": True, "motivo_rechazo": None,
                    "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                    "cuota_fresca": True, "cuota_obsoleta": False, "mercado_completo": True,
                    "event_id_cuota": f"ev_{gid}", "fuente_cuota": "oddsapi",
                    "autorizado_operativamente": True, "motivos_bloqueo": [],
                    "kelly_completo": 0.15, "kelly_fraccionado": 0.0375,
                    "stake_teorico": 3.75, "stake_aprobado": 3.75, "porcentaje_banca": 3.75,
                    "metodo_kelly": "kelly_binario_25pct", "estado": "LUZ VERDE", "cuota_est": False, "w_mod": 0.55,
                }
            ],
        }

    return {
        "fecha": str(fecha),
        "partidos": [
            _part("501", "eng.1", "Premier League", "ARS vs CHE", "Arsenal", "Chelsea"),
            _part("502", "esp.1", "LaLiga", "RMA vs BAR", "Real Madrid", "Barcelona"),
            _part("503", "uefa.champions", "Champions League", "PSG vs MCI", "PSG", "Man City"),
        ],
        "top_parley": [], "menu_apuestas": {}, "ingesta_meta": {},
    }


def test_chatbox_doble_ia_validacion_cuotas_y_aislamiento():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        orig_det, orig_cad, orig_llamar, orig_aud = (
            AI.detectar_proveedores_disponibles,
            AI._resolver_cadenas_router,
            AI._llamar_router_json,
            AI._ejecutar_auditor_esceptico,
        )
        try:
            H.DB = Path(tmp) / "chat.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            H.migrar_esquema(H.DB)

            f_test = dt.date(2026, 12, 21)
            S.CACHE[str(f_test)] = {"res": _mock_jornada_chat(f_test), "path": "", "hora": "04:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=100.0: S.CACHE[str(f_test)]

            # Mock determinista de Doble IA (Analista + Auditor Escéptico)
            prompts_recibidos: list[str] = []
            AI.detectar_proveedores_disponibles = lambda check_local=True: {"activos": ["gemini", "groq"]}
            AI._resolver_cadenas_router = lambda modo, est: (["gemini"], ["groq"])

            def _mock_llm(prompt, *, cadena, rol="analista", temperatura=0.22, **kw):
                prompts_recibidos.append(prompt)
                return (
                    {
                        "respuesta": "Analicé tu boleta con el modelo matemático: Arsenal vs Chelsea Más de 2.5 es sólida; evita IDs inventados.",
                        "veredicto_boleta": "APROBADO",
                        "evaluacion_patas": [
                            {
                                "partido": "ARS vs CHE",
                                "mercado": "Total OVER 2.5",
                                "seleccion": "Over 2.5 Goles",
                                "veredicto": "APROBADO",
                                "motivo": "61% de probabilidad del modelo y cuota directa @1.92.",
                                "reemplazo_id": None,
                            }
                        ],
                        # Incluye 2 IDs reales + 1 ID inventado ("M999") para probar filtro anti-alucinación
                        "picks_ids": ["M1", "M2", "M999"],
                        "combinada_ids": ["M1", "M2", "M999"],
                        "nota_combinada": "Combinada de 2 partidos distintos.",
                    },
                    "gemini-mock",
                    "gemini",
                )

            def _mock_auditor(*, dossier, candidatos_auditar, combinada_ia, cadena_auditor, prov_analista, modelo_analista):
                verds = {}
                for c in candidatos_auditar:
                    verds[c["id"]] = {"veredicto": "CONSENSO_DOBLE_IA", "nota": "Respaldado por estadística real"}
                verds["_COMBINADA"] = {"veredicto": "CONSENSO_DOBLE_IA", "nota": "Sin correlación entre partidos"}
                return verds, "groq:llama-mock", "DOBLE_IA_INDEPENDIENTE"

            AI._llamar_router_json = _mock_llm
            AI._ejecutar_auditor_esceptico = _mock_auditor

            adm = AUTH.registrar_usuario(email="adm@c.test", nombre="Admin", password="Password123", role="admin", status="ACTIVE")
            u1 = AUTH.registrar_usuario(email="u1@c.test", nombre="User1", password="Password123", plan_solicitado="basico")
            u2 = AUTH.registrar_usuario(email="u2@c.test", nombre="User2", password="Password123", plan_solicitado="basico")
            BILL.aprobar_o_renovar_usuario(adm["id"], u1["id"], plan_code="basico", dias=30)
            BILL.aprobar_o_renovar_usuario(adm["id"], u2["id"], plan_code="basico", dias=30)
            # Reducir límite de básico a 2 chats/mes para verificar 429 deterministamente
            BILL.actualizar_plan_admin(adm["id"], "basico", ai_monthly_limit=2)

            u1 = AUTH.obtener_usuario_completo(u1["id"])
            u2 = AUTH.obtener_usuario_completo(u2["id"])
            c1, c2 = _cliente(u1), _cliente(u2)

            # 1. Validar boleta con Doble IA
            r1 = c1.post("/api/chat/validar_boleta", json={
                "fecha": str(f_test),
                "boleta_actual": [{"partido": "ARS vs CHE", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "cuota": 1.92}],
            })
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["ok"] is True
            assert d1["validacion_boleta"]["veredicto"] == "APROBADO"
            assert d1["auditoria_doble_ia"]["activo"] is True
            assert d1["auditoria_doble_ia"]["tipo"] == "DOBLE_IA_INDEPENDIENTE"
            # Anti-alucinación: M999 fue descartado
            assert all(p["id"] != "M999" for p in d1["picks"])
            assert len(d1["picks"]) >= 1
            # Aislamiento por plan: el prompt enviado al LLM para el usuario BÁSICO NO contiene Champions (PSG vs MCI)
            assert "PSG vs MCI" not in prompts_recibidos[-1]
            assert "ARS vs CHE" in prompts_recibidos[-1]
            # Cuota descontada (2 -> 1 restante)
            assert d1["quota"]["usado_mes"] == 1 and d1["quota"]["restantes"] == 1
            sid1 = d1["session_id"]

            # 2. Aislamiento multi-tenant: User2 recibe 404 al intentar leer sesión de User1
            r_iso = c2.get(f"/api/chat/sessions/{sid1}/messages")
            assert r_iso.status_code == 404
            r_own = c1.get(f"/api/chat/sessions/{sid1}/messages")
            assert r_own.status_code == 200 and len(r_own.json()["messages"]) == 2

            # 3. Segunda consulta agota cuota (1 -> 0); tercera devuelve HTTP 429
            r2 = c1.post("/api/chat/preguntar", json={"fecha": str(f_test), "session_id": sid1, "mensaje": "Dame el pick más seguro"})
            assert r2.status_code == 200 and r2.json()["quota"]["restantes"] == 0
            r3 = c1.post("/api/chat/preguntar", json={"fecha": str(f_test), "session_id": sid1, "mensaje": "Otra consulta"})
            assert r3.status_code == 429
        finally:
            H.DB, H.BACKUPS, S._correr = orig_db, orig_bkp, orig_correr
            AI.detectar_proveedores_disponibles = orig_det
            AI._resolver_cadenas_router = orig_cad
            AI._llamar_router_json = orig_llamar
            AI._ejecutar_auditor_esceptico = orig_aud
            S.CACHE.clear()


if __name__ == "__main__":
    test_chatbox_doble_ia_validacion_cuotas_y_aislamiento()
    print("  [PASS] test_chatbox_doble_ia_validacion_cuotas_y_aislamiento")
    print("\nRESULTADO CHATBOX DOBLE IA: 1/1 PASS, 0 FAIL")
