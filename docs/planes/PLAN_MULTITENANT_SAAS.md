# Plan Maestro — Transformación Multi-Tenant SaaS (`futbol-parley-lab`)

> **Documento vivo de arquitectura, modelo de negocio y seguimiento de ejecución.**
> Regla para colaboradores y agentes: marcar `[x]` únicamente cuando la tarea esté implementada, probada y verificada con tests. Mantener actualizada la sección **Estado Actual y Próximo Paso**.

---

## 0. Decisiones de Negocio y Arquitectura Aprobadas

1. **Base de datos inicial:** SQLite en modo WAL (`historial.db`), aislando datos por `user_id` en tablas transaccionales e indexando todas las consultas por tenant. Preparado mediante capa de repositorio para migrar a PostgreSQL al superar tráfico concurrente alto.
2. **Flujo de registro y acceso:** Los nuevos usuarios se registran en estado **`PENDING_APPROVAL` (En espera de aprobación)**; no obtienen acceso operativo hasta que el Administrador verifique el pago y active su suscripción/plan.
3. **Modelo de cobro:** **Semiautomático**. El cliente reporta su pago (Pago Móvil, Binance/USDT, Zelle, Transferencia) o el administrador lo registra manualmente en el Panel Admin; al aprobarlo, el sistema extiende automáticamente `expires_at`, habilita el plan y los add-ons contratados. Un job automático suspende por mora (`EXPIRED` / `PAST_DUE`) cuando vence el período.
4. **Cero dependencias externas pesadas innecesarias:** Se mantiene el stack Python (`FastAPI` + `Uvicorn` + `sqlite3` + stdlib `hashlib.scrypt` / `hmac` JWT HS256) compatible con `requirements.txt` y `Dockerfile` existentes.

---

## 1. Estado Actual y Próximo Paso

- **Fase actual:** Fase 3 — Chatbot IA Conversacional con Estadísticas Reales.
- **Último hito completado:** Fase 2 completada y verificada (`test_admin_billing.py`, Login/Registro/Espera de Aprobación, Reporte de Pago Semiautomático y Panel Admin en `static/index.html`).
- **Siguiente tarea inmediata:** Implementar `responder_chat_usuario(...)` en `agente_ia.py`, control de cuotas (`ai_usage_ledger`), endpoints `/api/chat/*`, interfaz de chat en `static/index.html` y tests `tests/test_chat_ia_multitenant.py`.

---

## 2. Principio Arquitectónico: Datos Compartidos vs. Datos por Suscriptor

Para minimizar consumo de APIs externas (ESPN, cuotas) y evitar recalcular Poisson/Dixon-Coles por cada cliente:

- **Capa Compartida (Global / Plataforma):**
  - Partidos de la jornada, alineaciones, bajas, clima, tablas de clasificación y `odds_snapshots`.
  - Cálculo cuantitativo base (`motor.py`, `main.py`): probabilidades calibradas, EV base, `picks`, `predicciones_capturas`.
  - Se ejecuta una sola vez en caché por `fecha` (sin depender del `bankroll` de un usuario específico).
  - Los análisis generales del Agente IA (`agente_picks` con `user_id IS NULL`) pueden reutilizarse como base para usuarios sin consultas personalizadas.
- **Capa Privada por Tenant (`user_id`):**
  - Cuenta, rol (`admin` | `user`), estado (`PENDING_APPROVAL`, `ACTIVE`, `EXPIRED`, `SUSPENDED`), plan (`free`, `pro`, `vip`) y `addons_json`.
  - Banca propia (`bankroll`), porcentaje de riesgo diario y exposición disponible (`user_risk_config`).
  - Tickets/parleys (`tickets`), reservas de exposición (`reservas_exposicion`), historial personal y ROI.
  - Sesiones y mensajes del **Chatbot IA Conversacional** (`ai_chat_sessions`, `ai_chat_messages`, `ai_usage_ledger`).
  - Reportes de pago (`payment_records`).

---

## 3. Modelo de Negocio: Planes y Add-ons de Cobro Adicional

### 3.1 Planes Base
- **`trial_free` / `pendiente`:** Estado inicial tras registro (`PENDING_APPROVAL`) o plan limitado sin acceso operativo completo.
- **`pro` (Suscripción Mensual):** Acceso completo a las 7 ligas, Mejores Picks, cálculo de Stake/Kelly con **su propia banca**, Constructor de Tickets, Historial personal, y cuota base de Chatbot IA (ej. 30 consultas/mes).
- **`vip` (Suscripción Mensual Premium):** Todo lo de Pro + Módulo CLV y Auditoría, Exportación Excel, mayor cuota de Chatbot IA (ej. 200 consultas/mes) y combinadas IA personalizadas.

