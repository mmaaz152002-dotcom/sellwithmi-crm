"""MCP P0 core: settings/toggle/tier resolution, caller auth context,
audited + usage-logged tool execution shared by external MCP and chatbot.

Resolution order (docs/MCP.md section 7.2), most specific wins:
master switch > channel switch (external/chatbot, global then
per-business) > business-tool > business-group > global-tool >
global-group > catalog default (tool.default_enabled AND group default).
Default-off (admin/system) tools additionally require an explicit
tool-level enable: enabling their group alone never exposes them.
Approval tiers resolve the same way and are clamped to the tool's
tier_floor; the admin API rejects below-floor values outright.
"""
import hashlib, hmac, json, re, secrets, threading, time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .audit import audit
from .config import get_settings
from .money_format import annotate_money
from .mcp_registry import (GROUP_DEFAULT_ENABLED, TIER_RANK, ToolContext,
                           ToolDef, ToolError, all_tools, get_tool)
from .models import (ApiKey, Business, McpBusinessSettings, McpCallLog,
                     McpIdempotencyRecord, McpSettings, McpToolSetting,
                     Membership, User)
from .permissions import has_permission
from .system_log_service import redact_context, redact_text

SOURCES = ("mcp_external", "chatbot")
RATE_LIMITS = {"read": 120, "write": 30, "bulk": 2, "send": 5}  # per caller/min
CONFIRM_TTL_SECONDS = 600
_rate_hits: dict[str, deque] = defaultdict(deque)
_rate_lock = threading.Lock()


def now():
    return datetime.now(timezone.utc)


def aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class PendingConfirmation(Exception):
    """Chatbot only: a confirm/admin-only tool paused for human approval.
    Carries the exact preview the human is approving."""
    def __init__(self, tool, args, tier, preview=None,
                 idempotency_key=None):
        super().__init__(f"Confirmation required for {tool.name}")
        # NOT self.args: BaseException.args has a setter that coerces
        # a dict to a tuple of its keys, losing the values.
        self.tool, self.tool_args, self.tier = tool, args, tier
        self.preview = preview or {}
        self.idempotency_key = idempotency_key


@dataclass
class Caller:
    source: str  # mcp_external | chatbot
    user: User | None = None
    api_key: ApiKey | None = None
    business_id: str | None = None  # bound (key) / selected (chatbot)
    roles: dict = field(default_factory=dict)  # business_id -> role
    scopes: set | None = None  # None = user credential (permission-based)

    @property
    def user_id(self):
        return self.user.id if self.user else None

    @property
    def rate_key(self):
        if self.api_key:
            return f"key:{self.api_key.id}"
        return f"user:{self.user_id}:{self.source}"


# --------------------------------------------------------------- settings
def get_mcp_settings(db: Session) -> McpSettings:
    cache = db.info.get("mcp_settings_cache")
    if cache is not None and cache["settings"] is not None:
        return cache["settings"]
    row = db.query(McpSettings).filter_by(singleton_key="global").first()
    if not row:
        # Parallel first requests (Settings tab fires settings+tools+
        # usage together) can race the lazy singleton insert; the loser
        # must re-read the winner's row, not 500 on the unique key.
        from sqlalchemy.exc import IntegrityError
        try:
            with db.begin_nested():
                row = McpSettings(singleton_key="global")
                db.add(row); db.flush()
        except IntegrityError:
            row = db.query(McpSettings).filter_by(
                singleton_key="global").first()
    if cache is not None:
        cache["settings"] = row
    return row


def get_business_settings(db: Session, business_id: str):
    cache = db.info.get("mcp_settings_cache")
    if cache is not None:
        return cache["business"].get(business_id)
    return db.query(McpBusinessSettings).filter_by(
        business_id=business_id).first()


from contextlib import contextmanager


@contextmanager
def settings_cache(db: Session):
    """Request-scoped preload of MCP settings/toggle rows (P7 load
    hardening): listing 118 tools otherwise runs ~3 settings queries
    per tool. Scoped to one listing call and always cleared, so a
    toggle change still takes effect on the very next request."""
    if "mcp_settings_cache" in db.info:
        yield
        return
    db.info["mcp_settings_cache"] = {
        "settings": None,
        "business": {row.business_id: row for row in
                     db.query(McpBusinessSettings).all()},
        "tool_rows": db.query(McpToolSetting).all(),
    }
    try:
        yield
    finally:
        db.info.pop("mcp_settings_cache", None)


