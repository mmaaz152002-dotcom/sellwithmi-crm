"""Phase 12: per-business API keys + outgoing webhooks.

- API keys: shown once, stored as SHA-256 hash + display prefix. A key is
  bound to exactly one business; every public endpoint derives business_id
  from the key, so cross-business access is impossible by construction.
- Scopes gate each resource; IP allowlist + per-key rate limit enforced.
- Outgoing webhooks: HMAC-SHA256 signed envelopes, DB delivery log, worker
  retry with backoff, SSRF guard reused from automations, auto-disable after
  repeated failures. Secret Fernet-encrypted (signing needs it), shown once.
"""
import hashlib, hmac, ipaddress, json, secrets, time, urllib.error, urllib.request, uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from .audit import audit
from .system_log_service import log_system_event
from .email_service import decrypt_secret, encrypt_secret
from .models import ApiKey, WebhookDelivery, WebhookSubscription

API_SCOPES = {"contacts:read", "contacts:write", "companies:read",
              "companies:write", "deals:read", "deals:write",
              "events:write", "finance:read"}
# MCP scopes (docs/MCP.md section 2.3): "mcp" grants every MCP tool the
# key-owner could use in the bound business; "crm:<permission>" grants
# only tools requiring that permission. Bundles expand at creation and
# are never stored.
from .permissions import PERMISSIONS as _ROLE_PERMISSIONS, has_permission as _has_perm
MCP_PERMISSIONS = sorted({perm for perms in _ROLE_PERMISSIONS.values()
                          for perm in perms if perm != "*"}
                         | {"users.view"})
MCP_SCOPES = {"mcp"} | {f"crm:{perm}" for perm in MCP_PERMISSIONS}
MCP_SCOPE_BUNDLES = ("read-only", "sales", "full")
API_SCOPES = API_SCOPES | MCP_SCOPES
WEBHOOK_EVENTS = {"contact.created", "contact.updated", "contact.deleted",
                  "deal.stage_changed", "deal.won", "deal.lost",
                  "payment.succeeded", "payment.failed", "reply.received",
                  "form.submitted"}
# Internal automation event -> outgoing webhook event.
INTERNAL_TO_WEBHOOK = {
    "contact_created": "contact.created",
    "deal_stage_changed": "deal.stage_changed",
    "deal_won": "deal.won",
    "deal_lost": "deal.lost",
    "payment_succeeded": "payment.succeeded",
    "payment_failed": "payment.failed",
    "reply_received": "reply.received",
    "form_submitted": "form.submitted",
}
MAX_DELIVERY_ATTEMPTS = 5
BACKOFF_SECONDS = [60, 300, 1800, 7200, 43200]
DISABLE_AFTER_FAILURES = 10


def now():
    return datetime.now(timezone.utc)


def aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _json(value, default):
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        return parsed if isinstance(parsed, type(default)) else default
    except Exception:
        return default


# ------------------------------------------------------------------ API keys
def generate_api_key():
    prefix = "crm_live_" + secrets.token_hex(4)
    full = f"{prefix}_{secrets.token_urlsafe(32)}"
    return full, prefix, hashlib.sha256(full.encode()).hexdigest()


def serialize_api_key(key: ApiKey) -> dict:
    return {
        "id": key.id, "business_id": key.business_id, "name": key.name,
        "prefix": key.prefix, "scopes": _json(key.scopes, []),
        "ip_allowlist": _json(key.ip_allowlist, []),
        "rate_limit_per_minute": key.rate_limit_per_minute,
        "usage_count": key.usage_count,
        "last_used_at": aware(key.last_used_at).isoformat() if key.last_used_at else None,
        "last_used_ip": key.last_used_ip,
        "expires_at": aware(key.expires_at).isoformat() if key.expires_at else None,
        "revoked_at": aware(key.revoked_at).isoformat() if key.revoked_at else None,
        "is_active": key.revoked_at is None and (not key.expires_at or aware(key.expires_at) > now()),
        "created_by_user_id": key.created_by_user_id,
        "created_at": aware(key.created_at).isoformat(),
    }


