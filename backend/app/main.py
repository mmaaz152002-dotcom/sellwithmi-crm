import logging, time, uuid
from collections import defaultdict, deque
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from .config import get_settings, validate_settings
from .routers import (ai, analytics, auth, automations, businesses, contacts,
                      deals, email, email_connections, finance, inbox, projects,
                      productivity, public_api)

settings = get_settings()
logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("crm")
_problems = validate_settings(settings)
if _problems and settings.environment == "production":
    raise RuntimeError("Refusing to start in production: " + "; ".join(_problems))
for _p in _problems: log.warning("config: %s", _p)
app = FastAPI(title=settings.app_name, version="1.0.0", docs_url=None if settings.environment=="production" else "/docs", redoc_url=None)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_list, allow_credentials=True,
                   allow_methods=["GET","POST","PATCH","PUT","DELETE","OPTIONS"],
                   allow_headers=["Authorization","Content-Type","X-Requested-With","X-API-Key","Idempotency-Key"])

# Phase 14: in-memory rate limits (per process; Redis in multi-instance prod).
_hits: dict[str, deque] = defaultdict(deque)
def _rate_limited(key: str, limit: int, window: float) -> bool:
    now_ts = time.time(); q = _hits[key]
    while q and q[0] < now_ts - window: q.popleft()
    if len(q) >= limit: return True
    q.append(now_ts); return False

@app.middleware("http")
async def hardening(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    ip = request.client.host if request.client else "unknown"
    path = request.url.path
    limited = False
    login_path = path in {"/api/v1/auth/login", "/api/v1/auth/2fa/verify"}
    if login_path:
        # Only failed attempts count (recorded after response below).
        q = _hits[f"loginfail:{ip}"]; now_ts = time.time()
        while q and q[0] < now_ts - 300: q.popleft()
        limited = len(q) >= 10
    elif path in {"/api/v1/auth/register", "/api/v1/auth/password-reset/request", "/api/v1/auth/invite/accept"}:
        limited = _rate_limited(f"auth:{ip}", 10, 300)
    elif path.startswith("/api/v1/public/") and request.method == "POST":
        limited = _rate_limited(f"public:{ip}", 120, 60)
    if limited:
        return JSONResponse({"error": {"code": "rate_limited", "message": "Too many requests, try again shortly"}},
                            status_code=429, headers={"Retry-After": "60", "X-Request-ID": rid})
    started = time.time()
    resp = await call_next(request)
    if login_path and resp.status_code == 401:
        _hits[f"loginfail:{ip}"].append(time.time())
    resp.headers["X-Request-ID"] = rid
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if settings.cookie_secure:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    log.info("rid=%s %s %s -> %s %.0fms", rid, request.method, path, resp.status_code, (time.time()-started)*1000)
    return resp

# CSRF guard: cookie-authenticated mutations must send X-Requested-With (set by our frontend).
PUBLIC_MUTATIONS = {"/api/v1/auth/login","/api/v1/auth/register","/api/v1/auth/password-reset/request",
                    "/api/v1/auth/password-reset/confirm","/api/v1/auth/invite/accept","/api/v1/auth/refresh","/api/v1/auth/2fa/verify"}
@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    if request.method in {"POST","PATCH","PUT","DELETE"} and request.url.path not in PUBLIC_MUTATIONS and not request.url.path.startswith("/api/v1/public/") and not request.url.path.startswith("/api/public/"):
        if request.cookies.get("access_token") and request.headers.get("x-requested-with") != "XMLHttpRequest":
            return JSONResponse({"error": {"code": "csrf", "message": "Missing X-Requested-With header"}}, status_code=403)
    return await call_next(request)

@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    return JSONResponse({"error": {"code": "http_error", "message": str(exc.detail)}}, status_code=exc.status_code)

@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse({"error": {"code": "validation_error", "message": "Invalid input", "details": exc.errors()}}, status_code=422)

@app.get("/health")
def health(): return {"status": "ok", "service": "agency-crm-backend", "phase": "0-14"}

@app.get("/health/ready")
def health_ready():
    from sqlalchemy import text
    from .db import SessionLocal
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "ok", "ai_configured": bool(settings.openrouter_api_key),
                "push_configured": bool(settings.vapid_public_key and settings.vapid_private_key),
                "smtp_configured": bool(settings.smtp_host)}
    except Exception:
        return JSONResponse({"status": "not_ready", "database": "error"}, status_code=503)
    finally:
        db.close()

app.include_router(auth.router)
app.include_router(businesses.router)
app.include_router(contacts.router)
app.include_router(deals.router)
app.include_router(finance.router)
app.include_router(analytics.router)
app.include_router(email.router)
app.include_router(email_connections.router)
app.include_router(inbox.router)
app.include_router(automations.router)
app.include_router(projects.router)
app.include_router(ai.router)
app.include_router(productivity.router)
app.include_router(public_api.router)