def channel_enabled(db, source, business_id=None, settings=None) -> bool:
    """Master + channel (global, then per-business override)."""
    settings = settings or get_mcp_settings(db)
    if not settings.enabled:
        return False
    global_on = settings.external_enabled if source == "mcp_external" \
        else settings.chatbot_enabled
    if business_id:
        row = get_business_settings(db, business_id)
        override = None
        if row:
            override = row.external_enabled if source == "mcp_external" \
                else row.chatbot_enabled
        if override is not None:
            return bool(override)
    return bool(global_on)


def _setting_rows(db, tool: ToolDef, business_id=None) -> dict:
    """Explicit rows keyed business_tool/business_group/global_tool/
    global_group (only rows that exist)."""
    cache = db.info.get("mcp_settings_cache")
    if cache is not None:
        rows = [row for row in cache["tool_rows"]
                if row.tool_name == tool.name
                or row.group_name == tool.group]
    else:
        rows = db.query(McpToolSetting).filter(
            (McpToolSetting.tool_name == tool.name)
            | (McpToolSetting.group_name == tool.group)).all()
    out = {}
    for row in rows:
        if row.business_id and row.business_id != business_id:
            continue
        scope = "business" if row.business_id else "global"
        kind = "tool" if row.tool_name else "group"
        out[f"{scope}_{kind}"] = row
    return out


def tool_enabled(db, tool: ToolDef, business_id=None) -> bool:
    """Toggle resolution only (master/channel checked separately)."""
    rows = _setting_rows(db, tool, business_id)
    for key in ("business_tool", "business_group",
                "global_tool", "global_group"):
        row = rows.get(key)
        if row is not None and row.enabled is not None:
            if row.enabled and not tool.default_enabled \
                    and key.endswith("_group"):
                # Default-off tools need an explicit tool-level enable;
                # a group toggle alone must not expose them (7.2).
                continue
            return bool(row.enabled)
    return bool(tool.default_enabled
                and GROUP_DEFAULT_ENABLED.get(tool.group, True))


def effective_tier(db, tool: ToolDef, business_id=None, args=None) -> str:
    rows = _setting_rows(db, tool, business_id)
    tier = tool.tier_for(args)
    for key in ("business_tool", "business_group",
                "global_tool", "global_group"):
        row = rows.get(key)
        if row is not None and row.approval_tier:
            tier = row.approval_tier
            break
    floor = tool.tier_floor_for(args)
    if TIER_RANK.get(tier, 0) < TIER_RANK[floor]:
        tier = floor
    return tier


def scope_key(tool_name=None, group_name=None, business_id=None) -> str:
    target = f"tool:{tool_name}" if tool_name else f"group:{group_name}"
    return f"{business_id or 'global'}:{target}"


def upsert_tool_setting(db, *, tool_name=None, group_name=None,
                        business_id=None, enabled=..., approval_tier=...):
    """... = leave unchanged; None = clear to inherit."""
    key = scope_key(tool_name, group_name, business_id)
    row = db.query(McpToolSetting).filter_by(scope_key=key).first()
    if not row:
        row = McpToolSetting(scope_key=key, tool_name=tool_name,
                             group_name=group_name, business_id=business_id)
        db.add(row)
    old = {"enabled": row.enabled, "approval_tier": row.approval_tier}
    if enabled is not ...:
        row.enabled = enabled
    if approval_tier is not ...:
        row.approval_tier = approval_tier
    row.updated_at = now()
    db.flush()
    return row, old


# ---------------------------------------------------------------- redaction
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@"
                       r"([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_SENSITIVE_KEY = re.compile(
    r"(password|token|secret|authorization|credential|api[_-]?key|cookie|"
    r"private|signature|auth)", re.IGNORECASE)


def redact_args(value, _depth=0):
    """Redacted args summary for logs/UI: secrets stripped, emails masked,
    long strings truncated, depth/size bounded."""
    if _depth > 4:
        return "[truncated]"
    if isinstance(value, dict):
        return {str(k): ("[REDACTED]" if _SENSITIVE_KEY.search(str(k))
                         else redact_args(v, _depth + 1))
                for k, v in list(value.items())[:50]}
    if isinstance(value, (list, tuple)):
        return [redact_args(v, _depth + 1) for v in list(value)[:50]]
    if isinstance(value, str):
        text = _EMAIL_RE.sub(r"\1***@\2", redact_text(value))
        return text[:200] + ("…" if len(text) > 200 else "")
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


