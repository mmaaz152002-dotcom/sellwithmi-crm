"""Thin stdio -> Streamable HTTP proxy for local MCP clients
(Claude Desktop, Codex, Cursor) that only speak stdio.

    CRM_MCP_URL=https://crm.example.com/mcp \
    CRM_MCP_API_KEY=crm_live_... \
    python -m app.mcp_stdio

Reads newline-delimited JSON-RPC from stdin, forwards each message to
the CRM's POST /mcp with the API key as a bearer token, and writes the
response back as one JSON line. Notifications (no id) are forwarded
and produce no output. No direct DB access and no business logic: the
HTTP endpoint remains the single auth/toggle/audit path, so a stdio
client can do exactly what the same key could do over HTTP - one key
is bound to one business, so run one proxy instance per business.

Stdlib only. Env:
  CRM_MCP_URL      required, e.g. https://crm.example.com/mcp
  CRM_MCP_API_KEY  per-business API key (mcp / crm:* scopes), or
  CRM_MCP_TOKEN    user bearer JWT instead of a key
  CRM_MCP_TIMEOUT  seconds per request (default 60)
"""
import json, os, sys, urllib.error, urllib.request


def _post(url, token, payload, timeout):
    """POST one JSON-RPC message; returns (status, parsed_json|None)."""
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "Accept": "application/json",
                 "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, json.loads(body) if body else None
        except ValueError:
            return exc.code, None


def _error(rpc_id, message):
    return {"jsonrpc": "2.0", "id": rpc_id,
            "error": {"code": -32603, "message": message,
                      "data": {"code": "internal_error"}}}


def handle_line(line, url, token, timeout=60, post=_post):
    """One stdin line -> one stdout line (or None for notifications /
    blank lines). Never raises: transport failures become JSON-RPC
    errors so the client session survives a CRM restart."""
    line = line.strip()
    if not line:
        return None
    try:
        payload = json.loads(line)
    except ValueError:
        return json.dumps(_error(None, "Parse error"))
    if not isinstance(payload, dict):
        return json.dumps(_error(None, "Invalid Request"))
    rpc_id = payload.get("id")
    try:
        _status, response = post(url, token, payload, timeout)
    except Exception as exc:  # DNS/TLS/timeout/refused
        if rpc_id is None:
            return None
        return json.dumps(_error(
            rpc_id, f"CRM MCP endpoint unreachable: {exc}"))
    if rpc_id is None:
        return None  # notification: forwarded, no reply expected
    if not isinstance(response, dict):
        return json.dumps(_error(
            rpc_id, "CRM MCP endpoint returned no JSON-RPC response"))
    return json.dumps(response)


def main(stdin=None, stdout=None):
    url = os.environ.get("CRM_MCP_URL", "").strip()
    token = (os.environ.get("CRM_MCP_API_KEY")
             or os.environ.get("CRM_MCP_TOKEN") or "").strip()
    if not url or not token:
        print("mcp_stdio: set CRM_MCP_URL and CRM_MCP_API_KEY "
              "(or CRM_MCP_TOKEN)", file=sys.stderr)
        return 2
    try:
        timeout = float(os.environ.get("CRM_MCP_TIMEOUT", "60"))
    except ValueError:
        timeout = 60.0
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        out = handle_line(line, url, token, timeout)
        if out is not None:
            stdout.write(out + "\n")
            stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
