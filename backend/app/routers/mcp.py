"""MCP endpoints (P0 foundation + P7 resources/prompts/hardening).

- POST /mcp                 Streamable HTTP JSON-RPC (initialize,
                            tools/list, tools/call, resources/list,
                            resources/templates/list, resources/read,
                            prompts/list, prompts/get, ping), stateless.
                            Auth: per-business API key (mcp / crm:* scopes)
                            or user bearer JWT. OAuth-ready: 401 carries
                            WWW-Authenticate pointing at
                            /.well-known/oauth-protected-resource
                            (authorization server not built yet).
                            Request bodies are capped (413), malformed
                            JSON-RPC gets structured errors, never a
                            500 with details.
- /api/v1/mcp/settings|tools|usage   owner/admin control plane (7);
                            tools payload also lists resources/prompts
                            (toggle keys resource:<slug>/prompt:<name>).
- /api/v1/businesses/{id}/chat[...]  in-CRM chatbot (ai.use), same
                            registry as external MCP.
"""
import asyncio, json, math, threading, uuid
from datetime import datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from .. import ai_service, chat_service, mcp_resources
from ..api_service import MCP_PERMISSIONS, authenticate_api_key, extract_api_key
from ..audit import audit
from ..chat_service import ChatError
from ..db import get_db
from ..deps import current_user, require_permission
from ..mcp_registry import (GROUPS, GROUP_DEFAULT_ENABLED, GROUP_LABELS,
                            TIER_RANK, all_tools, get_tool,
                            mcp_tool_definition)
from ..mcp_service import (ToolError, api_key_caller, aware,
                           channel_enabled, effective_tier, execute_tool,
                           get_business_settings, get_mcp_settings,
                           redact_args, tool_enabled, upsert_tool_setting,
                           user_caller, visible_tools)
from ..models import (Business, ChatConversation, ChatMessage, McpCallLog,
                      McpToolSetting, Membership, User)
from ..security import decode_access_token

router = APIRouter(tags=["mcp"])
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "agency-crm-mcp", "version": "1.0.0"}
# P7 hardening: hard request-body cap. The largest legitimate call is
# a ledger import (5 MB file -> ~6.7 MB base64 + JSON overhead).
MAX_MCP_BODY_BYTES = 10 * 1024 * 1024


def _error_response(code, message, status, details=None):
    return JSONResponse(
        {"error": {"code": code, "message": message,
                   "details": details or {}}}, status_code=status)


# ------------------------------------------------------------ external MCP
def _authenticate(db, request):
    """API key (bound business) or user bearer JWT. Returns Caller or None."""
    if extract_api_key(request):
        key = authenticate_api_key(db, request, scope="")
        caller = api_key_caller(db, key)
        # Commit the key usage/last-used update now (P7 load
        # hardening): otherwise its write lock (SQLite) / row lock
        # (Postgres) is held for the whole tool execution and
        # concurrent calls with the same key serialize or fail with
        # "database is locked".
        db.commit()
        return caller
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        uid = decode_access_token(auth[7:].strip())
        user = db.get(User, uid) if uid else None
        if user and user.is_active:
            return user_caller(db, user, source="mcp_external")
    return None


def _rpc_error(rpc_id, code, message, status=200, data=None):
    return JSONResponse(
        {"jsonrpc": "2.0", "id": rpc_id,
         "error": {"code": code, "message": message, "data": data or {}}},
        status_code=status)


@router.get("/.well-known/oauth-protected-resource")
def oauth_protected_resource(request: Request):
    """OAuth-ready discovery placeholder: no authorization server yet;
    API keys / user JWTs are the v1 credentials (docs/MCP.md 2.2)."""
    return {"resource": "/mcp", "authorization_servers": [],
            "bearer_methods_supported": ["header"],
            "scopes_supported": ["mcp"] + [f"crm:{p}"
                                           for p in MCP_PERMISSIONS],
            "note": "OAuth 2.1 not built yet; use a per-business API key "
                    "with mcp/crm:* scopes or a user bearer token."}