# ------------------------------------------------------------- confirmation
def _confirm_signature(payload: str) -> str:
    return hmac.new(get_settings().secret_key.encode(), payload.encode(),
                    hashlib.sha256).hexdigest()


def make_confirmation_token(caller: Caller, tool: ToolDef, args: dict,
                            business_id) -> str:
    body = {"tool": tool.name, "business_id": business_id,
            "caller": caller.rate_key,
            "args_hash": hashlib.sha256(json.dumps(
                args, sort_keys=True, default=str).encode()).hexdigest(),
            "exp": int((now() + timedelta(
                seconds=CONFIRM_TTL_SECONDS)).timestamp()),
            "nonce": secrets.token_hex(8)}
    payload = json.dumps(body, sort_keys=True)
    import base64
    encoded = base64.urlsafe_b64encode(payload.encode()).decode()
    return f"{encoded}.{_confirm_signature(payload)}"


def parse_confirmation_token(token, caller: Caller, tool: ToolDef,
                             args: dict, business_id) -> dict | None:
    """Verified token body, or None (tampered/expired/mismatched).
    Tokens are bound to credential + tool + business + payload hash
    and expire in 10 minutes; execute_tool additionally consumes the
    nonce so a token cannot be replayed after a successful execution
    (P7 hardening)."""
    import base64
    try:
        encoded, signature = str(token).rsplit(".", 1)
        payload = base64.urlsafe_b64decode(encoded.encode()).decode()
        if not hmac.compare_digest(signature, _confirm_signature(payload)):
            return None
        body = json.loads(payload)
    except Exception:
        return None
    args_hash = hashlib.sha256(json.dumps(
        args, sort_keys=True, default=str).encode()).hexdigest()
    if (body.get("tool") == tool.name
            and body.get("business_id") == business_id
            and body.get("caller") == caller.rate_key
            and body.get("args_hash") == args_hash
            and body.get("exp", 0) >= int(now().timestamp())):
        return body
    return None


def verify_confirmation_token(token, caller: Caller, tool: ToolDef,
                              args: dict, business_id) -> bool:
    return parse_confirmation_token(
        token, caller, tool, args, business_id) is not None


# ------------------------------------------------------------------ callers
def user_caller(db, user: User, source="mcp_external",
                business_id=None) -> Caller:
    rows = (db.query(Membership)
            .join(Business, Business.id == Membership.business_id)
            .filter(Membership.user_id == user.id,
                    Business.deleted_at.is_(None)).all())
    return Caller(source=source, user=user, business_id=business_id,
                  roles={m.business_id: m.role for m in rows}, scopes=None)


def api_key_caller(db, key: ApiKey) -> Caller:
    """Key bound to one business; roles = key-owner's role there (scope is
    capped by owner permissions), scopes from the key."""
    roles = {}
    if key.created_by_user_id:
        member = db.query(Membership).filter_by(
            user_id=key.created_by_user_id,
            business_id=key.business_id).first()
        if member:
            roles[key.business_id] = member.role
    else:
        roles[key.business_id] = "viewer"
    try:
        scopes = set(json.loads(key.scopes or "[]"))
    except ValueError:
        scopes = set()
    return Caller(source="mcp_external", api_key=key,
                  business_id=key.business_id, roles=roles, scopes=scopes)


def _scope_ok(caller: Caller, tool: ToolDef, args=None) -> bool:
    if caller.scopes is None:
        return True
    if "mcp" in caller.scopes:
        return True
    if args is None and tool.write_actions:
        # Listing a dual-mode tool: either mode's scope suffices.
        return (_scope_ok(caller, tool, {})
                or _scope_ok(caller, tool,
                             {"action": tool.write_actions[0]}))
    return all(f"crm:{perm}" in caller.scopes
               or perm in caller.scopes
               for perm in tool.required_permissions_for(args))