### 3.2 Add-ons / Cobros Adicionales (Upsells)
- **`addon_chatbot_ia` / Paquetes de Créditos IA:** Recargas de consultas extra para el Chatbot Analista (`extra_ai_credits` en `subscriptions`).
- **`addon_alertas_telegram`:** Alertas en tiempo real de drops de cuota, bajas/alineaciones confirmadas, combinada del día y liquidación de tickets.
- **`addon_cuotas_personales`:** Permitir ajustar cuotas propias de una casa de apuestas específica en vista privada sin alterar las cuotas globales.
- **`addon_export_excel` / `addon_clv_pro`:** Descarga Excel y auditoría CLV avanzada para apostadores avanzados o tipsters.

---

## 4. Chatbot IA Conversacional (Grounded sobre Motor Real)

- **Regla inviolable:** El chatbot **jamás inventa partidos, cuotas ni probabilidades**.
- **Flujo `POST /api/chat/preguntar`:**
  1. Verifica usuario autenticado, suscripción `ACTIVE`, permiso de chat / créditos disponibles.
  2. Construye contexto real en backend: dossier del día (`centro_pronosticos.py` + `agente_ia._construir_dossier_jornada()`), memoria histórica (`H.construir_memoria_sistema()`), bajas/lesiones y banca/exposición disponible del usuario.
  3. Envía historial corto de la sesión + catálogo cerrado con IDs reales al `LLMRouter` (`agente_ia.py`).
  4. El backend valida los IDs sugeridos, verifica 0 correlación (no 2 picks del mismo partido en una combinada), recalcula cuota total y probabilidad conjunta real.
  5. Descuenta 1 crédito/consulta en `ai_usage_ledger` y guarda la interacción en `ai_chat_messages`.
  6. Devuelve respuesta en lenguaje natural + tarjetas estructuradas listas para cargar en la Boleta con 1 clic.

---

## 5. Diseño de Base de Datos Multi-Tenant (SQLite WAL)

### Nuevas tablas en `historial.db`
- `users`: `id`, `email` (UNIQUE), `nombre`, `telefono`, `password_hash`, `role` (`admin`|`user`), `status` (`PENDING_APPROVAL`|`ACTIVE`|`EXPIRED`|`SUSPENDED`), `created_at`, `updated_at`, `last_login_at`.
- `plans`: `code` (PK: `pro`, `vip`, `basico`), `nombre`, `precio_mensual_usd`, `ai_monthly_limit`, `max_tickets_diarios`, `features_json`, `activo`.
- `subscriptions`: `id`, `user_id` (FK), `plan_code` (FK), `status` (`PENDING`|`ACTIVE`|`PAST_DUE`|`EXPIRED`|`SUSPENDED`), `starts_at`, `expires_at`, `extra_ai_credits`, `addons_json`, `approved_by`, `notes`, `updated_at`.
- `user_risk_config`: `user_id` (PK/FK), `bankroll`, `cap_diario_pct`, `kelly_fraction`, `updated_at`.
- `payment_records`: `id`, `user_id` (FK), `plan_code`, `monto_usd`, `metodo` (`PAGO_MOVIL`|`BINANCE`|`ZELLE`|`TRANSFERENCIA`|`OTRO`), `referencia`, `comprobante_nota`, `dias_solicitados`, `addons_solicitados_json`, `status` (`PENDING`|`APPROVED`|`REJECTED`), `reviewed_by`, `reviewed_at`, `rejection_reason`, `created_at`.
- `refresh_tokens`: `id`, `user_id`, `token_hash` (UNIQUE), `expires_at`, `revoked_at`, `created_at`.
- `ai_chat_sessions`: `id`, `user_id`, `titulo`, `fecha_jornada`, `created_at`, `updated_at`.
- `ai_chat_messages`: `id`, `session_id`, `user_id`, `role` (`user`|`assistant`), `contenido`, `picks_json`, `combinada_json`, `modelo_usado`, `tokens_est`, `created_at`.
- `ai_usage_ledger`: `id`, `user_id`, `periodo_ym` (`YYYY-MM`), `fecha`, `session_id`, `costo_creditos`, `origen` (`plan_quota`|`extra_credit`), `created_at`.
- `audit_admin_logs`: `id`, `admin_user_id`, `target_user_id`, `accion`, `detalle_json`, `created_at`.

### Evolución de tablas existentes
- `tickets`: agregar `user_id INTEGER NOT NULL DEFAULT 1` + índice `idx_tickets_user_fecha`.
- `reservas_exposicion`: agregar `user_id INTEGER NOT NULL DEFAULT 1` + índice `idx_res_exp_user_fecha`.
- `agente_picks`: agregar `user_id INTEGER` (NULL = análisis global compartido; NOT NULL = solicitud privada).

---

## 6. Roadmap y Checklist de Implementación

