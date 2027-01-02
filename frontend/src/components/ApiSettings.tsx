import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";

const SCOPES = ["contacts:read", "contacts:write", "companies:read",
  "companies:write", "deals:read", "deals:write", "events:write", "finance:read",
  // MCP client scopes (docs/MCP-CLIENTS.md): bundles expand server-side
  // to crm:<permission> scopes capped by your role; "mcp" = every tool
  // you could use in this business. Start read-only.
  "read-only", "sales", "full", "mcp"];
const EVENTS = ["contact.created", "contact.updated", "contact.deleted",
  "deal.stage_changed", "deal.won", "deal.lost", "payment.succeeded",
  "payment.failed", "reply.received", "form.submitted"];

export function ApiSettingsSection({ businessId, businessName }:
  { businessId?: string; businessName?: string }) {
  const qc = useQueryClient();
  const [msg, setMsg] = useState("");
  const [shownSecret, setShownSecret] = useState("");
  const [keyName, setKeyName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["contacts:read", "contacts:write", "events:write"]);
  const [ipAllow, setIpAllow] = useState("");
  const [rateLimit, setRateLimit] = useState(300);
  const [hookName, setHookName] = useState("");
  const [hookUrl, setHookUrl] = useState("");
  const [hookEvents, setHookEvents] = useState<string[]>(["contact.created", "deal.won", "reply.received"]);
  const [openDeliveries, setOpenDeliveries] = useState<string>("");

  const keys = useQuery({
    queryKey: ["api-keys", businessId],
    queryFn: () => api.get<any>(`/api/v1/businesses/${businessId}/api-keys`),
    enabled: !!businessId, retry: false,
  });
  const hooks = useQuery({
    queryKey: ["webhooks", businessId],
    queryFn: () => api.get<any>(`/api/v1/businesses/${businessId}/webhooks`),
    enabled: !!businessId, retry: false,
  });
  const usage = useQuery({
    queryKey: ["api-usage", businessId],
    queryFn: () => api.get<any>(`/api/v1/businesses/${businessId}/api-usage`),
    enabled: !!businessId, retry: false,
  });
  const deliveries = useQuery({
    queryKey: ["webhook-deliveries", businessId, openDeliveries],
    queryFn: () => api.get<any>(
      `/api/v1/businesses/${businessId}/webhooks/${openDeliveries}/deliveries`),
    enabled: !!businessId && !!openDeliveries, retry: false,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["api-keys", businessId] });
    qc.invalidateQueries({ queryKey: ["webhooks", businessId] });
    qc.invalidateQueries({ queryKey: ["api-usage", businessId] });
    qc.invalidateQueries({ queryKey: ["webhook-deliveries", businessId] });
  };
  const fail = (e: any) => setMsg(e.message || "Request failed");

  const createKey = useMutation({
    mutationFn: () => api.post<any>(`/api/v1/businesses/${businessId}/api-keys`, {
      name: keyName, scopes,
      ip_allowlist: ipAllow.split(",").map(s => s.trim()).filter(Boolean),
      rate_limit_per_minute: rateLimit,
    }),
    onSuccess: (d) => {
      setKeyName(""); setShownSecret(d.api_key);
      setMsg("API key created. Copy it now - it will not be shown again.");
      invalidate();
    },
    onError: fail,
  });
  const createHook = useMutation({
    mutationFn: () => api.post<any>(`/api/v1/businesses/${businessId}/webhooks`, {
      name: hookName, url: hookUrl, events: hookEvents,
    }),
    onSuccess: (d) => {
      setHookName(""); setHookUrl(""); setShownSecret(d.secret);
      setMsg("Webhook created. Copy the signing secret now - it will not be shown again.");
      invalidate();
    },
    onError: fail,
  });

  if (!businessId) return null;
  if (keys.isError) return (
    <section className="card p-5">
      <h2 className="font-semibold">API &amp; webhooks</h2>
      <p className="text-sm text-[#777] mt-2">
        Requires the api_keys.manage permission (owner/admin).
      </p>
    </section>
  );

  const toggle = (list: string[], set: (v: string[]) => void, value: string) =>
    set(list.includes(value) ? list.filter(v => v !== value) : [...list, value]);

  const curlExample = [
    `# Sync contacts into ${businessName || "this business"} (key only works for this business)`,
    `curl -X POST "$CRM_URL/api/public/v1/contacts/bulk-upsert" \\`,
    `  -H "Authorization: Bearer <YOUR_API_KEY>" \\`,
    `  -H "Content-Type: application/json" \\`,
    `  -H "Idempotency-Key: sync-2027-01-01-001" \\`,
    `  -d '{"contacts":[{"external_id":"mosque-1","external_source":"khutbif-app",`,
    `       "first_name":"Ahmed","email":"ahmed@mosque.example",`,
    `       "tag_names":["Mosque"],"lifecycle_stage":"lead"}]}'`,
    ``,
    `# Track a product event (timeline + automation trigger)`,
    `curl -X POST "$CRM_URL/api/public/v1/events/track" \\`,
    `  -H "Authorization: Bearer <YOUR_API_KEY>" -H "Content-Type: application/json" \\`,
    `  -d '{"event_name":"trial_started","contact_external_id":"mosque-1",`,
    `       "contact_external_source":"khutbif-app","properties":{"plan":"majlis"}}'`,
  ].join("\n");

  return (
    <section className="card p-5 space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold">API &amp; webhooks — {businessName || ""}</h2>
          <p className="text-sm text-[#555]">
            Per-business API keys for contact sync and MCP clients
            (Claude/Codex — scopes <span className="font-mono text-xs">read-only</span>,{" "}
            <span className="font-mono text-xs">sales</span>,{" "}
            <span className="font-mono text-xs">full</span>,{" "}
            <span className="font-mono text-xs">mcp</span>; see docs/MCP-CLIENTS.md).
            A key can only access this business. Full reference:{" "}
            <span className="font-mono text-xs">/docs</span> (OpenAPI,
            tag <span className="font-mono text-xs">public-api</span>).
          </p>
        </div>
        {usage.data && (
          <div className="flex gap-2 text-xs">
            <span className="bg-[#E3FAF5] rounded-full px-3 py-1.5 font-semibold">
              {usage.data.api_keys.active} active keys · {usage.data.api_keys.total_requests} requests
            </span>
            <span className="bg-[#E3FAF5] rounded-full px-3 py-1.5 font-semibold">
              {usage.data.webhooks.active} webhooks · {usage.data.webhooks.succeeded} delivered · {usage.data.webhooks.failed} failed
            </span>
          </div>
        )}
      </div>

      {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">{msg}</p>}
      {shownSecret && (
        <div className="bg-[#2E2E2E] text-white rounded-xl px-4 py-3">
          <p className="text-xs font-semibold text-[#7EE2B8]">
            Shown once — copy and store it securely now:
          </p>
          <div className="flex items-center gap-2 mt-1">
            <code className="text-xs break-all flex-1">{shownSecret}</code>
            <button className="btn-primary shrink-0" onClick={() => {
              navigator.clipboard?.writeText(shownSecret); setMsg("Copied to clipboard.");
            }}>Copy</button>
            <button className="text-xs font-semibold shrink-0"
              onClick={() => setShownSecret("")}>Hide</button>
          </div>
        </div>
      )}

      <div className="grid lg:grid-cols-2 gap-5">
        <div>
          <h3 className="font-semibold text-sm">API keys</h3>
          <ul className="mt-2 space-y-2">
            {(keys.data?.data || []).map((k: any) => (
              <li key={k.id} className="border border-[#E5E7EB] rounded-xl px-3 py-2 text-sm">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{k.name}{" "}
                    <span className="font-mono text-xs text-[#777]">{k.prefix}…</span>
                  </span>
                  <span className={k.is_active
                    ? "text-[#007A38] font-semibold text-xs"
                    : "text-[#DC2626] font-semibold text-xs"}>
                    {k.revoked_at ? "revoked" : k.is_active ? "active" : "expired"}
                  </span>
                </div>
                <p className="text-xs text-[#777] mt-1">
                  {k.scopes.join(", ")} · {k.usage_count} requests
                  {k.last_used_at ? ` · last used ${new Date(k.last_used_at).toLocaleString()}` : " · never used"}
                  {k.ip_allowlist?.length ? ` · IPs: ${k.ip_allowlist.join(", ")}` : ""}
                </p>
                {k.is_active && (
                  <div className="flex gap-3 mt-1.5">
                    <button className="text-xs font-semibold" onClick={() =>
                      api.post<any>(`/api/v1/businesses/${businessId}/api-keys/${k.id}/rotate`)
                        .then(d => { setShownSecret(d.api_key); setMsg("Key rotated. Old key revoked."); invalidate(); })
                        .catch(fail)}>Rotate</button>
                    <button className="text-xs font-semibold text-[#DC2626]" onClick={() =>
                      api.post(`/api/v1/businesses/${businessId}/api-keys/${k.id}/revoke`)
                        .then(() => { setMsg("Key revoked."); invalidate(); }).catch(fail)}>
                      Revoke</button>
                  </div>
                )}
              </li>
            ))}
            {(keys.data?.data || []).length === 0 &&
              <li className="text-sm text-[#777]">No API keys yet for this business.</li>}
          </ul>
          <form className="mt-3 space-y-2" onSubmit={e => { e.preventDefault(); createKey.mutate(); }}>
            <input className="input" placeholder="Key name (e.g. Khutbif app sync)"
              value={keyName} onChange={e => setKeyName(e.target.value)} required />
            <div className="flex flex-wrap gap-1.5">
              {SCOPES.map(s => (
                <button type="button" key={s}
                  onClick={() => toggle(scopes, setScopes, s)}
                  className={`text-xs rounded-full px-2.5 py-1 font-semibold ${scopes.includes(s)
                    ? "bg-[#00B14F] text-white" : "bg-[#F0F0F0] text-[#555]"}`}>{s}</button>
              ))}
            </div>
            <div className="flex gap-2">
              <input className="input flex-1" placeholder="IP allowlist, comma-separated (optional)"
                value={ipAllow} onChange={e => setIpAllow(e.target.value)} />
              <input className="input w-28" type="number" min={1} max={100000}
                title="Rate limit per minute" value={rateLimit}
                onChange={e => setRateLimit(Number(e.target.value))} />
            </div>
            <button className="btn-primary" disabled={createKey.isPending || scopes.length === 0}>
              Create API key</button>
          </form>
        </div>

        <div>
          <h3 className="font-semibold text-sm">Outgoing webhooks</h3>
          <ul className="mt-2 space-y-2">
            {(hooks.data?.data || []).map((w: any) => (
              <li key={w.id} className="border border-[#E5E7EB] rounded-xl px-3 py-2 text-sm">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{w.name}</span>
                  <span className={w.is_active
                    ? "text-[#007A38] font-semibold text-xs"
                    : "text-[#DC2626] font-semibold text-xs"}>
                    {w.is_active ? "active" : "inactive"}
                  </span>
                </div>
                <p className="text-xs text-[#777] mt-1 break-all">{w.url}</p>
                <p className="text-xs text-[#777]">
                  {w.events.join(", ")} · secret {w.secret_prefix}…
                  {w.consecutive_failures ? ` · ${w.consecutive_failures} consecutive failures` : ""}
                  {w.disabled_reason ? ` · ${w.disabled_reason}` : ""}
                </p>
                <div className="flex flex-wrap gap-3 mt-1.5">
                  <button className="text-xs font-semibold" onClick={() =>
                    api.post<any>(`/api/v1/businesses/${businessId}/webhooks/${w.id}/test`)
                      .then(d => { setMsg(`Test delivery: ${d.status}${d.last_error ? ` (${d.last_error})` : ""}`); invalidate(); })
                      .catch(fail)}>Send test</button>
                  <button className="text-xs font-semibold"
                    onClick={() => setOpenDeliveries(openDeliveries === w.id ? "" : w.id)}>
                    {openDeliveries === w.id ? "Hide deliveries" : "Deliveries"}</button>
                  <button className="text-xs font-semibold" onClick={() =>
                    api.patch(`/api/v1/businesses/${businessId}/webhooks/${w.id}`,
                      { is_active: !w.is_active })
                      .then(() => { setMsg(w.is_active ? "Webhook paused." : "Webhook activated."); invalidate(); })
                      .catch(fail)}>{w.is_active ? "Pause" : "Activate"}</button>
                  <button className="text-xs font-semibold" onClick={() =>
                    api.post<any>(`/api/v1/businesses/${businessId}/webhooks/${w.id}/rotate-secret`)
                      .then(d => { setShownSecret(d.secret); setMsg("Webhook secret rotated."); invalidate(); })
                      .catch(fail)}>Rotate secret</button>
                  <button className="text-xs font-semibold text-[#DC2626]" onClick={() =>
                    api.del(`/api/v1/businesses/${businessId}/webhooks/${w.id}`)
                      .then(() => { setMsg("Webhook deleted."); invalidate(); }).catch(fail)}>
                    Delete</button>
                </div>
                {openDeliveries === w.id && (
                  <ul className="mt-2 space-y-1 text-xs">
                    {(deliveries.data?.data || []).map((d: any) => (
                      <li key={d.id} className="flex items-center justify-between gap-2 bg-[#F7F7F7] rounded-lg px-2 py-1.5">
                        <span>
                          <span className="font-semibold">{d.event_type}</span>{" "}
                          {d.status} · attempts {d.attempts}
                          {d.last_status_code ? ` · HTTP ${d.last_status_code}` : ""}
                          {d.last_error ? ` · ${d.last_error}` : ""}
                        </span>
                        {d.status !== "succeeded" && (
                          <button className="font-semibold shrink-0" onClick={() =>
                            api.post(`/api/v1/businesses/${businessId}/webhooks/${w.id}/deliveries/${d.id}/retry`)
                              .then(() => { setMsg("Delivery retried."); invalidate(); }).catch(fail)}>
                            Retry</button>
                        )}
                      </li>
                    ))}
                    {(deliveries.data?.data || []).length === 0 &&
                      <li className="text-[#777]">No deliveries yet.</li>}
                  </ul>
                )}
              </li>
            ))}
            {(hooks.data?.data || []).length === 0 &&
              <li className="text-sm text-[#777]">No webhooks yet for this business.</li>}
          </ul>
          <form className="mt-3 space-y-2" onSubmit={e => { e.preventDefault(); createHook.mutate(); }}>
            <input className="input" placeholder="Webhook name (e.g. n8n automation)"
              value={hookName} onChange={e => setHookName(e.target.value)} required />
            <input className="input" placeholder="https://your-server.example/webhook"
              value={hookUrl} onChange={e => setHookUrl(e.target.value)} required />
            <div className="flex flex-wrap gap-1.5">
              {EVENTS.map(ev => (
                <button type="button" key={ev}
                  onClick={() => toggle(hookEvents, setHookEvents, ev)}
                  className={`text-xs rounded-full px-2.5 py-1 font-semibold ${hookEvents.includes(ev)
                    ? "bg-[#00B14F] text-white" : "bg-[#F0F0F0] text-[#555]"}`}>{ev}</button>
              ))}
            </div>
            <button className="btn-primary" disabled={createHook.isPending || hookEvents.length === 0}>
              Create webhook</button>
          </form>
        </div>
      </div>

      <div>
        <h3 className="font-semibold text-sm">API examples</h3>
        <pre className="mt-2 bg-[#2E2E2E] text-[#E3FAF5] text-xs rounded-xl p-4 overflow-x-auto whitespace-pre">
          {curlExample}
        </pre>
        <p className="text-xs text-[#777] mt-2">
          Auth: <span className="font-mono">Authorization: Bearer &lt;key&gt;</span> or{" "}
          <span className="font-mono">X-API-Key</span>. Sync pull:{" "}
          <span className="font-mono">GET /api/public/v1/contacts?updated_since=…&amp;cursor=…</span>,
          deletions: <span className="font-mono">GET /api/public/v1/sync/tombstones?since=…</span>.
          Webhooks are signed: verify{" "}
          <span className="font-mono">X-CRM-Signature = sha256=HMAC_SHA256(secret, timestamp + "." + body)</span>{" "}
          with <span className="font-mono">X-CRM-Timestamp</span>.
        </p>
      </div>
    </section>
  );
}