def _permission_ok(caller: Caller, tool: ToolDef, business_id,
                   args=None) -> bool:
    role = caller.roles.get(business_id)
    if not role:
        return False
    if args is None and tool.write_actions:
        return (_permission_ok(caller, tool, business_id, {})
                or _permission_ok(caller, tool, business_id,
                                  {"action": tool.write_actions[0]}))
    return all(has_permission(role, perm)
               for perm in tool.required_permissions_for(args))


def authorized_businesses(db, caller: Caller, tool: ToolDef,
                          target=None, args=None) -> list:
    """Businesses where channel + toggle + scope + permission all pass.
    args=None (listing) accepts either mode of a dual-mode tool;
    execution passes the real args so the requested mode is checked."""
    if target and target != "all":
        candidates = [target]
    elif caller.business_id:
        candidates = [caller.business_id]
    else:
        candidates = list(caller.roles.keys())
    if not _scope_ok(caller, tool, args):
        return []
    settings = get_mcp_settings(db)
    return [bid for bid in candidates
            if _permission_ok(caller, tool, bid, args)
            and channel_enabled(db, caller.source, bid, settings)
            and tool_enabled(db, tool, bid)]


def can_satisfy_tier(db, caller: Caller, tool: ToolDef,
                     authorized: list) -> bool:
    """Listing filter: an admin-only tool (catalog tier or admin-raised)
    is only listed for owner/admin user credentials - API keys can
    never satisfy it, so they must not even discover it (P6). Dual-mode
    tools list when their read mode is satisfiable."""
    if caller.api_key:
        # API keys satisfy auto/confirm, never admin-only.
        return any(effective_tier(db, tool, bid) != "admin-only"
                   for bid in authorized)
    if any(caller.roles.get(bid) in ("owner", "admin")
           for bid in authorized):
        return True
    # Non-admin user: listed only if some authorized business resolves
    # below admin-only (dual-mode read side / not raised).
    return any(effective_tier(db, tool, bid) != "admin-only"
               for bid in authorized)


def visible_tools(db, caller: Caller) -> list[ToolDef]:
    """Listed = caller could call it AND admin left it enabled."""
    out = []
    with settings_cache(db):
        for tool in all_tools():
            authorized = authorized_businesses(db, caller, tool)
            if authorized and can_satisfy_tier(db, caller, tool,
                                              authorized):
                out.append(tool)
    return out


def _rate_check(caller: Caller, tool: ToolDef, args=None,
                preview=False):
    # Previews (dry_run / confirm preview) are reads: they must not
    # consume the write/bulk budget, or dry-run + confirm + execute
    # would rate-limit itself. Executions use the tool's class.
    if preview:
        rate_class, limit = "read", RATE_LIMITS["read"]
    else:
        rate_class = tool.rate_class_for(args)
        limit = tool.rate_limit_per_minute or RATE_LIMITS[rate_class]
    key = f"{caller.rate_key}:{rate_class}"
    with _rate_lock:
        hits = _rate_hits[key]
        cutoff = time.monotonic() - 60
        while hits and hits[0] < cutoff:
            hits.popleft()
        if len(hits) >= limit:
            raise ToolError("rate_limited",
                            "Tool rate limit reached; try again shortly.",
                            status=429,
                            details={"retry_after_seconds": 60})
        hits.append(time.monotonic())
        # Bound memory: drop other credentials' fully-expired buckets.
        if len(_rate_hits) > 4096:
            for stale in [k for k, v in _rate_hits.items()
                          if k != key and (not v or v[-1] < cutoff)]:
                del _rate_hits[stale]


def _log_call(db, caller, tool_name, group_name, business_id, success,
              error_code, tier, latency_ms, args, request_id=None):
    """Usage row + audit row for every attempt. Caller commits. A logging
    failure must not break the call result (docs/MCP.md 7.6)."""
    try:
        with db.begin_nested():
            db.add(McpCallLog(
                source=caller.source, tool_name=tool_name,
                group_name=group_name, business_id=business_id,
                user_id=caller.user_id,
                api_key_id=caller.api_key.id if caller.api_key else None,
                success=success, error_code=error_code,
                approval_tier=tier, latency_ms=latency_ms,
                args_summary=json.dumps(redact_args(args or {})),
                request_id=request_id))
            audit(db, business_id=business_id, actor_id=caller.user_id,
                  action=f"{caller.source}.tool_call",
                  entity_type="mcp_tool", entity_id=None,
                  details={"tool": tool_name, "source": caller.source,
                           "success": success, "error_code": error_code,
                           "approval_tier": tier, "latency_ms": latency_ms,
                           "api_key_id": caller.api_key.id
                           if caller.api_key else None,
                           "args": redact_args(args or {})})
            db.flush()
    except Exception:
        pass