### Fase 1 — Cimientos Multi-Tenant, Seguridad y Auth
- [x] **1.1** Crear documento maestro `docs/planes/PLAN_MULTITENANT_SAAS.md`.
- [x] **1.2** Crear módulo `auth_service.py` (hashing `scrypt` + salt, tokens JWT HS256 + refresh tokens revocables, validación de roles y suscripción activa, bootstrap de usuario `admin` inicial desde env o configuración segura).
- [x] **1.3** Extender `historial.py` (`migrar_esquema`) con tablas `users`, `plans`, `subscriptions`, `user_risk_config`, `payment_records`, `refresh_tokens`, `ai_chat_sessions`, `ai_chat_messages`, `ai_usage_ledger`, `audit_admin_logs`, y columna `user_id` en `tickets`, `reservas_exposicion`, `agente_picks`.
- [x] **1.4** Parametrizar `historial.py` (`guardar_ticket`, `listar_tickets`, `estado_ticket`, `borrar_ticket`, `exposicion_diaria`, `reservar_exposicion_atomica`) por `user_id` con verificación de propiedad (un usuario jamás puede ver, editar ni borrar tickets de otro usuario).
- [x] **1.5** Desacoplar `CACHE` en `server.py` del `bankroll` individual: el motor estadístico se cachea por `fecha`, mientras banca/stake/exposición (`user_risk_config` + `GR.evaluar_elegibilidad_operativa`) se calculan por `user_id`.
- [x] **1.6** Implementar endpoints Auth (`/api/auth/register`, `/api/auth/login`, `/api/auth/refresh`, `/api/auth/logout`, `/api/auth/me`, `/api/user/banca`) y proteger endpoints operativos con dependencias FastAPI (`get_current_user`, `require_active_subscription`, `require_admin`).
- [x] **1.7** Actualizar `server.py` para proteger escritura de cuotas globales (`POST /api/cuotas`, `POST /api/cuotas/importar_csv`) y endpoints internos (`observacion`, `diagnostico`) por rol `admin`, manteniendo compatibilidad controlada con `FPL_ADMIN_TOKEN`.
- [x] **1.8** Crear suite de tests `tests/test_multitenant_auth_aislamiento.py` (registro en `PENDING_APPROVAL`, rechazo sin aprobación, aislamiento total de banca/tickets/exposición entre Usuario A y Usuario B, seguridad de roles) y verificar regresión de las suites existentes.

### Fase 2 — Panel Administrativo y Cobro Semiautomático
- [x] **2.1** Endpoints de pagos para suscriptor: `GET /api/billing/plans`, `POST /api/billing/report_payment`, `GET /api/billing/my_payments`.
- [x] **2.2** Endpoints Admin (`/api/admin/users`, `/api/admin/users/{id}/approve`, `/api/admin/users/{id}/suspend`, `/api/admin/users/{id}/expire`, `/api/admin/users/{id}/credits`, `/api/admin/payments`, `/api/admin/payments/{id}/review`, `/api/admin/metrics`, `/api/admin/audit`).
- [x] **2.3** Job automático de expiración/mora en el worker de `server.py` (marcar suscripciones vencidas como `EXPIRED` y registrar auditoría).
- [x] **2.4** Frontend (`static/index.html` + módulos JS si aplica): Pantalla/Modal de Login, Registro y Estado "Pendiente de Aprobación / Reportar Pago", menú de Mi Cuenta / Mi Banca / Mi Suscripción, y vista completa de **Panel Administrativo** (usuarios, aprobaciones, pagos, mora, add-ons y métricas).
- [x] **2.5** Suite de tests Fase 2 (`tests/test_admin_billing.py`): flujo completo registro → reporte pago → aprobación admin → acceso activo → expiración/suspensión → bloqueo inmediato.

### Fase 3 — Chatbot IA Conversacional con Estadísticas Reales
- [ ] **3.1** Implementar `responder_chat_usuario(...)` en `agente_ia.py` conectado al dossier real de `centro_pronosticos`, memoria histórica y banca/exposición del usuario, con guardrails anti-alucinación (solo IDs reales + 0 correlación en combinadas).
- [ ] **3.2** Control de cuotas de uso y créditos extra (`ai_usage_ledger` + validación atómica antes/después de llamar al LLM).
- [ ] **3.3** Endpoints de Chat IA (`/api/chat/sessions`, `/api/chat/preguntar`, `/api/chat/sessions/{id}/messages`, `/api/chat/quota`).
- [ ] **3.4** UI del Chatbot IA en el frontend con historial de conversaciones, sugerencias rápidas y botón **"Cargar combinada/pick a mi boleta"** con 1 clic.
- [ ] **3.5** Suite de tests Fase 3 (`tests/test_chat_ia_multitenant.py`) con mocks deterministas del LLMRouter verificando grounding, 0 correlación y descuento de cuota.

### Fase 4 — Paywalls por Plan, Add-ons y Endurecimiento Producción
- [ ] **4.1** Enforcement granular de features por plan y add-ons (`addon_clv_pro`, `addon_export_excel`, `addon_chatbot_ia`, `addon_cuotas_personales`).
- [ ] **4.2** Refactor de CORS / Origins configurables por variables de entorno (`FPL_ALLOWED_ORIGINS`), rate limiting en `/api/auth/login` y `/api/chat/preguntar`.
- [ ] **4.3** Actualización de `docker-compose.yml`, `.env.example` y documentación de despliegue en producción (HTTPS/Nginx reverse proxy).
- [ ] **4.4** Plan de migración opcional SQLite → PostgreSQL documentado con scripts de exportación/importación.