@router.post("/mcp")
async def mcp_endpoint(request: Request):
    """Async shell only: cap + read the body, then run the blocking
    DB dispatch in the threadpool (P7 load hardening - an async
    endpoint doing sync SQLAlchemy serializes every client on the
    event loop and resets connections under concurrency)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() \
            and int(declared) > MAX_MCP_BODY_BYTES:
        return _rpc_error(
            None, -32000, "Request body too large", status=413,
            data={"code": "validation_failed",
                  "max_bytes": MAX_MCP_BODY_BYTES})
    raw = await request.body()
    if len(raw) > MAX_MCP_BODY_BYTES:
        return _rpc_error(
            None, -32000, "Request body too large", status=413,
            data={"code": "validation_failed",
                  "max_bytes": MAX_MCP_BODY_BYTES})
    from types import SimpleNamespace
    from starlette.concurrency import run_in_threadpool
    shim = SimpleNamespace(
        headers={k.lower(): v for k, v in request.headers.items()},
        client=request.client)
    return await run_in_threadpool(
        _mcp_dispatch, shim, raw,
        getattr(request.state, "request_id", None))


def _mcp_dispatch(request, raw, request_id):
    from ..db import SessionLocal
    db = SessionLocal()
    try:
        return _mcp_dispatch_inner(db, request, raw, request_id)
    finally:
        db.close()


def _mcp_dispatch_inner(db, request, raw, request_id):
    try:
        caller = _authenticate(db, request)
    except HTTPException as exc:
        db.rollback()
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None,
             "error": {"code": -32001, "message": str(exc.detail),
                       "data": {"code": "unauthenticated"}}},
            status_code=exc.status_code,
            headers={"WWW-Authenticate":
                     'Bearer resource_metadata='
                     '"/.well-known/oauth-protected-resource"'})
    if caller is None:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None,
             "error": {"code": -32001, "message": "Authentication required",
                       "data": {"code": "unauthenticated"}}},
            status_code=401,
            headers={"WWW-Authenticate":
                     'Bearer resource_metadata='
                     '"/.well-known/oauth-protected-resource"'})
    try:
        payload = json.loads(raw) if raw else None
    except Exception:
        db.rollback()
        return _rpc_error(None, -32700, "Parse error", status=400)
    if not isinstance(payload, dict):
        db.rollback()
        return _rpc_error(None, -32600, "Invalid Request", status=400)
    rpc_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") or {}
    if not isinstance(method, str) or not method \
            or not isinstance(params, dict) \
            or not (rpc_id is None or isinstance(rpc_id, (str, int))
                    and not isinstance(rpc_id, bool)):
        db.rollback()
        return _rpc_error(
            rpc_id if isinstance(rpc_id, (str, int)) else None,
            -32600, "Invalid Request", status=400)
    if rpc_id is None:  # notification, e.g. notifications/initialized
        db.commit()
        return Response(status_code=202)
    try:
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in PROTOCOL_VERSIONS \
                else PROTOCOL_VERSIONS[1]
            result = {"protocolVersion": version,
                      "capabilities": {
                          "tools": {"listChanged": False},
                          "resources": {"subscribe": False,
                                        "listChanged": False},
                          "prompts": {"listChanged": False}},
                      "serverInfo": SERVER_INFO}
            db.commit()
            return JSONResponse(
                {"jsonrpc": "2.0", "id": rpc_id, "result": result},
                headers={"Mcp-Session-Id": uuid.uuid4().hex})
        if method == "ping":
            db.commit()
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}
        if method == "tools/list":
            tools = [mcp_tool_definition(t) for t in visible_tools(db, caller)]
            db.commit()
            return {"jsonrpc": "2.0", "id": rpc_id,
                    "result": {"tools": tools}}
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not name:
                raise ToolError("validation_failed",
                                "name must be a string", status=422)
            if not isinstance(arguments, dict):
                raise ToolError("validation_failed",
                                "arguments must be an object", status=422)
            result = execute_tool(db, caller, name, arguments,
                                  request_id=request_id)
            db.commit()
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {
                "content": [{"type": "text",
                             "text": json.dumps(result, default=str)}],
                "structuredContent": result, "isError": False}}
        if method == "resources/list":
            resources = mcp_resources.list_resources(db, caller)
            db.commit()
            return {"jsonrpc": "2.0", "id": rpc_id,
                    "result": {"resources": resources}}
        if method == "resources/templates/list":
            templates = mcp_resources.list_resource_templates(db, caller)
            db.commit()
            return {"jsonrpc": "2.0", "id": rpc_id,
                    "result": {"resourceTemplates": templates}}
        if method == "resources/read":
            result = mcp_resources.read_resource(
                db, caller, params.get("uri"), request_id=request_id)
            db.commit()
            return {"jsonrpc": "2.0", "id": rpc_id, "result": result}
        if method == "prompts/list":
            prompts = mcp_resources.list_prompts(db, caller)
            db.commit()
            return {"jsonrpc": "2.0", "id": rpc_id,
                    "result": {"prompts": prompts}}
        if method == "prompts/get":
            result = mcp_resources.get_prompt(
                db, caller, params.get("name"),
                params.get("arguments") or {}, request_id=request_id)
            db.commit()
            return {"jsonrpc": "2.0", "id": rpc_id, "result": result}
        db.rollback()
        return _rpc_error(rpc_id, -32601, f"Method not found: {method}")
    except ToolError as exc:
        db.commit()  # persist usage/audit row for the rejection
        return _rpc_error(rpc_id, -32000, exc.message, status=exc.status,
                          data={"code": exc.code, **exc.details})
    except Exception:
        # Never leak internals (P7 fuzzing): generic error, details
        # only in server logs via the app's system-log capture.
        db.rollback()
        return _rpc_error(rpc_id, -32603, "Internal error", status=500,
                          data={"code": "internal_error"})


@router.get("/mcp")
def mcp_get_not_supported():
    """Stateless server: no SSE stream to open (Streamable HTTP GET
    is optional; clients must use POST)."""
    return _rpc_error(None, -32601,
                      "GET not supported; use POST /mcp", status=405,
                      data={"code": "validation_failed"})


# ------------------------------------------------------------- admin plane
def require_mcp_admin(user: User = Depends(current_user),
                      db: Session = Depends(get_db)) -> User:
    member = (db.query(Membership)
              .join(Business, Business.id == Membership.business_id)
              .filter(Membership.user_id == user.id,
                      Membership.role.in_(("owner", "admin")),
                      Business.deleted_at.is_(None)).first())
    if member is None:
        raise HTTPException(403, "MCP settings are owner/admin only")
    return user


def _admin_businesses(db, user) -> list:
    return (db.query(Business)
            .join(Membership, Membership.business_id == Business.id)
            .filter(Membership.user_id == user.id,
                    Membership.role.in_(("owner", "admin")),
                    Business.deleted_at.is_(None))
            .order_by(Business.name).all())


def _settings_payload(db, user) -> dict:
    settings = get_mcp_settings(db)
    businesses = []
    for business in _admin_businesses(db, user):
        row = get_business_settings(db, business.id)
        businesses.append({
            "business_id": business.id, "business_name": business.name,
            "external_enabled": row.external_enabled if row else None,
            "chatbot_enabled": row.chatbot_enabled if row else None,
            "effective_external_enabled": channel_enabled(
                db, "mcp_external", business.id, settings),
            "effective_chatbot_enabled": channel_enabled(
                db, "chatbot", business.id, settings)})
    return {"enabled": settings.enabled,
            "external_enabled": settings.external_enabled,
            "chatbot_enabled": settings.chatbot_enabled,
            "businesses": businesses}


class BusinessChannelIn(BaseModel):
    business_id: str
    external_enabled: bool | None = None
    chatbot_enabled: bool | None = None


class SettingsPatchIn(BaseModel):
    enabled: bool | None = None
    external_enabled: bool | None = None
    chatbot_enabled: bool | None = None
    businesses: list[BusinessChannelIn] | None = None


@router.get("/api/v1/mcp/settings")
def get_settings(user: User = Depends(require_mcp_admin),
                 db: Session = Depends(get_db)):
    payload = _settings_payload(db, user)
    db.commit()
    return payload


@router.patch("/api/v1/mcp/settings")
def patch_settings(body: SettingsPatchIn,
                   user: User = Depends(require_mcp_admin),
                   db: Session = Depends(get_db)):
    from ..models import McpBusinessSettings
    settings = get_mcp_settings(db)
    changes = {}
    for field in ("enabled", "external_enabled", "chatbot_enabled"):
        value = getattr(body, field)
        if value is not None and value != getattr(settings, field):
            changes[field] = {"old": getattr(settings, field), "new": value}
            setattr(settings, field, value)
    if body.businesses:
        allowed = {b.id for b in _admin_businesses(db, user)}
        for item in body.businesses:
            if item.business_id not in allowed:
                db.rollback()
                return _error_response(
                    "forbidden_permission",
                    "You do not admin that business.", 403)
            row = get_business_settings(db, item.business_id)
            if not row:
                row = McpBusinessSettings(business_id=item.business_id)
                db.add(row); db.flush()
            for field in ("external_enabled", "chatbot_enabled"):
                if field in item.model_fields_set:
                    old = getattr(row, field)
                    new = getattr(item, field)
                    if old != new:
                        changes[f"business:{item.business_id}:{field}"] = \
                            {"old": old, "new": new}
                        setattr(row, field, new)
    if changes:
        audit(db, actor_id=user.id, action="mcp.settings_changed",
              entity_type="mcp_settings", entity_id=settings.id,
              details={"changes": changes})
    payload = _settings_payload(db, user)
    db.commit()
    return payload


def _tool_usage_stats(db, days=30):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    stats = {}
    for log in db.query(McpCallLog).all():
        entry = stats.setdefault(log.tool_name,
                                 {"calls_total": 0, "calls_30d": 0,
                                  "last_used_at": None})
        entry["calls_total"] += 1
        created = aware(log.created_at)
        if created and created >= since:
            entry["calls_30d"] += 1
        if created and (entry["last_used_at"] is None
                        or created > entry["last_used_at"]):
            entry["last_used_at"] = created
    return stats


def _setting_dict(row):
    if row is None:
        return None
    return {"enabled": row.enabled, "approval_tier": row.approval_tier}


@router.get("/api/v1/mcp/tools")
def list_tools_admin(business_id: str | None = None,
                     user: User = Depends(require_mcp_admin),
                     db: Session = Depends(get_db)):
    if business_id and business_id not in {
            b.id for b in _admin_businesses(db, user)}:
        return _error_response("forbidden_permission",
                               "You do not admin that business.", 403)
    settings = get_mcp_settings(db)
    stats = _tool_usage_stats(db)
    rows = db.query(McpToolSetting).all()
    by_key = {}
    for row in rows:
        scope = "business" if row.business_id else "global"
        if row.business_id and row.business_id != business_id:
            continue
        kind = "tool" if row.tool_name else "group"
        by_key[(scope, kind, row.tool_name or row.group_name)] = row
    groups = []
    for group_name, label in GROUPS:
        group_row = by_key.get(("global", "group", group_name))
        group_business_row = by_key.get(("business", "group", group_name))
        tools = []
        for tool in all_tools():
            if tool.group != group_name:
                continue
            stat = stats.get(tool.name, {})
            tools.append({
                "name": tool.name, "group": tool.group,
                "read_write": tool.read_write, "scope": tool.scope,
                "description": tool.description,
                "input_schema": tool.input_schema,
                "default_enabled": tool.default_enabled,
                "default_approval_tier": tool.approval_tier,
                "tier_floor": tool.tier_floor,
                # Dual-mode tools (read + write actions, e.g.
                # crm_exit_reasons): write scope/tier floor apply to
                # write actions and can never be lowered below floor.
                "write_actions": list(tool.write_actions),
                "write_scope": tool.write_scope,
                "write_approval_tier": tool.write_tier,
                "write_tier_floor": tool.write_tier_floor,
                "setting": _setting_dict(
                    by_key.get(("global", "tool", tool.name))),
                "business_setting": _setting_dict(
                    by_key.get(("business", "tool", tool.name))),
                "effective_enabled": tool_enabled(db, tool, business_id),
                "effective_enabled_external": bool(
                    channel_enabled(db, "mcp_external", business_id,
                                    settings)
                    and tool_enabled(db, tool, business_id)),
                "effective_enabled_chatbot": bool(
                    channel_enabled(db, "chatbot", business_id, settings)
                    and tool_enabled(db, tool, business_id)),
                "effective_approval_tier": effective_tier(
                    db, tool, business_id),
                "last_used_at": stat["last_used_at"].isoformat()
                if stat.get("last_used_at") else None,
                "calls_30d": stat.get("calls_30d", 0),
                "calls_total": stat.get("calls_total", 0)})
        groups.append({
            "group": group_name, "label": label,
            "default_enabled": GROUP_DEFAULT_ENABLED[group_name],
            "setting": _setting_dict(group_row),
            "business_setting": _setting_dict(group_business_row),
            "tools": tools})
    def _extra(definition, kind, toggle_name, label, uri_template=None,
               arguments=None):
        stat = stats.get(toggle_name, {})
        item = {
            "name": label, "toggle_name": toggle_name, "kind": kind,
            "group": definition.group, "scope": definition.scope,
            "description": definition.description,
            "default_enabled": definition.default_enabled,
            "setting": _setting_dict(
                by_key.get(("global", "tool", toggle_name))),
            "business_setting": _setting_dict(
                by_key.get(("business", "tool", toggle_name))),
            "effective_enabled": mcp_resources._enabled(
                db, definition, business_id),
            "effective_enabled_external": bool(
                channel_enabled(db, "mcp_external", business_id,
                                settings)
                and mcp_resources._enabled(db, definition,
                                           business_id)),
            "last_used_at": stat["last_used_at"].isoformat()
            if stat.get("last_used_at") else None,
            "calls_30d": stat.get("calls_30d", 0),
            "calls_total": stat.get("calls_total", 0)}
        if uri_template:
            item["uri_template"] = uri_template
        if arguments is not None:
            item["arguments"] = arguments
        return item

    payload = {"business_id": business_id,
               "master_enabled": settings.enabled,
               "external_enabled": settings.external_enabled,
               "chatbot_enabled": settings.chatbot_enabled,
               "groups": groups,
               "resources": [
                   _extra(d, "resource", d.name, d.slug,
                          uri_template=d.uri_template)
                   for d in mcp_resources.all_resources()],
               "prompts": [
                   _extra(d, "prompt", d.toggle_name, d.name,
                          arguments=d.arguments)
                   for d in mcp_resources.all_prompts()]}
    db.commit()
    return payload


class ToolPatchIn(BaseModel):
    tool_name: str | None = None
    group: str | None = None
    business_id: str | None = None
    enabled: bool | None = None
    approval_tier: str | None = Field(default=None, max_length=20)


def _patch_tool(body: ToolPatchIn, user, db):
    if bool(body.tool_name) == bool(body.group):
        return _error_response(
            "validation_failed",
            "Provide exactly one of tool_name or group.", 422)
    tool = get_tool(body.tool_name) if body.tool_name else None
    # P7: resource:/prompt: toggle keys share this endpoint/table.
    extra = mcp_resources.get_toggle_definition(body.tool_name) \
        if body.tool_name and tool is None else None
    if body.tool_name and tool is None and extra is None:
        return _error_response("not_found",
                               f"Unknown tool: {body.tool_name}", 404)
    if body.group and body.group not in GROUP_LABELS:
        return _error_response("not_found",
                               f"Unknown group: {body.group}", 404)
    if body.business_id and body.business_id not in {
            b.id for b in _admin_businesses(db, user)}:
        return _error_response("forbidden_permission",
                               "You do not admin that business.", 403)
    if "approval_tier" in body.model_fields_set \
            and body.approval_tier is not None:
        if body.approval_tier not in TIER_RANK:
            return _error_response(
                "validation_failed",
                "approval_tier must be auto, confirm or admin-only.", 422)
        if tool and TIER_RANK[body.approval_tier] < TIER_RANK[tool.tier_floor]:
            return _error_response(
                "validation_failed",
                f"{tool.name} cannot go below its tier floor "
                f"'{tool.tier_floor}'.", 422,
                {"tier_floor": tool.tier_floor})
        if extra is not None and body.approval_tier != "auto":
            return _error_response(
                "validation_failed",
                "Resources/prompts are read-only templates; their "
                "approval tier is always auto (the tools they expand "
                "to keep their own tiers).", 422)
    enabled = body.enabled if "enabled" in body.model_fields_set else ...
    tier = body.approval_tier \
        if "approval_tier" in body.model_fields_set else ...
    row, old = upsert_tool_setting(
        db, tool_name=body.tool_name, group_name=body.group,
        business_id=body.business_id, enabled=enabled, approval_tier=tier)
    audit(db, business_id=body.business_id, actor_id=user.id,
          action="mcp.tool_setting_changed", entity_type="mcp_tool_setting",
          entity_id=row.id,
          details={"tool_name": body.tool_name, "group": body.group,
                   "business_id": body.business_id, "old": old,
                   "new": {"enabled": row.enabled,
                           "approval_tier": row.approval_tier}})
    db.commit()
    result = {"tool_name": body.tool_name, "group": body.group,
              "business_id": body.business_id,
              "setting": _setting_dict(row)}
    if tool:
        result["effective_enabled"] = tool_enabled(
            db, tool, body.business_id)
        result["effective_approval_tier"] = effective_tier(
            db, tool, body.business_id)
    if extra is not None:
        result["effective_enabled"] = mcp_resources._enabled(
            db, extra, body.business_id)
    return result


@router.patch("/api/v1/mcp/tools")
def patch_tool(body: ToolPatchIn, user: User = Depends(require_mcp_admin),
               db: Session = Depends(get_db)):
    return _patch_tool(body, user, db)


@router.patch("/api/v1/mcp/tools/{tool_name}")
def patch_tool_by_name(tool_name: str, body: ToolPatchIn,
                       user: User = Depends(require_mcp_admin),
                       db: Session = Depends(get_db)):
    body.tool_name = tool_name
    body.group = None
    return _patch_tool(body, user, db)


def _percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1,
                max(0, math.ceil(pct / 100 * len(ordered)) - 1))
    return ordered[index]


@router.get("/api/v1/mcp/usage")
def usage(days: int = Query(default=30, ge=1, le=365),
          business_id: str | None = None, tool: str | None = None,
          source: str | None = None, user_id: str | None = None,
          success: bool | None = None,
          limit: int = Query(default=50, ge=1, le=200),
          user: User = Depends(require_mcp_admin),
          db: Session = Depends(get_db)):
    admin_ids = {b.id for b in _admin_businesses(db, user)}
    if business_id and business_id not in admin_ids:
        return _error_response("forbidden_permission",
                               "You do not admin that business.", 403)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    logs = [log for log in db.query(McpCallLog)
            .order_by(McpCallLog.created_at.desc()).limit(100000).all()
            if aware(log.created_at) >= since
            and (log.business_id is None or log.business_id in admin_ids)
            and (not business_id or log.business_id == business_id)
            and (not tool or log.tool_name == tool)
            and (not source or log.source == source)
            and (not user_id or log.user_id == user_id)
            and (success is None or log.success == success)]
    business_names = {b.id: b.name for b in db.query(Business).all()}
    user_names = {u.id: u.name for u in db.query(User).all()}

    def aggregate(key_fn, label_fn):
        buckets = {}
        for log in logs:
            key = key_fn(log)
            bucket = buckets.setdefault(key, {
                **label_fn(key), "calls": 0, "success": 0, "errors": 0,
                "_latencies": [], "last_used_at": None})
            bucket["calls"] += 1
            bucket["success" if log.success else "errors"] += 1
            bucket["_latencies"].append(log.latency_ms or 0)
            created = aware(log.created_at)
            if bucket["last_used_at"] is None \
                    or created > bucket["last_used_at"]:
                bucket["last_used_at"] = created
        out = []
        for bucket in buckets.values():
            latencies = bucket.pop("_latencies")
            bucket["success_rate"] = round(
                bucket["success"] / bucket["calls"], 4) \
                if bucket["calls"] else None
            bucket["avg_latency_ms"] = round(
                sum(latencies) / len(latencies), 1) if latencies else None
            bucket["p95_latency_ms"] = _percentile(latencies, 95)
            bucket["last_used_at"] = bucket["last_used_at"].isoformat() \
                if bucket["last_used_at"] else None
            out.append(bucket)
        return sorted(out, key=lambda b: -b["calls"])

    latencies = [log.latency_ms or 0 for log in logs]
    successes = sum(1 for log in logs if log.success)
    by_day = aggregate(
        lambda log: aware(log.created_at).date().isoformat(),
        lambda key: {"date": key})
    by_day.sort(key=lambda b: b["date"])
    recent = []
    for log in logs[:limit]:
        try:
            args = json.loads(log.args_summary or "{}")
        except ValueError:
            args = {}
        recent.append({
            "id": log.id, "source": log.source, "tool": log.tool_name,
            "kind": ("resource" if log.tool_name.startswith("resource:")
                     else "prompt"
                     if log.tool_name.startswith("prompt:") else "tool"),
            "group": log.group_name, "business_id": log.business_id,
            "business_name": business_names.get(log.business_id),
            "user_id": log.user_id,
            "user_name": user_names.get(log.user_id),
            "api_key_id": log.api_key_id, "success": log.success,
            "error_code": log.error_code,
            "approval_tier": log.approval_tier,
            "latency_ms": log.latency_ms, "args_summary": args,
            "created_at": aware(log.created_at).isoformat()})
    return {
        "range": {"days": days, "from": since.isoformat(),
                  "to": datetime.now(timezone.utc).isoformat()},
        "totals": {"calls": len(logs), "success": successes,
                   "errors": len(logs) - successes,
                   "success_rate": round(successes / len(logs), 4)
                   if logs else None,
                   "avg_latency_ms": round(
                       sum(latencies) / len(latencies), 1)
                   if latencies else None,
                   "p50_latency_ms": _percentile(latencies, 50),
                   "p95_latency_ms": _percentile(latencies, 95),
                   "last_used_at": aware(logs[0].created_at).isoformat()
                   if logs else None},
        "by_tool": aggregate(
            lambda log: log.tool_name,
            lambda key: {"tool": key,
                         "kind": ("resource"
                                  if key.startswith("resource:")
                                  else "prompt"
                                  if key.startswith("prompt:")
                                  else "tool")}),
        "by_user": aggregate(lambda log: log.user_id,
                             lambda key: {"user_id": key,
                                          "user_name": user_names.get(key)}),
        "by_business": aggregate(
            lambda log: log.business_id,
            lambda key: {"business_id": key,
                         "business_name": business_names.get(key)}),
        "by_source": aggregate(lambda log: log.source,
                               lambda key: {"source": key}),
        "by_error_code": aggregate(
            lambda log: log.error_code,
            lambda key: {"error_code": key}),
        "by_day": by_day,
        "recent_logs": recent}


# ------------------------------------------------------------------ chatbot
class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: str | None = None


class ChatConfirmIn(BaseModel):
    id: str | None = None
    confirmation_id: str | None = None
    conversation_id: str | None = None
    approve: bool


def _chat_error(exc):
    if isinstance(exc, ChatError):
        return _error_response(exc.code, exc.message, exc.status)
    if isinstance(exc, ai_service.AiError):
        code = "not_configured" if isinstance(
            exc, ai_service.AiNotConfigured) else "ai_error"
        return _error_response(code, str(exc), exc.status)
    raise exc


@router.post("/api/v1/businesses/{business_id}/chat")
def chat(business_id: str, body: ChatIn,
         membership: Membership = Depends(require_permission("ai.use")),
         user: User = Depends(current_user),
         db: Session = Depends(get_db)):
    try:
        result = chat_service.send_message(
            db, user, business_id, body.message, body.conversation_id)
    except (ChatError, ai_service.AiError) as exc:
        db.commit()  # keep usage logs written before the failure
        return _chat_error(exc)
    db.commit()
    return result


def _chat_stream(db, user_id, run):
    """Run a chat turn in a worker thread, streaming status events as
    SSE: status/tool_result events live, then one final (or error)."""
    bind = db.get_bind()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def emit(event):
        loop.call_soon_threadsafe(queue.put_nowait, event)

    def worker():
        session = sessionmaker(bind=bind, autoflush=False,
                               autocommit=False)()
        try:
            user = session.get(User, user_id)
            result = run(session, user, emit)
            session.commit()
            emit({"type": "final", "response": result})
        except (ChatError, ai_service.AiError) as exc:
            session.commit()  # keep usage logs
            code = exc.code if isinstance(exc, ChatError) else (
                "not_configured" if isinstance(
                    exc, ai_service.AiNotConfigured) else "ai_error")
            emit({"type": "error", "code": code, "message": str(exc),
                  "status": exc.status})
        except Exception:
            session.rollback()
            emit({"type": "error", "code": "internal_error",
                  "message": "Chat failed unexpectedly.", "status": 500})
        finally:
            session.close()
            emit(None)

    threading.Thread(target=worker, daemon=True).start()

    async def events():
        while True:
            event = await queue.get()
            if event is None:
                break
            yield f"data: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(
        events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache",
                 "X-Accel-Buffering": "no"})


@router.post("/api/v1/businesses/{business_id}/chat/stream")
async def chat_stream(business_id: str, body: ChatIn,
                      membership: Membership = Depends(
                          require_permission("ai.use")),
                      user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    return _chat_stream(db, user.id, lambda session, usr, emit:
                        chat_service.send_message(
                            session, usr, business_id, body.message,
                            body.conversation_id, on_event=emit))


@router.post("/api/v1/businesses/{business_id}/chat/confirm/stream")
async def chat_confirm_stream(business_id: str, body: ChatConfirmIn,
                              membership: Membership = Depends(
                                  require_permission("ai.use")),
                              user: User = Depends(current_user),
                              db: Session = Depends(get_db)):
    confirmation_id = body.confirmation_id or body.id
    if not confirmation_id:
        return _error_response("validation_failed",
                               "id (confirmation id) is required.", 422)
    return _chat_stream(db, user.id, lambda session, usr, emit:
                        chat_service.confirm(
                            session, usr, business_id, confirmation_id,
                            body.approve, body.conversation_id,
                            on_event=emit))


@router.post("/api/v1/businesses/{business_id}/chat/confirm")
def chat_confirm(business_id: str, body: ChatConfirmIn,
                 membership: Membership = Depends(
                     require_permission("ai.use")),
                 user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    confirmation_id = body.confirmation_id or body.id
    if not confirmation_id:
        return _error_response("validation_failed",
                               "id (confirmation id) is required.", 422)
    try:
        result = chat_service.confirm(
            db, user, business_id, confirmation_id, body.approve,
            body.conversation_id)
    except (ChatError, ai_service.AiError) as exc:
        db.commit()
        return _chat_error(exc)
    db.commit()
    return result


@router.get("/api/v1/businesses/{business_id}/chat/conversations")
def chat_conversations(business_id: str,
                       membership: Membership = Depends(
                           require_permission("ai.use")),
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    rows = (db.query(ChatConversation)
            .filter_by(business_id=business_id, user_id=user.id)
            .order_by(ChatConversation.updated_at.desc()).limit(100).all())
    return {"items": [chat_service.serialize_conversation(r) for r in rows]}


def _own_conversation(db, business_id, user, conversation_id):
    conv = db.query(ChatConversation).filter_by(
        id=conversation_id, business_id=business_id,
        user_id=user.id).first()
    if not conv:
        raise HTTPException(404, "Conversation not found")
    return conv


@router.get("/api/v1/businesses/{business_id}/chat/conversations/{conversation_id}")
def chat_conversation(business_id: str, conversation_id: str,
                      membership: Membership = Depends(
                          require_permission("ai.use")),
                      user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    conv = _own_conversation(db, business_id, user, conversation_id)
    messages = (db.query(ChatMessage)
                .filter_by(conversation_id=conv.id)
                .order_by(ChatMessage.created_at, ChatMessage.id).all())
    return {**chat_service.serialize_conversation(conv),
            "messages": [chat_service.serialize_message(m)
                         for m in messages]}


@router.get("/api/v1/businesses/{business_id}/chat/conversations/{conversation_id}/messages")
def chat_messages(business_id: str, conversation_id: str,
                  membership: Membership = Depends(
                      require_permission("ai.use")),
                  user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    conv = _own_conversation(db, business_id, user, conversation_id)
    messages = (db.query(ChatMessage)
                .filter_by(conversation_id=conv.id)
                .order_by(ChatMessage.created_at, ChatMessage.id).all())
    return {"conversation_id": conv.id,
            "items": [chat_service.serialize_message(m) for m in messages]}