def _map_handler_error(exc):
    """Router/service helpers raise HTTPException; map onto MCP codes."""
    from fastapi import HTTPException
    if isinstance(exc, HTTPException):
        code = {400: "validation_failed", 401: "unauthenticated",
                403: "forbidden_permission", 404: "not_found",
                409: "idempotency_conflict", 422: "validation_failed",
                429: "rate_limited"}.get(exc.status_code, "internal_error")
        detail = exc.detail if isinstance(exc.detail, str) \
            else json.dumps(exc.detail, default=str)
        return ToolError(code, detail, status=exc.status_code)
    return ToolError("internal_error", "Tool execution failed.", status=500)


def _run_preview(db, tool, ctx, clean, authorized):
    """Exact preview for dry_run/confirm: the tool's preview handler in
    a savepoint that is always rolled back (zero side effects even if
    the preview touches rows). Tools without one get the generic
    redacted-args preview (P0/P1 behaviour)."""
    if tool.preview_handler is None:
        return annotate_money({"args": redact_args(clean),
                               "business_ids": authorized})
    savepoint = db.begin_nested()
    try:
        preview = tool.preview_handler(ctx, clean)
        if not isinstance(preview, dict):
            preview = {"preview": preview}
        return annotate_money(preview)
    except ToolError:
        raise
    except Exception as exc:
        raise _map_handler_error(exc) from exc
    finally:
        savepoint.rollback()
        db.expire_all()


SENSITIVE_RESULT_KEYS = {"api_key", "secret", "webhook_secret"}


