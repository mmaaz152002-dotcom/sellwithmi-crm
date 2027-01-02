# MCP-CLIENTS.md — Connect Claude / Codex / ChatGPT to the CRM

The CRM exposes one MCP endpoint with **124 tools, 8 resources and
5 prompts** (design: [`docs/MCP.md`](MCP.md)). This guide is the
copy-paste setup. Replace `https://crm.example.com` with your CRM's
public URL everywhere (the Easypanel/hosted URL you log in to); the
endpoint is always:

```text
https://crm.example.com/mcp
```

## Before any client: the two switches that must both be on

Nothing is exposed until an owner/admin does both of these. If a
client connects but sees **zero tools**, one of them is missing.

1. **Enable MCP** — Settings → **MCP** tab (All Businesses context,
   owner/admin only): turn the **master switch** on, leave the
   external channel on, and check the tool groups you want are
   enabled. Reporting/Contacts/Deals/Email/Inbox/Automations/
   Finance/Projects default on; **Admin and System tools default
   OFF** and each one must be enabled individually — leave them off
   unless you specifically need them.
2. **Create a scoped API key** — select the business, then
   Settings → General → **API & webhooks** → API keys. Name it for
   the client (e.g. `Claude Desktop - Khutbif`), pick scopes, create,
   and copy the key immediately (shown once, `crm_live_...`).

### Scopes: start read-only

A key is bound to **one business** and can never see another. Scopes
cap what the key may call, on top of your own role in that business:

| Scope chip | What it grants |
|---|---|
| `read-only` | Every `*.view` permission you hold. **Start here.** |
| `sales` | Contacts/deals/products/email/inbox/automations/projects view+edit+send, no finance. |
| `full` | Every permission you hold (bundles expand at creation, capped by your role). |
| `mcp` | Every MCP tool you could use in that business (same reach as `full` for MCP; prefer a bundle). |

Fine-grained `crm:<permission>` scopes (e.g. `crm:finance.view`) can
be set via the API (`POST /api/v1/businesses/{id}/api-keys`) or the
`crm_manage_api_key` MCP tool. Optional hardening on the key: IP
allowlist (CIDR), per-key rate limit, expiry.

Safety rails that apply no matter the client: send/launch/publish/
bulk/destructive tools are **confirm-tier** (the server returns an
exact preview + a single-use token; nothing runs until confirmed),
rate limits are reads 120/min, writes 30/min, sends 5/min, bulk
2/min per credential, and every call is audit/usage-logged in
Settings → MCP → Usage (resource/prompt calls are tagged as such).

## Claude Desktop (local, stdio proxy)

Claude Desktop speaks stdio, so use the thin proxy shipped in
`backend/app/mcp_stdio.py` (stdlib only, forwards to the HTTP
endpoint — no direct DB access). It needs Python 3 and a checkout of
this repo's `backend/` folder on your PC. One proxy instance = one
business (one key); add a second server entry with a second key for
another business.

Edit `claude_desktop_config.json` (Claude Desktop → Settings →
Developer → Edit Config):

```json
{
  "mcpServers": {
    "agency-crm-khutbif": {
      "command": "python",
      "args": ["-m", "app.mcp_stdio"],
      "cwd": "C:\\path\\to\\agency-crm-app\\backend",
      "env": {
        "CRM_MCP_URL": "https://crm.example.com/mcp",
        "CRM_MCP_API_KEY": "crm_live_REPLACE_ME"
      }
    }
  }
}
```

Restart Claude Desktop. The tools/resources/prompts appear under the
connectors/tools menu; try the `weekly_report` prompt first and
check the numbers against the dashboard.

## Claude.ai (hosted custom connector) — unverified

Claude.ai custom connectors (Settings → Connectors → Add custom
connector) connect to a remote MCP URL and authenticate with OAuth.
**This CRM does not have an OAuth authorization server yet** (the
`/.well-known/oauth-protected-resource` document is a placeholder),
and hosted connectors generally cannot send a static API-key header,
so this path is **not verified and likely will not authenticate**
until OAuth is built. Use Claude Desktop (above) or Codex (below)
with an API key. If your Claude plan/client does offer a bearer-token
or header field, the endpoint is `https://crm.example.com/mcp` with
header `Authorization: Bearer crm_live_...`.

## Codex (local CLI / IDE)

Codex supports streamable-HTTP MCP servers directly — no proxy
needed. In `~/.codex/config.toml`:

```toml
[mcp_servers.agency-crm-khutbif]
url = "https://crm.example.com/mcp"
bearer_token_env_var = "CRM_MCP_API_KEY"
```

Set the key in your environment (never commit it):

```bash
export CRM_MCP_API_KEY="crm_live_REPLACE_ME"   # PowerShell: $env:CRM_MCP_API_KEY="crm_live_REPLACE_ME"
codex mcp list   # should show agency-crm-khutbif
```

One server entry per business (separate key + env var each, e.g.
`CRM_MCP_API_KEY_SELLWITHMI`). If your Codex version only supports
stdio servers, use the proxy instead:

```toml
[mcp_servers.agency-crm-khutbif]
command = "python"
args = ["-m", "app.mcp_stdio"]
cwd = "/path/to/agency-crm-app/backend"
env = { CRM_MCP_URL = "https://crm.example.com/mcp", CRM_MCP_API_KEY = "crm_live_REPLACE_ME" }
```

## ChatGPT (hosted connector / developer mode) — unverified

ChatGPT's MCP support (Settings → Connectors, developer mode on
eligible plans) connects to a remote MCP server URL and expects
OAuth or no auth. Same limitation as Claude.ai: **no OAuth server in
the CRM yet, so this is unverified and likely blocked** until OAuth
lands. Do not expose the endpoint with no auth to work around it —
unauthenticated requests are rejected by design. Use Codex or
Claude Desktop with a scoped key meanwhile.

## What to try first (read-only key)

- Prompt `weekly_report` — dashboard + funnel + revenue + email +
  stuck deals, numbers from the DB only.
- Resource `crm://me/permissions` — confirms which business/role/
  scopes the credential actually has (best first debugging step).
- Resource `crm://business/{id}/schema` — custom fields, lifecycle
  stages, currency/timezone for that business.
- "Which deals are stuck with no next step?" (`crm_stuck_deals`).

Then, if you want writes, create a **second** key with `sales` (or
`full`) scopes instead of widening the read-only one, and keep the
confirm previews on: the client must show you the preview before
anything sends/launches/publishes.

## Revoking access

- **One client:** Settings → API & webhooks → **Revoke** (or Rotate)
  that key. Takes effect immediately.
- **Everything:** Settings → MCP → master switch off. Tools,
  resources and prompts vanish from listing and direct calls are
  rejected `tool_disabled`; usage history is kept.
- **One tool/group/business:** toggle it in Settings → MCP (global
  or per-business override).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `401 unauthenticated` | Wrong/revoked/expired key, or key not sent as `Authorization: Bearer <key>` (or `X-API-Key`). Recreate the key and copy it exactly. |
| Connects, zero tools | Master switch off, external channel off, or every group disabled in Settings → MCP. Also: a read-only key only lists tools its scopes + your role allow. |
| `tool_disabled` | An admin disabled that tool/group/resource/prompt (globally or for that business), or the master switch is off. Re-enable in Settings → MCP. |
| `forbidden_scope` | The key's scopes don't include the tool's `crm:<permission>`. Create a key with a wider bundle — scopes can't be edited on an existing key. |
| `forbidden_permission` | Your role in that business lacks the permission (scopes never grant beyond your role), or an admin-only tool was called with an API key (keys can never satisfy admin-only). |
| `not_found` for a business/resource | The key is bound to a different business, or the id doesn't exist. Cross-business ids deliberately look identical to missing ones. |
| `rate_limited` (429) | Per-credential budget hit (reads 120/min, writes 30/min, sends 5/min, bulk 2/min) or the key's own rate limit. Wait for `retry_after_seconds`; batch less aggressively. |
| `confirmation_required` | Normal: the tool is confirm-tier. Review the preview, then re-call with the `confirmation_token` (single-use, expires in 10 minutes, bound to the exact payload). |
| `confirmation_expired` | Token expired or already used. Re-call without a token to get a fresh preview. |
| Client can't connect at all | URL must be the public HTTPS CRM URL + `/mcp`; plain HTTP only works on localhost. Check the CRM is up and the proxy env vars are set (stdio). |

## Load check (optional, your own deployment)

```bash
CRM_MCP_API_KEY=crm_live_... python3 scripts/mcp_load_test.py \
    --url https://crm.example.com/mcp --concurrency 5 --requests 50
```

Read-only mix by default; reports p50/p95 and error codes. Bursts
above the read budget measure the rate limiter (reported as
`rate_limited`), which is expected behavior.
