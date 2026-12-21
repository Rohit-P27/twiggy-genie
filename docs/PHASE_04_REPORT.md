# Twiggy Genie — Phase 04 Report

## Production-Quality Authentication System

- **Branch:** `main`
- **Scope:** Database-backed user registration, login, Argon2id password hashing, HS256 JWT access tokens, reusable FastAPI bearer dependency, `GET /api/auth/me`, security hardening, and automated tests.
- **No schema migration required:** Existing Phase 03 `users` table (`id`, `name`, lowercase unique `email`, `password_hash` `VARCHAR(255)`, `is_active`, `created_at`, `updated_at`) already provides every column and constraint required.

---

## 1. Architecture & Authentication Flow

```text
POST /api/auth/register
  -> AuthRegisterRequest (trim+lowercase email, non-blank name, >=12-char password, extra="forbid")
  -> register_user()
       -> require_jwt_secret() (fail fast before DB insert)
       -> hash_password() via Argon2id (t=3, m=65536, p=4)
       -> UserRepository.create() -> DB commit (unique index ix_users_email guards races)
       -> IntegrityError -> rollback -> HTTP 409 Conflict
       -> create_access_token() (HS256, 15m default)
  -> HTTP 201 TokenResponse (access_token, token_type="bearer", expires_in, AuthUserResponse)

POST /api/auth/login
  -> AuthLoginRequest (trim+lowercase email, non-blank password, extra="forbid")
  -> authenticate_user()
       -> require_jwt_secret()
       -> UserRepository.get_by_email()
       -> unknown user: dummy Argon2id verify (timing equalization) -> HTTP 401
       -> wrong password or inactive account (is_active=False) -> identical HTTP 401
       -> create_access_token()
  -> HTTP 200 TokenResponse

GET /api/auth/me (and future protected commerce / MCP endpoints)
  -> get_current_user() (HTTPBearer(auto_error=False) -> consistent 401 + WWW-Authenticate: Bearer)
       -> decode_access_token() (pinned HS256, verify sig/exp/iat/iss/aud, require claims, UUID sub)
       -> UserRepository.get_by_id(sub)
       -> missing or inactive user -> HTTP 401
  -> HTTP 200 AuthUserResponse (never exposes password or password_hash)
```

## 2. Files Created & Modified

### Created
- `services/api/app/core/security.py` — Argon2id hashing/verification, dummy-hash timing equalizer, HS256 JWT encode/decode, `AuthConfigurationError`, `InvalidTokenError`.
- `services/api/app/schemas/auth.py` — `NormalizedEmail`, `AuthRegisterRequest`, `AuthLoginRequest`, `AuthUserResponse` (with `from_orm_user()` restoring UTC `tzinfo` on SQLite reads without weakening `AwareDatetime`), `TokenResponse`.
- `services/api/app/services/auth_service.py` — `EmailAlreadyRegisteredError`, `InvalidCredentialsError`, `register_user()`, `authenticate_user()`.
- `services/api/app/api/dependencies.py` — `get_app_settings()`, reusable `get_current_user()`.
- `services/api/app/api/__init__.py` — exports `get_app_settings`, `get_current_user`.
- `services/api/app/api/routes/auth.py` & `services/api/app/api/routes/__init__.py` — `/api/auth/register`, `/api/auth/login`, `/api/auth/me`.
- `services/api/tests/test_auth.py` — 25 focused unit, security, concurrency, and endpoint integration tests.
- `docs/PHASE_04_REPORT.md` — this report.

### Modified
- `services/api/pyproject.toml` — pinned `argon2-cffi==25.1.0` and `PyJWT==2.15.1`.
- `services/api/app/core/config.py` — added typed JWT settings and fail-safe `@model_validator` requiring `JWT_SECRET_KEY` (>=32 non-blank chars) in `staging` and `production`.
- `services/api/app/main.py` — stored `app.state.settings`, registered `auth_router`, widened CORS narrowly (`GET`, `POST`, `OPTIONS`; headers `Authorization`, `Content-Type`; no wildcards; `allow_credentials=False`), added sanitized `RequestValidationError` handler stripping raw `input` values from HTTP 422 responses.
- `services/api/app/schemas/__init__.py` — exported auth schemas.
- `services/api/app/services/__init__.py` — exported auth service functions and exceptions.
- `services/api/.env.example` — added placeholder JWT environment variables.
- `services/api/tests/test_health.py` — supplied a test-only `jwt_secret_key` in `test_production_disables_openapi_docs`.
- `services/api/tests/test_postgres_integration.py` — added `test_postgres_auth_register_login_me_and_concurrent_duplicate`.

## 3. API Endpoints & Schemas

### `POST /api/auth/register` (`201 Created`)
Request:
```json
{ "name": "Asha Rao", "email": "asha.rao@example.com", "password": "<>=12 chars>" }
```
Response:
```json
{
  "access_token": "<jwt>",
  "token_type": "bearer",
  "expires_in": 900,
  "user": {
    "id": "<uuid>",
    "name": "Asha Rao",
    "email": "asha.rao@example.com",
    "is_active": true,
    "created_at": "2026-12-22T00:00:00Z",
    "updated_at": "2026-12-22T00:00:00Z"
  }
}
```
Errors: `409 Conflict` (duplicate normalized email), `422 Unprocessable Content` (invalid/weak/blank/privileged fields; raw `input` stripped), `500` (missing JWT secret; no details leaked).