def strip_sensitive_result(value):
    """Copy of a tool result with one-time secrets removed (for the
    stored idempotency response / chatbot history). The live result
    returned to the confirming admin keeps the secret exactly once."""
    if isinstance(value, dict):
        return {k: ("[shown once - not stored]"
                    if k in SENSITIVE_RESULT_KEYS
                    else strip_sensitive_result(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [strip_sensitive_result(v) for v in value]
    return value


def _idem_hash(clean, business_id):
    return hashlib.sha256(json.dumps(
        {"args": clean, "business_id": business_id},
        sort_keys=True, default=str).encode()).hexdigest()


def execute_tool(db, caller: Caller, tool_name: str, args: dict | None,
                 *, confirmed=False, request_id=None) -> dict:
    """Run one registry tool with toggle/scope/permission/tier/rate checks,
    usage + audit logging for every attempt. Raises ToolError, or
    PendingConfirmation (chatbot confirm tier, not yet approved).
    Caller commits (logs and handler writes share the transaction)."""
    started = time.monotonic()
    args = dict(args or {})
    tool = get_tool(tool_name)
    target = args.get("business_id")
    bound = caller.business_id
    log_business = bound or (target if target and target != "all" else None)
    tier = None

    def log(success, error_code, log_args):
        _log_call(db, caller, tool_name,
                  tool.group if tool else None, log_business, success,
                  error_code, tier,
                  int((time.monotonic() - started) * 1000), log_args,
                  request_id)

    try:
        if tool is None:
            raise ToolError("not_found", f"Unknown tool: {tool_name}",
                            status=404)
        if not isinstance(args, dict):
            raise ToolError("validation_failed", "Tool arguments must be "
                            "an object", status=422)
        if target is not None and not isinstance(target, str):
            raise ToolError("validation_failed",
                            "business_id must be a string", status=422)
        dry_run = args.get("dry_run", False)
        if not isinstance(dry_run, bool):
            raise ToolError("validation_failed", "dry_run must be a "
                            "boolean", status=422)
        idempotency_key = args.get("idempotency_key")
        if idempotency_key is not None and (
                not isinstance(idempotency_key, str)
                or not idempotency_key.strip()
                or len(idempotency_key) > 200):
            raise ToolError("validation_failed",
                            "idempotency_key must be a string of at most "
                            "200 chars", status=422)
        if bound and target and target not in (bound, "all"):
            raise ToolError("business_mismatch",
                            "This credential is bound to a different "
                            "business.", status=403)
        if bound and target == "all" and caller.api_key:
            raise ToolError("business_mismatch",
                            "API keys cannot access all businesses.",
                            status=403)
        if target and target != "all" and not bound \
                and target not in caller.roles:
            # No existence leak for businesses the caller is not in.
            raise ToolError("not_found", "Business not found", status=404)
        # Minimal schema validation: required + unknown fields.
        schema = tool.input_schema or {}
        clean = {k: v for k, v in args.items()
                 if k not in ("confirmation_token", "dry_run",
                              "idempotency_key")}
        for required in schema.get("required", []):
            if clean.get(required) is None:
                raise ToolError("validation_failed",
                                f"Missing required argument: {required}",
                                status=422)
        if schema.get("additionalProperties") is False:
            unknown = set(clean) - set(schema.get("properties", {}))
            if unknown:
                raise ToolError("validation_failed",
                                f"Unknown arguments: {sorted(unknown)}",
                                status=422)
        mode_scope = tool.required_permissions_for(clean)[0]
        authorized = authorized_businesses(db, caller, tool, target, clean)
        if not authorized:
            candidates = [target] if target and target != "all" else \
                ([bound] if bound else list(caller.roles.keys()))
            if not _scope_ok(caller, tool, clean):
                raise ToolError("forbidden_scope",
                                f"Credential is missing scope "
                                f"crm:{mode_scope} for {tool.name}.",
                                status=403)
            if candidates and all(
                    _permission_ok(caller, tool, bid, clean)
                    for bid in candidates if bid in caller.roles) \
                    and any(bid in caller.roles for bid in candidates):
                raise ToolError(
                    "tool_disabled",
                    f"{tool.name} is disabled by an administrator in "
                    f"Settings → MCP.", status=403)
            if not candidates or not any(bid in caller.roles
                                         for bid in candidates):
                raise ToolError("forbidden_permission",
                                "Caller has no access to this business.",
                                status=403)
            raise ToolError("forbidden_permission",
                            f"Missing permission {mode_scope} for "
                            f"{tool.name}.", status=403)
        business_id = bound or (target if target and target != "all"
                                else authorized[0] if len(authorized) == 1
                                else None)
        log_business = business_id
        tier = max((effective_tier(db, tool, bid, clean)
                    for bid in authorized),
                   key=lambda t: TIER_RANK[t])
        if tier == "admin-only":
            if caller.api_key:
                raise ToolError("forbidden_permission",
                                "API keys cannot satisfy admin-only tools.",
                                status=403)
            if not any(caller.roles.get(bid) in ("owner", "admin")
                       for bid in authorized):
                raise ToolError("forbidden_permission",
                                "This tool requires owner/admin.",
                                status=403)
        generated_idempotency_key = None
        if tool.require_idempotency and not idempotency_key and not dry_run \
                and tool.is_write_mode(clean):
            # Send/launch/enroll: server generates + echoes a key so a
            # retry with the echoed key replays instead of re-sending.
            generated_idempotency_key = secrets.token_hex(16)
            idempotency_key = generated_idempotency_key
        ctx = ToolContext(
            db=db, source=caller.source, user_id=caller.user_id,
            api_key_id=caller.api_key.id if caller.api_key else None,
            business_id=business_id, business_ids=authorized,
            roles={bid: caller.roles.get(bid) for bid in authorized},
            scopes=set(caller.scopes) if caller.scopes is not None else None,
            actor_user_id=caller.user_id or (
                caller.api_key.created_by_user_id if caller.api_key
                else None),
            dry_run=dry_run, idempotency_key=idempotency_key)
        # Idempotent replay: authorization/toggle already rechecked
        # above; a stored response returns without re-executing (and
        # without needing a fresh confirmation token).
        idem_record = None
        if idempotency_key and not dry_run \
                and tool.is_write_mode(clean):
            idem_record = db.query(McpIdempotencyRecord).filter_by(
                credential_key=caller.rate_key, tool_name=tool.name,
                idempotency_key=idempotency_key).first()
            if idem_record:
                if idem_record.request_hash != _idem_hash(clean,
                                                          business_id):
                    raise ToolError(
                        "idempotency_conflict",
                        "idempotency_key already used with a different "
                        "payload.", status=409)
                result = json.loads(idem_record.response_body or "{}")
                result = annotate_money({**result, "idempotent_replay": True})
                log(True, None, clean)
                return result
        token_body = None
        if caller.source != "chatbot" and args.get("confirmation_token"):
            token_body = parse_confirmation_token(
                args["confirmation_token"], caller, tool, clean,
                business_id)
        will_preview = dry_run or (
            TIER_RANK[tier] >= TIER_RANK["confirm"] and not confirmed
            and (caller.source == "chatbot" or token_body is None))
        _rate_check(caller, tool, clean, preview=will_preview)
        if dry_run:
            preview = _run_preview(db, tool, ctx, clean, authorized)
            result = {"dry_run": True, "tool": tool.name,
                      "approval_tier": tier, "preview": preview}
            log(True, None, clean)
            return result
        if TIER_RANK[tier] >= TIER_RANK["confirm"] and not confirmed:
            if caller.source == "chatbot" or token_body is None:
                # Validate + exact preview before asking to confirm;
                # an invalid payload fails here, never after confirm.
                preview = _run_preview(db, tool, ctx, clean, authorized)
                if caller.source == "chatbot":
                    raise PendingConfirmation(
                        tool, clean, tier, preview=preview,
                        idempotency_key=idempotency_key)
                result = {
                    "confirmation_required": True, "tool": tool.name,
                    "approval_tier": tier, "preview": preview,
                    "confirmation_token": make_confirmation_token(
                        caller, tool, clean, business_id),
                    "expires_in_seconds": CONFIRM_TTL_SECONDS}
                if generated_idempotency_key:
                    result["idempotency_key"] = generated_idempotency_key
                log(True, "confirmation_required", clean)  # preview, not error
                return result
        try:
            with db.begin_nested():
                if token_body is not None and not confirmed \
                        and TIER_RANK[tier] >= TIER_RANK["confirm"]:
                    # Single-use confirmation (P7 hardening): consume
                    # the nonce in the execution savepoint. A replay
                    # (or concurrent duplicate) hits the unique
                    # constraint instead of re-executing; a handler
                    # failure rolls the consumption back with it, so
                    # the human can retry after fixing the cause.
                    # Stored in the idempotency table under a reserved
                    # tool name - no schema change.
                    from sqlalchemy.exc import IntegrityError
                    nonce_hash = hashlib.sha256(
                        str(token_body.get("nonce", "")).encode()
                    ).hexdigest()
                    db.add(McpIdempotencyRecord(
                        business_id=business_id,
                        credential_key=caller.rate_key,
                        tool_name=f"__confirm__:{tool.name}",
                        idempotency_key=nonce_hash,
                        request_hash=_idem_hash(clean, business_id),
                        response_body="{}"))
                    try:
                        db.flush()
                    except IntegrityError:
                        raise ToolError(
                            "confirmation_expired",
                            "This confirmation was already used. "
                            "Request a fresh preview and confirm again.",
                            status=409)
                if idempotency_key and tool.is_write_mode(clean):
                    # Placeholder first: a concurrent duplicate hits the
                    # unique constraint instead of double-executing;
                    # handler failure rolls the placeholder back too.
                    idem_record = McpIdempotencyRecord(
                        business_id=business_id,
                        credential_key=caller.rate_key,
                        tool_name=tool.name,
                        idempotency_key=idempotency_key,
                        request_hash=_idem_hash(clean, business_id),
                        response_body="{}")
                    db.add(idem_record); db.flush()
                result = tool.handler(ctx, clean)
                db.flush()
                if not isinstance(result, dict):
                    result = {"result": result}
                if idem_record is not None:
                    # One-time secrets (P6 key/webhook creation) are
                    # never persisted: an idempotent replay returns the
                    # metadata with the secret stripped, not re-shown.
                    stored = strip_sensitive_result(result) \
                        if tool.sensitive_result else result
                    idem_record.response_body = json.dumps(
                        stored, default=str)
                    db.flush()
        except ToolError:
            raise
        except Exception as exc:
            raise _map_handler_error(exc) from exc
        if generated_idempotency_key and isinstance(result, dict):
            result = {**result,
                      "idempotency_key": generated_idempotency_key}
        log(True, None, clean)
        return annotate_money(result)
    except PendingConfirmation:
        log(True, "confirmation_required", args)  # preview, not error
        raise
    except ToolError as exc:
        log(False, exc.code, args)
        raise
