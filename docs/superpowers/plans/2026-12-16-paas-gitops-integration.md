# AETHER-OPS PaaS 部署与 Gitea / Actions / Coolify / Traefik 一体化集成实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deploy `ops_control_center` (AETHER-OPS) to `http://ops.localhost/` via Gitea → Gitea Actions → Coolify → Traefik, and integrate Gitea, Gitea Actions, Coolify, and Traefik into AETHER-OPS as a unified control plane managing both `paas-demo` (`http://demo.localhost/`) and `aether-ops`.

**Architecture:** Add a `PaasIntegration` model (with `EncryptedText` tokens) and `Application` PaaS binding columns (`gitea_repo`, `coolify_app_uuid`, `traefik_domain`), backed by a resilient `paas_integration_service.py` client and `/api/v1/paas/*` router. Wire `visual_pipeline_service.py`'s `paas_or_batch_deploy` step (`live` mode) to dispatch Coolify deployments asynchronously, build a unified `PaasGitopsPanel.vue` inside `DevReleaseHubView.vue`, and deploy AETHER-OPS itself through Gitea (`gitadmin/aether-ops`) + `act_runner` + Coolify + Traefik.

**Tech Stack:** Python 3.11, FastAPI, SQLAlchemy, `httpx` (async/sync HTTP client), Vue 3, TypeScript, Pinia, Tailwind CSS, Vitest, Pytest, Gitea, Gitea Actions (`act_runner`), Coolify v4.7.11, Traefik v3.8.

