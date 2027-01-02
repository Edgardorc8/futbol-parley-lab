"""Suite de salvaguardas QA y anti-regresión V14 (BUG-01..BUG-04).
Verifica:
  1. BUG-01: renderPrediccionesTabla() en Node.js real con 0 partidos (sin ReferenceError BUSQ) + separación render/red en cargarTodo().
  2. BUG-04 + higiene estática: node --check, 0 variables BUSQ indefinidas, todas las clases alert-* definidas en <style> y handlers inline válidos.
  3. BUG-02: POST /api/agente/picks con asincrono=True responde <0.6s sin bloquear HTTP, completa por /api/agente/job/{job_id}, aísla usuarios y acota fallback OpenRouter.
  4. BUG-02 (ESPN): obtener_bajas_jornada() cortocircuita en <50ms sin HTTP cuando _ESPN_BLOCKED_UNTIL está activo.
  5. BUG-03: Reconexión SSE con backoff exponencial, manejo de agente_job_done y stream /api/sync/stream?once=true.
"""
import datetime as dt
import re
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import agente_ia as AI
import auth_service as AUTH
import billing_admin_service as BILL
import error_telemetry as ERR
import fuentes as F
import historial as H
import server as S

HTML_PATH = ROOT / "static" / "index.html"


def _auth_client_user(email: str, *, role: str = "user", plan: str = "vip") -> tuple[TestClient, dict]:
    H.migrar_esquema(H.DB)
    try:
        adm = AUTH.registrar_usuario(
            email="admin_v14_fixture@parley.local",
            nombre="Admin V14",
            password="TestPassword123",
            role="admin",
            status="ACTIVE",
        )
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email='admin_v14_fixture@parley.local'").fetchone()
            adm = AUTH.obtener_usuario_completo(int(r["id"]))
    try:
        usr = AUTH.registrar_usuario(
            email=email,
            nombre=email.split("@")[0],
            password="TestPassword123",
            role=role,
            status="ACTIVE",
            plan_solicitado=plan,
        )
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
            usr = AUTH.obtener_usuario_completo(int(r["id"]))
    if role != "admin":
        BILL.aprobar_o_renovar_usuario(int(adm["id"]), int(usr["id"]), plan_code=plan, dias=30)
    usr = AUTH.obtener_usuario_completo(int(usr["id"]))
    tok = AUTH.crear_access_token(usr)
    return TestClient(S.app, headers={"Authorization": f"Bearer {tok}"}), usr