### `POST /api/auth/login` (`200 OK`)
Request: `{ "email": "asha.rao@example.com", "password": "<password>" }`  
Response: same `TokenResponse` structure.  
Errors: `401 Unauthorized` with generic `"Invalid email or password."` and `WWW-Authenticate: Bearer` for unknown email, wrong password, or inactive account.

### `GET /api/auth/me` (`200 OK`)
Requires `Authorization: Bearer <access_token>`. Returns `AuthUserResponse`.  
Errors: `401 Unauthorized` with `WWW-Authenticate: Bearer` for missing, malformed, non-bearer, expired, tampered, wrong-algorithm, inactive-user, or deleted-user tokens.

## 4. Password Hashing & JWT Decisions

- **Password hashing:** `argon2-cffi` (`25.1.0`) configured explicitly with **Argon2id** (`type=Type.ID`, `time_cost=3`, `memory_cost=65536` KiB, `parallelism=4`, `hash_len=32`, `salt_len=16`). Output strings use the standard PHC `$argon2id$...` format (~97 chars), fitting comfortably in `users.password_hash` (`VARCHAR(255)`).
- **JWT signing:** `PyJWT` (`2.15.1`) using explicitly configured **HS256**. Incoming token `alg` headers are never trusted (`algorithms=[settings.jwt_algorithm]`).
  - Claims: `sub` (user UUID string), `iat`, `exp`, `iss`, `aud`, `jti`.
  - Required claims verified on decode: `["sub", "iat", "exp", "iss", "aud"]`.
  - Default lifetime: **15 minutes** (`900` seconds), configurable via `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`.
  - **HS256 limitation:** Symmetric HMAC requires every verifier to share the signing secret; if future services/external verifiers need independent verification without holding signing material, migrate to asymmetric RS256/EdDSA.

## 5. Environment Variables

Added placeholders in `services/api/.env.example`:
- `JWT_SECRET_KEY` (required in `staging`/`production`, >=32 non-blank characters; never hardcoded or committed)
- `JWT_ALGORITHM` (default `HS256`)
- `JWT_ISSUER` (default `twiggy-genie-api`)
- `JWT_AUDIENCE` (default `twiggy-genie-client`)
- `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (default `15`, range `1..1440`)

## 6. Database Migration Details

- **No new Alembic migration needed.** Verified `alembic heads` remains `0002_integrity_hardening (head)`.
- Existing `users` constraints (`ix_users_email` unique index, `ck_users_email_lowercase`, `ck_users_name_nonblank`, `ck_users_password_hash_nonblank`, `is_active`) satisfy Phase 04 directly.

## 7. Security Decisions & Issues Caught During Testing

1. **Sanitized FastAPI 422 responses:** Testing caught that FastAPI's default `RequestValidationError` handler echoed raw rejected passwords inside `"input"` despite Pydantic's `hide_input_in_errors=True`. Fixed globally in `app/main.py` via a custom `RequestValidationError` handler using `jsonable_encoder` with `"input"` stripped.
2. **Fail-safe production secrets:** `test_health.py::test_production_disables_openapi_docs` confirmed `Settings(app_env="production")` fails fast when `JWT_SECRET_KEY` is omitted.
3. **Timing & enumeration mitigation:** Unknown-email logins execute a lazily computed dummy Argon2id verification and return the same generic `"Invalid email or password."` error as wrong passwords and inactive accounts.
4. **No password policy conflict:** Phase 02.2 `UserRegisterRequest` in `schemas/user.py` was left unchanged for backward compatibility; `/api/auth/register` uses `AuthRegisterRequest` enforcing a **12-character** minimum password, trimmed/lowercased email normalization, and `extra="forbid"`.
5. **No refresh tokens / OAuth / MCP auth:** Intentionally out of scope for Phase 04.

## 8. Verification Results

- **Pytest (`services/api/.venv/Scripts/pytest.exe -v services/api/tests`):** **`192 passed, 5 skipped in 21.82s`**, **0 warnings**.
  - `test_auth.py`: **25 passed**
  - `test_database.py`: **17 passed**
  - `test_dataset_compatibility.py`: **2 passed**
  - `test_dataset_extraction.py`: **27 passed, 2 skipped** (Windows symlink/junction limitations)
  - `test_dataset_importer.py`: **2 passed**
  - `test_dataset_quality.py`: **24 passed**
  - `test_health.py`: **6 passed**
  - `test_models.py`: **89 passed**
  - `test_postgres_integration.py`: **3 skipped** (`TEST_POSTGRES_URL` not set in shell)
- **Ruff (`services/api/`):** `All checks passed!`, `51 files already formatted` (line length 100).
- **`pip check`:** `No broken requirements found.`
- **Alembic heads:** `0002_integrity_hardening (head)`.
- **Live `/health` probe:** `HTTP_STATUS:200`, `{"status":"ok","service":"twiggy-genie-api"}`.
- **`git diff --check`:** exited `0`.

## 9. Known Limitations

- **Live PostgreSQL auth test not executed in this shell:** Although TCP port `55432` was reachable, `TEST_POSTGRES_URL` was not set in the shell environment, so `test_postgres_integration.py` (3 tests, including the new `test_postgres_auth_register_login_me_and_concurrent_duplicate`) was skipped rather than guessing credentials. Run `pytest -v -m postgres services/api/tests` with `TEST_POSTGRES_URL` configured against the dedicated test database.
- **No rate limiting / brute-force lockout / token revocation list:** Standard production additions deferred to later phases.
- **No refresh tokens, OAuth, password reset, email verification, or MCP auth:** Deferred by Phase 04 scope boundaries.