def validate_scopes(scopes):
    scopes = list(dict.fromkeys(scopes or []))
    bad = [s for s in scopes
           if s not in API_SCOPES and s not in MCP_SCOPE_BUNDLES]
    if bad:
        raise HTTPException(422, f"Unknown scopes: {bad}. Allowed: {sorted(API_SCOPES)} plus bundles {list(MCP_SCOPE_BUNDLES)}")
    if not scopes:
        raise HTTPException(422, "At least one scope is required")
    return scopes


def expand_scopes(scopes, role: str | None = None):
    """Expand MCP convenience bundles to crm:<permission> scopes, capped
    by the key-owner's role in the bound business. Non-bundle scopes pass
    through unchanged; bundles are never stored."""
    out = []
    for scope in validate_scopes(scopes):
        if scope == "read-only":
            out += [f"crm:{p}" for p in MCP_PERMISSIONS
                    if p.endswith(".view")
                    and (role is None or _has_perm(role, p))]
        elif scope == "sales":
            prefixes = ("business.", "contacts.", "deals.", "products.",
                        "email.", "inbox.", "automations.", "projects.",
                        "booking.", "ai.view", "ai.use")
            out += [f"crm:{p}" for p in MCP_PERMISSIONS
                    if p.startswith(prefixes)
                    and not p.startswith("finance.")
                    and (role is None or _has_perm(role, p))]
        elif scope == "full":
            out += [f"crm:{p}" for p in MCP_PERMISSIONS
                    if role is None or _has_perm(role, p)]
        else:
            out.append(scope)
    return list(dict.fromkeys(out))


def validate_ip_allowlist(entries):
    out = []
    for entry in entries or []:
        entry = str(entry).strip()
        if not entry:
            continue
        try:
            ipaddress.ip_network(entry, strict=False)
        except ValueError:
            raise HTTPException(422, f"Invalid IP/CIDR in allowlist: {entry}")
        out.append(entry)
    return out


_rate_hits: dict[str, deque] = defaultdict(deque)


def _rate_limit(key: ApiKey):
    limit = key.rate_limit_per_minute or 300
    hits = _rate_hits[key.id]
    cutoff = time.monotonic() - 60
    while hits and hits[0] < cutoff:
        hits.popleft()
    if len(hits) >= limit:
        raise HTTPException(429, "API rate limit exceeded for this key")
    hits.append(time.monotonic())


def _ip_allowed(key: ApiKey, client_ip: str | None) -> bool:
    allowlist = _json(key.ip_allowlist, [])
    if not allowlist:
        return True
    if not client_ip:
        return False
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    return any(ip in ipaddress.ip_network(entry, strict=False) for entry in allowlist)


def extract_api_key(request: Request) -> str | None:
    header = request.headers.get("x-api-key")
    if header:
        return header.strip()
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        # Only treat CRM API keys as bearer credentials here (user JWTs differ).
        if token.startswith("crm_"):
            return token
    return None


def authenticate_api_key(db: Session, request: Request, scope: str) -> ApiKey:
    raw = extract_api_key(request)
    if not raw:
        raise HTTPException(401, "API key required (Authorization: Bearer <key> or X-API-Key)")
    key = db.query(ApiKey).filter_by(
        key_hash=hashlib.sha256(raw.encode()).hexdigest()).first()
    if not key or key.revoked_at:
        raise HTTPException(401, "Invalid or revoked API key")
    if key.expires_at and aware(key.expires_at) <= now():
        raise HTTPException(401, "API key expired")
    client_ip = request.client.host if request.client else None
    if not _ip_allowed(key, client_ip):
        raise HTTPException(403, "Client IP is not in this key's allowlist")
    if scope and scope not in _json(key.scopes, []):
        raise HTTPException(403, f"API key missing scope: {scope}")
    _rate_limit(key)
    key.usage_count = (key.usage_count or 0) + 1
    key.last_used_at = now()
    key.last_used_ip = client_ip
    db.flush()
    return key