def test_01_bug01_render_predicciones_vacio_sin_reference_error():
    """Reproduce aisladamente BUG-01 en Node.js real ejecutando renderPrediccionesTabla() con 0 partidos."""
    html = HTML_PATH.read_text(encoding="utf-8")
    m_fn = re.search(r"function\s+renderPrediccionesTabla\s*\([^)]*\)\s*\{", html)
    assert m_fn, "No se encontró function renderPrediccionesTabla en static/index.html"

    # Extraer el cuerpo completo de renderPrediccionesTabla respetando llaves
    start = m_fn.start()
    brace_i = html.index("{", m_fn.start())
    depth = 0
    end = brace_i
    in_str = None
    esc_ch = False
    for idx in range(brace_i, len(html)):
        ch = html[idx]
        if in_str:
            if esc_ch:
                esc_ch = False
            elif ch == "\\":
                esc_ch = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = idx + 1
                break
    fn_src = html[start:end]
    assert len(fn_src) > 200

    harness = f"""
"use strict";
let _domHtml = "";
const _fakeEl = {{
  get innerHTML() {{ return _domHtml; }},
  set innerHTML(v) {{ _domHtml = String(v); }},
}};
const $ = () => _fakeEl;
const esc = (s) => String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
let CENTRO = {{ partidos_cards: [] }};
let LIGA_FILTRO = "TODAS";
let BUSQ_TXT = "";
let MKT_TAB = "1x2";
function _filtrarCards() {{ return CENTRO?.partidos_cards || []; }}
function ligaMeta(slug) {{ return {{ nombre: slug === "fra.1" ? "Ligue 1" : slug }}; }}
function getConsensoPartido() {{ return {{}}; }}
function fmtEs(s) {{ return String(s || ""); }}
function ti() {{ return ""; }}

{fn_src}

// Caso 1: fecha vacía sin filtro de liga ni búsqueda
renderPrediccionesTabla();
if (!_domHtml.includes("No hay partidos programados para esta fecha.")) {{
  throw new Error("Caso 1 inesperado: " + _domHtml);
}}

// Caso 2: búsqueda sin resultados
BUSQ_TXT = "equipo_inexistente_xyz";
renderPrediccionesTabla();
if (!_domHtml.includes("No se encontraron partidos que coincidan con tu búsqueda.")) {{
  throw new Error("Caso 2 inesperado: " + _domHtml);
}}

// Caso 3: liga sin partidos ese día
BUSQ_TXT = "";
LIGA_FILTRO = "fra.1";
renderPrediccionesTabla();
if (!_domHtml.includes("No hay partidos programados de Ligue 1 para esta fecha.")) {{
  throw new Error("Caso 3 inesperado: " + _domHtml);
}}
console.log("NODE_BUG01_OK");
"""
    with tempfile.TemporaryDirectory() as tmp:
        js_file = Path(tmp) / "test_bug01.js"
        js_file.write_text(harness, encoding="utf-8")
        proc = subprocess.run(["node", str(js_file)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"Fallo ejecutando renderPrediccionesTabla en Node:\n{proc.stderr}\n{proc.stdout}"
        assert "NODE_BUG01_OK" in proc.stdout


def test_02_higiene_estatica_js_css_y_alertas_bug04():
    """Guardrail estático: sintaxis JS (node --check), 0 BUSQ sueltas, aislamiento render/red y CSS de alertas válido."""
    html = HTML_PATH.read_text(encoding="utf-8")
    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.S | re.I)
    assert len(scripts) == 1
    js = scripts[0]

    # 1. Validación sintáctica real con node --check
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "app_check.js"
        p.write_text(js, encoding="utf-8")
        res = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, timeout=15)
        assert res.returncode == 0, f"Error de sintaxis JS:\n{res.stderr}"

    # 2. Cero referencias a identificador inexistente BUSQ (debe ser BUSQ_TXT)
    assert re.search(r"\bBUSQ\b", js) is None, "Reapareció el identificador indefinido BUSQ en static/index.html"

    # 3. Separación de errores de render respecto a errores de red en cargarTodo()
    assert "Error renderizando vista:" in js, "cargarTodo() debe aislar errores de renderizado de errores de servidor"

    # 4. Higiene CSS de alertas (BUG-04): todas las clases usadas en alert/mostrarBanner deben existir en <style>
    styles = "\n".join(re.findall(r"<style(?:\s[^>]*)?>(.*?)</style>", html, flags=re.S | re.I))
    defined_alert_cls = set(re.findall(r"\.(alert(?:-[a-z0-9_-]+)?)\b", styles))
    assert {"alert", "alert-ok", "alert-warn", "alert-err"}.issubset(defined_alert_cls)

    # Cero clases rotas conocidas
    for rota in ("alert-bad", 'alert warn"', 'alert bad"', 'alert ok"', "alert warn'", "alert bad'", "alert ok'"):
        assert rota not in html, f"Clase CSS de alerta rota encontrada: {rota}"

    # Toda llamada mostrarBanner(..., "tipo") debe mapear a una clase alert-<tipo> definida en <style>
    for m in re.finditer(r'mostrarBanner\s*\([^,]+,\s*["\']([a-z0-9_-]+)["\']', js):
        cls_name = f"alert-{m.group(1)}"
        assert cls_name in defined_alert_cls, f"mostrarBanner usa clase inexistente .{cls_name}"

    # Todos los class="alert ..." estáticos o en template literals deben referenciar clases definidas
    for m in re.finditer(r'class=["\']alert\s+([a-z0-9_-]+)["\']', html):
        cls_token = m.group(1)
        assert cls_token in defined_alert_cls, f"class='alert {cls_token}' no existe en <style> (definidas: {defined_alert_cls})"