**Spec:** [2026-12-16-paas-gitops-integration-design.md](file:///e:/ops_control_center/ops_control_center/docs/superpowers/specs/2026-12-16-paas-gitops-integration-design.md)

## Global Constraints
- Gitea / Coolify API Tokens MUST be encrypted at rest using `EncryptedText` (`enc:v1:`) and never returned in plaintext or leaked to frontend responses.
- Missing `OPS_GITEA_TOKEN` / `OPS_COOLIFY_TOKEN` MUST NOT block AETHER-OPS startup; unconfigured integrations degrade gracefully with clear status messages.
- Direct Coolify deploy/restart (`POST /api/v1/paas/coolify/apps/{uuid}/deploy`, `/restart`) is allowed for `operator` / `admin` with mandatory `record_audit` logging; `VisualPipeline` `prod` runs MUST still enforce QA freeze + Ops approval (SoD).
- `/api/v1/paas/*` routes enforce global RBAC (`viewer`/`operator`/`admin`) AND `AppPermission` when the target resource is bound to an `Application` (non-admin users).
- `paas_or_batch_deploy` in `live` mode dispatches Coolify `/deploy` to obtain `deployment_uuid` without blocking the HTTP request or overwriting Coolify-managed secrets.

## Review Focus
- **Unconfigured / unreachable PaaS endpoints**: When Gitea or Coolify URL/token is missing or unreachable, `/api/v1/paas/overview` and `/api/v1/paas/test` must return structured degraded status instead of 500 Internal Server Error.
- **Token masking & preservation**: Updating `PUT /api/v1/paas/config` with an empty or masked (`******`) token must preserve the existing encrypted token rather than overwriting it with asterisks.
- **Cross-app authorization**: A non-admin user without `AppPermission` for a bound `Application` must be denied access to deploy/dispatch/view that app's PaaS actions while still seeing unbound or authorized apps.
- **Container-to-host URLs**: Inside Docker, `host.docker.internal` or Docker service/gateway URLs must be configurable via `OPS_GITEA_URL` / `OPS_COOLIFY_URL` without breaking local `localhost:3001` / `localhost:18000` development.
- **Self-deployment restart safety**: Triggering Coolify deploy for `aether-ops` itself from `paas_or_batch_deploy` or `/api/v1/paas/coolify/apps/{uuid}/deploy` must return immediately after Coolify accepts the deployment (`deployment_uuid`), before the API container restarts.

---

### Task 1: Config, Models & Migration for PaaS Integrations & App Bindings

**Files:**
- Modify: `backend/core/config.py`
- Modify: `backend/models/bank_platform.py`
- Modify: `backend/core/migrations.py`
- Test: `tests/test_paas_integration.py`

**Interfaces:**
- Produces: `Settings.GITEA_URL`, `Settings.GITEA_TOKEN`, `Settings.COOLIFY_URL`, `Settings.COOLIFY_TOKEN`, `Settings.TRAEFIK_API_URL`, `PaasIntegration` ORM model, `Application.gitea_repo`, `Application.coolify_app_uuid`, `Application.traefik_domain`.

- [ ] **Step 1: Write failing tests for PaasIntegration model, EncryptedText token, and Application PaaS columns**
  - In `tests/test_paas_integration.py`, test creating `PaasIntegration` with `gitea_token="secret-tok"` and verifying DB raw value starts with `"enc:v1:"` while ORM attribute returns `"secret-tok"`, and test `Application` accepts `gitea_repo`, `coolify_app_uuid`, `traefik_domain`.
- [ ] **Step 2: Run test to verify it fails**
  - Run: `.venv\Scripts\python.exe -m pytest tests/test_paas_integration.py -v`
  - Expected: FAIL (`ImportError: cannot import name 'PaasIntegration'`).
- [ ] **Step 3: Add Settings env vars, ORM model/columns, and idempotent migration**
  - In `backend/core/config.py`: add `GITEA_URL` (`OPS_GITEA_URL`), `GITEA_TOKEN` (`OPS_GITEA_TOKEN`), `COOLIFY_URL` (`OPS_COOLIFY_URL`), `COOLIFY_TOKEN` (`OPS_COOLIFY_TOKEN`), `TRAEFIK_API_URL` (`OPS_TRAEFIK_API_URL`).
  - In `backend/models/bank_platform.py`: add `gitea_repo`, `coolify_app_uuid`, `traefik_domain` (nullable/default `""`) on `Application`; add `PaasIntegration` model (`id`, `gitea_url`, `gitea_token: EncryptedText`, `coolify_url`, `coolify_token: EncryptedText`, `traefik_api_url`, `enabled`, `last_check_status`, `last_check_at`, `updated_by`, `updated_at`).
  - In `backend/core/migrations.py`: append next migration version using `add_column_if_missing` for `applications` (`gitea_repo`, `coolify_app_uuid`, `traefik_domain`).
- [ ] **Step 4: Run tests to verify pass (including `tests/test_migrations.py`)**
  - Run: `.venv\Scripts\python.exe -m pytest tests/test_paas_integration.py tests/test_migrations.py -v`
  - Expected: PASS.
- [ ] **Step 5: Commit**

---

### Task 2: Gitea, Coolify & Traefik HTTP Client Service

**Files:**
- Create: `backend/services/paas_integration_service.py`
- Test: `tests/test_paas_integration.py`

**Interfaces:**
- Consumes: `PaasIntegration`, `Settings`, `Application`.
- Produces:
  - `get_effective_paas_config(db: Session) -> dict`
  - `save_paas_config(db: Session, payload: dict, actor: str) -> dict` (preserves existing tokens if omitted or masked)
  - `test_paas_connectivity(db: Session) -> dict`
  - `get_paas_overview(db: Session, allowed_app_ids: Optional[set[int]] = None) -> dict`
  - `list_gitea_actions(db: Session, owner: str, repo: str, limit: int = 10) -> list[dict]`
  - `dispatch_gitea_action(db: Session, owner: str, repo: str, workflow: str, ref: str = "main") -> dict`
  - `list_coolify_deployments(db: Session, app_uuid: str, limit: int = 10) -> list[dict]`
  - `trigger_coolify_deploy(db: Session, app_uuid: str, force_rebuild: bool = False) -> dict`
  - `restart_coolify_app(db: Session, app_uuid: str) -> dict`
  - `probe_domain_health(domain: str) -> dict`

- [ ] **Step 1: Write failing unit tests with mocked `httpx` responses**
  - Test `get_effective_paas_config` fallback to env, `save_paas_config` preserving existing token on `"******"`, `get_paas_overview` graceful degradation when Coolify/Gitea unreachable, and `trigger_coolify_deploy` returning `deployment_uuid`.
- [ ] **Step 2: Run test to verify it fails**
  - Run: `.venv\Scripts\python.exe -m pytest tests/test_paas_integration.py -k "service or overview or deploy" -v`
  - Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement `backend/services/paas_integration_service.py`**
  - Use `httpx.Client` with short timeouts (5–10s), Bearer/token auth headers for Gitea (`Authorization: token ...`) and Coolify (`Authorization: Bearer ...`), and safe error handling so upstream failures return structured `{ok: False, error: ...}` or raise clean `HTTPException(502/400)` on explicit action calls.
- [ ] **Step 4: Run tests to verify pass**
  - Run: `.venv\Scripts\python.exe -m pytest tests/test_paas_integration.py -v`
  - Expected: PASS.
- [ ] **Step 5: Commit**

---

### Task 3: PaaS API Router (`/api/v1/paas/*`) with RBAC, AppPermission & Audit

**Files:**
- Create: `backend/api/paas.py`
- Modify: `backend/main.py`
- Modify: `backend/api/apps.py` (allow setting/updating `gitea_repo`, `coolify_app_uuid`, `traefik_domain` on `Application` create/update/response)
- Test: `tests/test_paas_integration.py`

**Interfaces:**
- Consumes: `paas_integration_service`, `get_current_user`, `require_role`, `assert_app_role`, `get_user_authorized_app_ids`, `record_audit`.
- Produces: `router` mounted at `/api/v1/paas` in `backend/main.py`.

- [ ] **Step 1: Write failing API tests for RBAC, AppPermission filtering, token masking, and audit logging**
  - Test: `viewer` can `GET /api/v1/paas/overview` (filtered by authorized apps) and `GET /api/v1/paas/config` (token masked), cannot `PUT /api/v1/paas/config` (403) or `POST /api/v1/paas/coolify/apps/{uuid}/deploy` (403); `operator` without `AppPermission` on a bound app gets 403 on deploy; `operator` with permission succeeds and writes audit log.
- [ ] **Step 2: Run test to verify it fails**
  - Run: `.venv\Scripts\python.exe -m pytest tests/test_paas_integration.py -k "api" -v`
  - Expected: FAIL (404 Not Found).
- [ ] **Step 3: Implement `backend/api/paas.py`, register in `backend/main.py`, and expose PaaS binding fields in `backend/api/apps.py`**
- [ ] **Step 4: Run tests to verify pass**
  - Run: `.venv\Scripts\python.exe -m pytest tests/test_paas_integration.py -v`
  - Expected: PASS.
- [ ] **Step 5: Commit**

---

### Task 4: Wire `visual_pipeline_service.py` `paas_or_batch_deploy` to Coolify in `live` Mode

**Files:**
- Modify: `backend/services/visual_pipeline_service.py`
- Test: `tests/test_paas_integration.py`

**Interfaces:**
- Consumes: `paas_integration_service.trigger_coolify_deploy`, `Application.coolify_app_uuid`.
- Produces: Real Coolify deployment dispatch inside `paas_or_batch_deploy` when `execution_mode == "live"`, `deploy_mode == "paas_rolling"`, and `app.coolify_app_uuid` is set.

- [ ] **Step 1: Write failing test for `paas_or_batch_deploy` in `live` mode**
  - Test that when `pipeline.execution_mode == "live"` and `app.coolify_app_uuid == "uuid-123"` (with QA+Ops SoD satisfied), `paas_or_batch_deploy` calls `trigger_coolify_deploy` and records `deployment_uuid` in `PipelineStepRun.output_json`; in `simulation` mode, it does NOT call Coolify.
- [ ] **Step 2: Run test to verify it fails**
  - Run: `.venv\Scripts\python.exe -m pytest tests/test_paas_integration.py -k "live_pipeline" -v`
  - Expected: FAIL.
- [ ] **Step 3: Update `paas_or_batch_deploy` in `backend/services/visual_pipeline_service.py`**
  - Keep all SoD/QA/Ops approval gates intact; in `live` + `paas_rolling` + `app.coolify_app_uuid`, call `trigger_coolify_deploy` and store `deployment_uuid` + `coolify_app_uuid` in step output.
- [ ] **Step 4: Run tests to verify pass (including `tests/test_visual_pipelines.py`)**
  - Run: `.venv\Scripts\python.exe -m pytest tests/test_paas_integration.py tests/test_visual_pipelines.py -v`
  - Expected: PASS.
- [ ] **Step 5: Commit**

---

### Task 5: Frontend PaaS / GitOps Hub Panel & App Integration

**Files:**
- Create: `frontend/src/api/paas.ts`
- Create: `frontend/src/components/PaasGitopsPanel.vue`
- Modify: `frontend/src/views/DevReleaseHubView.vue`
- Modify: `frontend/src/api/bankPlatform.ts` (add optional `gitea_repo`, `coolify_app_uuid`, `traefik_domain` to `ApplicationItem`)
- Test: `frontend/tests/paasPanel.test.ts`

**Interfaces:**
- Consumes: `/api/v1/paas/*` endpoints.
- Produces: `PaaS / GitOps 交付` tab in `DevReleaseHubView.vue` with pipeline topology strip (`Gitea → Actions → Coolify → Traefik`), managed apps cards (`paas-demo`, `aether-ops`), deploy/restart actions, deployments & Actions runs drawers, and admin integration settings modal.

- [ ] **Step 1: Write failing Vitest test for `frontend/src/api/paas.ts` and `PaasGitopsPanel.vue` rendering**
- [ ] **Step 2: Run Vitest to verify it fails**
  - Run: `cd frontend; npx vitest run tests/paasPanel.test.ts`
  - Expected: FAIL.
- [ ] **Step 3: Implement `frontend/src/api/paas.ts`, `PaasGitopsPanel.vue`, and wire tab into `DevReleaseHubView.vue`**
- [ ] **Step 4: Run frontend type-check, Vitest, and build**
  - Run: `cd frontend; npm run type-check; npm test; npm run build`
  - Expected: PASS with 0 errors.
- [ ] **Step 5: Commit**

---

### Task 6: Gitea Repo, Actions Workflow & Coolify/Traefik Deployment of AETHER-OPS (`http://ops.localhost/`)

**Files:**
- Create: `.gitea/workflows/deploy.yml`
- Modify: `docker-compose.yml` (ensure `coolify-proxy` Traefik labels / `coolify` external network compatibility or dedicated `docker-compose.coolify.yml` if needed)

- [ ] **Step 1: Create `.gitea/workflows/deploy.yml`**
  - Runs on `push` to `main`:
    - `verify` job: backend `pytest tests -q` + frontend `npm ci && npm run type-check && npm test && npm run build`
    - `deploy` job (`needs: verify`): triggers Coolify deployment API/Webhook for `aether-ops` using Gitea Actions secrets (`COOLIFY_URL`, `COOLIFY_TOKEN`, `COOLIFY_APP_UUID`).
- [ ] **Step 2: Push `ops_control_center` to Gitea (`http://localhost:3001/gitadmin/aether-ops`)**
- [ ] **Step 3: Configure & deploy `aether-ops` in Coolify (`http://localhost:18000`) with Traefik routing `http://ops.localhost/`**
  - Set secure production env vars (`OPS_ADMIN_PASS`, `OPS_SECRET_KEY`, `OPS_DATA_KEY`, `OPS_METRICS_TOKEN`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `OPS_GITEA_URL`, `OPS_GITEA_TOKEN`, `OPS_COOLIFY_URL`, `OPS_COOLIFY_TOKEN`, `OPS_CORS_ORIGINS=http://ops.localhost`).
- [ ] **Step 4: Register `paas-demo` (`http://demo.localhost/`) and `aether-ops` (`http://ops.localhost/`) in AETHER-OPS Application Center & verify end-to-end in browser**
  - Verify `http://ops.localhost/` loads, login works, PaaS/GitOps tab shows live Gitea (`gitadmin/paas-demo`, `gitadmin/aether-ops`), Actions runs, Coolify apps, and Traefik health for both `demo.localhost` and `ops.localhost`.