def audit_api(db, key: ApiKey, action, entity_type, entity_id=None, details=None):
    audit(db, business_id=key.business_id, actor_id=None, action=action,
          entity_type=entity_type, entity_id=entity_id,
          details={"api_key_id": key.id, "api_key_prefix": key.prefix, **(details or {})})


# ------------------------------------------------------------------ webhooks
def generate_webhook_secret():
    secret = "whsec_" + secrets.token_urlsafe(32)
    return secret, secret[:14], encrypt_secret(secret)


def serialize_webhook(sub: WebhookSubscription) -> dict:
    return {
        "id": sub.id, "business_id": sub.business_id, "name": sub.name,
        "url": sub.url, "events": _json(sub.events, []),
        "secret_prefix": sub.secret_prefix, "is_active": sub.is_active,
        "consecutive_failures": sub.consecutive_failures,
        "disabled_at": aware(sub.disabled_at).isoformat() if sub.disabled_at else None,
        "disabled_reason": sub.disabled_reason,
        "last_delivered_at": aware(sub.last_delivered_at).isoformat() if sub.last_delivered_at else None,
        "created_at": aware(sub.created_at).isoformat(),
    }


def serialize_delivery(d: WebhookDelivery) -> dict:
    return {
        "id": d.id, "business_id": d.business_id, "subscription_id": d.subscription_id,
        "event_type": d.event_type, "event_id": d.event_id,
        "payload": _json(d.payload, {}), "status": d.status,
        "attempts": d.attempts,
        "next_attempt_at": aware(d.next_attempt_at).isoformat() if d.next_attempt_at else None,
        "last_status_code": d.last_status_code, "last_error": d.last_error,
        "delivered_at": aware(d.delivered_at).isoformat() if d.delivered_at else None,
        "created_at": aware(d.created_at).isoformat(),
    }


def validate_webhook_url(url: str):
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(422, "Webhook URL must be http(s) with a host")
    if parsed.username or parsed.password:
        raise HTTPException(422, "Webhook URL must not contain credentials")
    return url


def validate_webhook_events(events):
    events = list(dict.fromkeys(events or []))
    if not events:
        raise HTTPException(422, "At least one webhook event is required")
    bad = [e for e in events if e != "*" and e not in WEBHOOK_EVENTS]
    if bad:
        raise HTTPException(422, f"Unknown webhook events: {bad}. Allowed: {sorted(WEBHOOK_EVENTS)} or *")
    return events


def queue_webhook_event(db: Session, business_id: str, event_type: str,
                        data: dict, event_id: str | None = None):
    """Create pending deliveries for subscribed endpoints. Caller commits.
    Idempotent per (subscription, event_id)."""
    if event_type not in WEBHOOK_EVENTS:
        return []
    subs = (db.query(WebhookSubscription)
            .filter_by(business_id=business_id, is_active=True)
            .filter(WebhookSubscription.deleted_at.is_(None)).all())
    event_id = event_id or f"{event_type}:{uuid.uuid4()}"
    envelope = {"id": event_id, "type": event_type, "business_id": business_id,
                "created_at": now().isoformat(), "data": data or {}}
    created = []
    for sub in subs:
        events = _json(sub.events, [])
        if "*" not in events and event_type not in events:
            continue
        existing = db.query(WebhookDelivery).filter_by(
            subscription_id=sub.id, event_id=event_id).first()
        if existing:
            continue
        delivery = WebhookDelivery(
            business_id=business_id, subscription_id=sub.id,
            event_type=event_type, event_id=event_id,
            payload=json.dumps(envelope), status="pending",
            next_attempt_at=now())
        db.add(delivery)
        created.append(delivery)
    if created:
        db.flush()
    return created