def test_03_bug02_agente_ia_asincrono_sin_bloqueo_y_aislamiento():
    """POST /api/agente/picks con asincrono=True responde <0.6s, completa en background y aísla trabajos por usuario."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        orig_correr = S._correr
        orig_gen = AI.generar_picks_agente
        orig_bajas = F.obtener_bajas_jornada
        try:
            H.DB = Path(tmp) / "v14_async_ag.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            with S._AGENTE_JOBS_LOCK:
                S._AGENTE_JOBS.clear()

            # Fixture mínima de jornada en caché
            fecha_str = "2026-11-24"
            S.CACHE[fecha_str] = {
                "res": {
                    "fecha": fecha_str,
                    "partidos": [{
                        "g": {
                            "id": "9910", "liga": "eng.1", "liga_nombre": "Premier League",
                            "hora": "15:00", "inicio_iso": "2099-11-24T19:00:00Z",
                            "partido": "ARS vs CHE", "estado": "Scheduled",
                            "home": {"id": "359", "nombre": "Arsenal"},
                            "away": {"id": "363", "nombre": "Chelsea"},
                        },
                        "sh": {"pj": 12, "gf_pg": 2.0, "gc_pg": 0.9},
                        "sa": {"pj": 12, "gf_pg": 1.4, "gc_pg": 1.2},
                        "proy": {"cal_h": 1.85, "cal_a": 1.05, "total": 2.90},
                        "sel": [{
                            "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
                            "probabilidad_final": 0.60, "prob": 0.60,
                            "mejor_cuota_ejecutable": 1.90, "cuota": 1.90,
                            "bookmaker_ejecutable": "bet365", "fuente_cuota": "oddsapi",
                            "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                            "cuota_fresca": True, "cuota_est": False, "ev_real": 0.14,
                            "autorizado_operativamente": True, "stake_aprobado": 2.5, "estado": "LUZ VERDE",
                        }],
                    }],
                },
                "path": "", "hora": "12:00 PM", "bankroll": 100.0,
            }
            S._correr = lambda f, bankroll=None: S.CACHE[fecha_str]
            F.obtener_bajas_jornada = lambda cards: {}

            def _mock_slow_ia(centro, hist_res, **kwargs):
                cb = kwargs.get("on_progress")
                if cb:
                    cb(2, "Analista trabajando...", "Mock lento", 45)
                time.sleep(1.1)
                return {
                    "ok": True,
                    "perfil": kwargs.get("perfil") or "seguro",
                    "modo": kwargs.get("modo") or "consenso",
                    "modelo_ia": "mock-analista",
                    "modelo_auditor": "mock-auditor",
                    "resumen_jornada": "Análisis asíncrono completado correctamente.",
                    "pick_estrella": {
                        "partido": "ARS vs CHE", "liga": "eng.1",
                        "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles",
                        "cuota": 1.90, "probabilidad": 0.60, "razon": "Pick validado en prueba V14",
                    },
                    "picks_oficiales": [{
                        "partido": "ARS vs CHE", "liga": "eng.1",
                        "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles",
                        "cuota": 1.90, "probabilidad": 0.60, "razon": "Pick validado en prueba V14",
                    }],
                    "selecciones": [],
                    "por_partido": {},
                    "por_mercado": {},
                    "alertas_trampa": [],
                }

            AI.generar_picks_agente = _mock_slow_ia

            c_a, _ = _auth_client_user("user_a_v14@parley.local", role="user", plan="vip")
            c_b, _ = _auth_client_user("user_b_v14@parley.local", role="user", plan="vip")

            t0 = time.perf_counter()
            r_post = c_a.post("/api/agente/picks", json={"fecha": fecha_str, "asincrono": True, "perfil": "seguro"})
            dt_post = time.perf_counter() - t0
            assert r_post.status_code == 200, f"Status inesperado: {r_post.status_code} {r_post.text}"
            body = r_post.json()
            assert body.get("ok") is True and body.get("en_progreso") is True
            jid = body.get("job_id")
            assert jid and dt_post < 0.6, f"POST asíncrono bloqueó demasiado ({dt_post:.2f}s)"

            # Aislamiento multi-usuario: User B NO puede consultar el job de User A
            r_b = c_b.get(f"/api/agente/job/{jid}")
            assert r_b.status_code == 404, f"User B pudo ver job ajeno: {r_b.status_code}"

            # Poll por User A hasta DONE
            final = None
            for _ in range(40):
                rj = c_a.get(f"/api/agente/job/{jid}")
                assert rj.status_code == 200
                js_j = rj.json()
                if js_j.get("status") in ("DONE", "ERROR"):
                    final = js_j
                    break
                time.sleep(0.1)
            assert final is not None and final["status"] == "DONE", f"Job no finalizó en DONE: {final}"
            assert final["result"]["ok"] is True
            assert final["result"]["pick_estrella"]["partido"] == "ARS vs CHE"

            # Verificar acotamiento del fallback OpenRouter en agente_ia.py (nunca 5x28s=140s)
            ag_src = Path(AI.__file__).read_text(encoding="utf-8")
            assert "mdls[:3]" in ag_src, "OpenRouter debe limitar reintentos a máximo 3 modelos"
            assert any(f"timeout={t}" in ag_src for t in range(8, 19)), "OpenRouter debe usar timeout <= 18s por intento"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp
            S._correr = orig_correr
            AI.generar_picks_agente = orig_gen
            F.obtener_bajas_jornada = orig_bajas
            S.CACHE.clear()
            with S._AGENTE_JOBS_LOCK:
                S._AGENTE_JOBS.clear()


def test_04_bug02_espn_cortocircuito_bajas_rapido():
    """Cuando _ESPN_BLOCKED_UNTIL está activo en VPS, obtener_bajas_jornada retorna {} en <50ms sin HTTP."""
    orig_blk = F._ESPN_BLOCKED_UNTIL
    orig_http = F.http
    try:
        F._ESPN_BLOCKED_UNTIL = time.monotonic() + 120.0

        def _fail_http(*args, **kwargs):
            raise AssertionError("No debe invocar HTTP a ESPN mientras _ESPN_BLOCKED_UNTIL está vigente")

        F.http = _fail_http
        cards = [
            {"game_id": "101", "liga": "eng.1", "partido": "ARS vs CHE"},
            {"game_id": "102", "liga": "esp.1", "partido": "RMA vs BAR"},
        ]
        t0 = time.perf_counter()
        out = F.obtener_bajas_jornada(cards)
        ms = (time.perf_counter() - t0) * 1000.0
        assert out == {}, f"Se esperaba dict vacío, obtenido: {out}"
        assert ms < 50.0, f"Cortocircuito demasiado lento: {ms:.1f}ms"

        t1 = time.perf_counter()
        one = F.obtener_bajas_y_alineaciones_partido("eng.1", "101")
        ms1 = (time.perf_counter() - t1) * 1000.0
        assert one == {"bajas_local": [], "bajas_visita": [], "alineaciones_confirmadas": False} and ms1 < 50.0
    finally:
        F._ESPN_BLOCKED_UNTIL = orig_blk
        F.http = orig_http


def test_05_bug03_sse_backoff_y_stream_activo():
    """Verifica reconexión SSE con backoff exponencial, agente_job_done y endpoint /api/sync/stream?once=true."""
    html = HTML_PATH.read_text(encoding="utf-8")
    assert "_programarReconexionSSE" in html
    assert 'SSE_SRC.addEventListener("agente_job_done"' in html
    assert "verificarVersionSync()" in html

    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "v14_sse.db"
            H.BACKUPS = Path(tmp) / "backups"
            client, _ = _auth_client_user("sse_v14@parley.local", role="user", plan="vip")
            r = client.get("/api/sync/stream?once=true")
            assert r.status_code == 200
            assert "text/event-stream" in (r.headers.get("content-type") or "")
            assert r.headers.get("x-accel-buffering") == "no"
            assert "event: connected" in r.text
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_06_telemetria_errores_dedup_sanitizacion_y_admin_only():
    """Telemetría interna: persiste en SQLite + JSONL, sanitiza secretos, deduplica y restringe consulta a admin."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        orig_log = ERR.LOG_FILE
        try:
            H.DB = Path(tmp) / "v14_tel.db"
            H.BACKUPS = Path(tmp) / "backups"
            ERR.LOG_FILE = Path(tmp) / "logs" / "errores_sistema.jsonl"
            with ERR._RL_LOCK:
                ERR._FRONTEND_RL.clear()

            c_adm, _ = _auth_client_user("adm_tel@parley.local", role="admin", plan="vip")
            c_usr, _ = _auth_client_user("usr_tel@parley.local", role="user", plan="vip")

            # 1. Reporte frontend con secretos simulados -> debe sanitizar en SQLite y JSONL
            sec_msg = "TypeError en Bearer eyJhbGciOiJIUzI1NiJ9.eyJ1aWQiOjF9.abc123456 con api_key=sk-or-v1-secretkey999999999999 y password=ClaveSecreta99"
            r1 = c_usr.post("/api/telemetria/error", json={
                "codigo": "JS_WINDOW_ERROR",
                "mensaje": sec_msg,
                "stack": "at renderTodo (index.html:120)",
                "vista": "centro",
                "contexto": {"fecha": "2026-12-22", "token": "supersecreto123"},
            })
            assert r1.status_code == 200 and r1.json()["ok"] is True

            # 2. Repetir mismo error -> deduplica (ocurrencias == 2, 1 sola fila abierta)
            r2 = c_usr.post("/api/telemetria/error", json={
                "codigo": "JS_WINDOW_ERROR",
                "mensaje": sec_msg,
                "vista": "centro",
            })
            assert r2.status_code == 200 and r2.json()["id"] == r1.json()["id"]

            # 3. Usuario normal NO puede ver el registro interno (403)
            assert c_usr.get("/api/admin/errores").status_code == 403

            # 4. Admin consulta errores -> sanitizado y deduplicado
            ra = c_adm.get("/api/admin/errores?estado=ABIERTO&origen=frontend")
            assert ra.status_code == 200
            body = ra.json()
            assert body["abiertos"] == 1 and len(body["errores"]) == 1
            err_row = body["errores"][0]
            assert err_row["ocurrencias"] == 2
            assert "ClaveSecreta99" not in err_row["mensaje_tecnico"]
            assert "sk-or-v1-secretkey" not in err_row["mensaje_tecnico"]
            assert "eyJhbGciOiJIUzI1NiJ9" not in err_row["mensaje_tecnico"]
            assert err_row["contexto"].get("token") == "[REDACTED]"

            # 5. Archivo JSONL rotativo persistido y sin secretos
            assert ERR.LOG_FILE.exists()
            raw_jsonl = ERR.LOG_FILE.read_text(encoding="utf-8")
            assert "ClaveSecreta99" not in raw_jsonl
            assert "sk-or-v1-secretkey" not in raw_jsonl
            assert "JS_WINDOW_ERROR" in raw_jsonl

            # 6. Admin marca resuelto
            rr = c_adm.post(f"/api/admin/errores/{err_row['id']}/resolver", json={"nota": "Fix desplegado"})
            assert rr.status_code == 200 and rr.json()["estado"] == "RESUELTO"
            assert c_adm.get("/api/admin/errores?estado=ABIERTO").json()["abiertos"] == 0
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp
            ERR.LOG_FILE = orig_log


def test_07_usuario_final_nunca_ve_errores_tecnicos():
    """Verifica en Node.js y FastAPI que jamás se filtran errores técnicos al usuario final."""
    html = HTML_PATH.read_text(encoding="utf-8")
    m_re = re.search(r"const _RE_ERR_TECNICO\s*=\s*.*?;", html)
    m_fn = re.search(r"function\s+mensajeAmigableError\s*\([^)]*\)\s*\{[\s\S]*?\n    \}", html)
    assert m_re and m_fn, "Faltan _RE_ERR_TECNICO o mensajeAmigableError en static/index.html"

    harness = f"""
"use strict";
let _reported = [];
function reportarErrorInterno(cod, err) {{ _reported.push({{ cod, msg: String(err?.message || err || "") }}); }}
{m_re.group(0)}
{m_fn.group(0)}

const tecnicos = [
  new ReferenceError("BUSQ is not defined"),
  new TypeError("Cannot read properties of undefined (reading 'liga')"),
  new Error("HTTP 504"),
  new Error("Not Found"),
  new Error("Failed to fetch"),
  new Error("Unexpected token < in JSON at position 0"),
  new Error("sqlite3.OperationalError: database is locked"),
  Object.assign(new Error("Detalle interno cualquiera"), {{ _esTecnico: true }}),
];
const fb = "No pudimos completar esta acción en este momento.";
for (const e of tecnicos) {{
  const out = mensajeAmigableError(e, fb, "TEST_TEC");
  if (out !== fb) throw new Error("Se filtró error técnico al usuario: " + out);
}}
if (_reported.length !== tecnicos.length) {{
  throw new Error("No se reportaron todos los errores técnicos internamente: " + _reported.length);
}}

const negocio = [
  "Correo o contraseña incorrectos.",
  "Tu suscripción ha vencido o no se encuentra activa.",
  "El monto debe ser mayor a $0.00.",
  "Este partido no está disponible para la fecha seleccionada.",
];
for (const m of negocio) {{
  const out = mensajeAmigableError(new Error(m), fb, "TEST_NEG");
  if (out !== m) throw new Error("Se alteró mensaje legítimo de negocio: " + m + " -> " + out);
}}
console.log("NODE_ERR_FILTER_OK");
"""
    with tempfile.TemporaryDirectory() as tmp:
        js_file = Path(tmp) / "test_err_filter.js"
        js_file.write_text(harness, encoding="utf-8")
        proc = subprocess.run(["node", str(js_file)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"Fallo filtro errores Node:\n{proc.stderr}\n{proc.stdout}"
        assert "NODE_ERR_FILTER_OK" in proc.stdout

    # Verificar backend: error interno en Chat IA devuelve mensaje humano y guarda error sanitizado en BD
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        orig_log = ERR.LOG_FILE
        orig_proc = S._procesar_consulta_chat
        try:
            H.DB = Path(tmp) / "v14_be_err.db"
            H.BACKUPS = Path(tmp) / "backups"
            ERR.LOG_FILE = Path(tmp) / "logs" / "errores_sistema.jsonl"
            c_adm, _ = _auth_client_user("adm_be_err@parley.local", role="admin", plan="vip")
            c_usr, _ = _auth_client_user("usr_be_err@parley.local", role="user", plan="vip")

            def _boom(payload, user):
                raise RuntimeError("sqlite3 crash con key AIzaSySecretKey123456789012345678")

            S._procesar_consulta_chat = _boom
            r_chat = c_usr.post("/api/chat/preguntar", json={"mensaje": "Hola"})
            assert r_chat.status_code == 502
            det = str(r_chat.json().get("detail") or "")
            assert "sqlite3" not in det and "AIzaSy" not in det and "RuntimeError" not in det
            assert "asistente IA está ocupado" in det

            # Confirmar que internamente SÍ se guardó (sanitizado) para corrección
            errs = c_adm.get("/api/admin/errores?origen=backend").json()["errores"]
            assert any(e["codigo"] == "CHAT_IA_ERROR" for e in errs)
            chat_err = next(e for e in errs if e["codigo"] == "CHAT_IA_ERROR")
            assert "AIzaSySecretKey" not in chat_err["mensaje_tecnico"]
            assert "[KEY_REDACTED]" in chat_err["mensaje_tecnico"]
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp
            ERR.LOG_FILE = orig_log
            S._procesar_consulta_chat = orig_proc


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
    print(f"\nRESULTADO V14 QA GUARDRAILS: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