def sign_webhook(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body,
                      hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def default_webhook_http_sender(url, body: bytes, headers):
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


# Injectable for tests: callable(url, body_bytes, headers) -> http status int.
WEBHOOK_HTTP_SENDER = default_webhook_http_sender


def attempt_delivery(db: Session, delivery: WebhookDelivery, sender=None) -> WebhookDelivery:
    """One delivery attempt with SSRF guard + HMAC signature. Caller commits."""
    from .automation_service import ActionError, _ssrf_check
    sub = db.get(WebhookSubscription, delivery.subscription_id)
    if not sub or sub.deleted_at or not sub.is_active:
        delivery.status = "dead"
        delivery.last_error = "Subscription inactive or deleted"
        delivery.next_attempt_at = None
        return delivery
    delivery.attempts = (delivery.attempts or 0) + 1
    body = delivery.payload.encode()
    timestamp = str(int(time.time()))
    secret = decrypt_secret(sub.secret_encrypted) or ""
    headers = {
        "Content-Type": "application/json",
        "X-CRM-Event": delivery.event_type,
        "X-CRM-Delivery": delivery.id,
        "X-CRM-Timestamp": timestamp,
        "X-CRM-Signature": sign_webhook(secret, timestamp, body),
    }
    try:
        _ssrf_check(sub.url)
        status = (sender or WEBHOOK_HTTP_SENDER)(sub.url, body, headers)
        delivery.last_status_code = int(status)
        if 200 <= int(status) < 300:
            delivery.status = "succeeded"
            delivery.delivered_at = now()
            delivery.next_attempt_at = None
            delivery.last_error = None
            sub.consecutive_failures = 0
            sub.last_delivered_at = now()
            return delivery
        raise RuntimeError(f"HTTP {status}")
    except Exception as exc:  # SSRF block, network error, non-2xx
        delivery.last_error = str(exc)[:500]
        log_system_event(db, level="error" if delivery.attempts >= MAX_DELIVERY_ATTEMPTS
                         else "warning",
                         source="automation",
                         message=f"Outgoing webhook delivery failed "
                                 f"({delivery.event_type}, attempt "
                                 f"{delivery.attempts}): {exc}",
                         exc=exc, business_id=sub.business_id,
                         context={"delivery_id": delivery.id,
                                  "subscription_id": sub.id,
                                  "event_type": delivery.event_type,
                                  "attempts": delivery.attempts})
        sub.consecutive_failures = (sub.consecutive_failures or 0) + 1
        if sub.consecutive_failures >= DISABLE_AFTER_FAILURES:
            sub.is_active = False
            sub.disabled_at = now()
            sub.disabled_reason = f"Auto-disabled after {sub.consecutive_failures} consecutive failures"
        if delivery.attempts >= MAX_DELIVERY_ATTEMPTS:
            delivery.status = "dead"
            delivery.next_attempt_at = None
        else:
            delivery.status = "failed"
            delay = BACKOFF_SECONDS[min(delivery.attempts - 1, len(BACKOFF_SECONDS) - 1)]
            delivery.next_attempt_at = now() + timedelta(seconds=delay)
        return delivery


def process_webhook_deliveries(db: Session, limit: int = 50, sender=None, at=None):
    """Worker entry: attempt due deliveries. Caller commits."""
    at = at or now()
    rows = (db.query(WebhookDelivery)
            .filter(WebhookDelivery.status.in_(["pending", "failed"]),
                    WebhookDelivery.next_attempt_at.isnot(None),
                    WebhookDelivery.next_attempt_at <= at)
            .order_by(WebhookDelivery.next_attempt_at).limit(limit).all())
    results = []
    for delivery in rows:
        attempt_delivery(db, delivery, sender=sender)
        results.append({"delivery_id": delivery.id, "status": delivery.status,
                        "attempts": delivery.attempts})
    return results
