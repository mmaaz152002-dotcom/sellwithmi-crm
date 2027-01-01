import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  Cloud, KeyRound, Mail, Pencil, Plus, Send, Server, ShieldCheck,
  Trash2, Users, X,
} from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import {
  DnsCheckResult, EmailActionResult, EmailAssignment, EmailConnection,
  EmailConnectionsData, EmailIdentity, EmailProvider, EmailPurpose,
  errText, errorStatus, hasAdminRole, useAvailableIdentities,
} from "../lib/email";

/* Settings -> Email / SMTP. Owner/Admin manage connections, identities and
   assignments; everyone else sees only identities assigned to them.
   Secrets are write-only (blank on edit keeps the stored value). */

const PROVIDERS: { id: EmailProvider; label: string; hint: string }[] = [
  { id: "smtp", label: "Simple SMTP", hint: "Any SMTP server with username + password" },
  { id: "ses_smtp", label: "Amazon SES SMTP", hint: "SES SMTP credentials for a region" },
  { id: "ses_api", label: "Amazon SES API", hint: "AWS access key + secret, no SMTP" },
];
const providerLabel = (p: EmailProvider) =>
  PROVIDERS.find(x => x.id === p)?.label ?? p;

const SES_REGIONS = [
  "us-east-1", "us-east-2", "us-west-1", "us-west-2", "ca-central-1",
  "eu-west-1", "eu-west-2", "eu-west-3", "eu-central-1", "eu-north-1",
  "ap-south-1", "ap-southeast-1", "ap-southeast-2", "ap-northeast-1",
  "sa-east-1", "af-south-1", "me-central-1",
];

const healthBadge = (s: string | null | undefined) => {
  const v = (s ?? "").toLowerCase();
  if (["ok", "healthy", "active", "pass", "valid", "verified"].includes(v))
    return "bg-[#E3FAF5] text-[#007A38]";
  if (["error", "failed", "fail", "missing", "invalid", "unhealthy"].includes(v))
    return "bg-[#FEE2E2] text-[#B91C1C]";
  if (!v || ["unknown", "not_checked", "unchecked"].includes(v))
    return "bg-[#F0F0F0] text-[#555]";
  return "bg-[#FEF3C7] text-[#92400E]";
};
const Badge = ({ s }: { s: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${healthBadge(s)}`}>
    {s.replaceAll("_", " ")}</span>;
const Chip = ({ children, tone = "bg-[#F0F2F1] text-[#555]" }:
  { children: React.ReactNode; tone?: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${tone}`}>{children}</span>;

const Field = ({ label, children, hint }:
  { label: string; children: React.ReactNode; hint?: string }) =>
  <label className="block text-sm">
    <span className="font-semibold text-[#555]">{label}</span>
    <div className="mt-1">{children}</div>
    {hint && <span className="block text-xs text-[#777] mt-1">{hint}</span>}
  </label>;

function Modal({ title, onClose, children }:
  { title: string; onClose: () => void; children: React.ReactNode }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-3xl max-h-[90dvh] overflow-y-auto p-6">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close"
          className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>{children}
    </div></div>;
}

const SecretBadge = ({ saved }: { saved: boolean }) =>
  <Chip tone={saved ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#F0F0F0] text-[#777]"}>
    <KeyRound size={12} className="inline mr-1" />{saved ? "Saved" : "Not set"}</Chip>;

type BusinessOpt = { id: string; name: string; role?: string };

export default function EmailConnections({ activeBusinessId, businesses }:
  { activeBusinessId?: string; businesses: BusinessOpt[] }) {
  const { me, businessId } = useAuth();
  const isAdmin = hasAdminRole(me?.memberships) ||
    businesses.some(b => b.role === "owner" || b.role === "admin");
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: ["email-connections"],
    queryFn: () => api.get<EmailConnectionsData>("/api/v1/email-connections"),
    enabled: isAdmin, retry: false,
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["email-connections"] });
    qc.invalidateQueries({ queryKey: ["email-identities-available"] });
    qc.invalidateQueries({ queryKey: ["email"] });
    qc.invalidateQueries({ queryKey: ["email-accounts"] });
    qc.invalidateQueries({ queryKey: ["mailboxes"] });
  };

  if (!isAdmin || errorStatus(query.error) === 403) {
    const ids = businessId === "all" || !businessId
      ? (me?.memberships.map(m => m.business_id) ??
         businesses.map(b => b.id))
      : [businessId];
    const nameOf = (id: string) =>
      me?.memberships.find(m => m.business_id === id)?.business_name ??
      businesses.find(b => b.id === id)?.name ?? "Business";
    return <ReadOnlyIdentities businessIds={[...new Set(ids)]} nameOf={nameOf}
      activeBusinessId={activeBusinessId} />;
  }
  if (query.isLoading)
    return <div className="space-y-4" aria-label="Loading email connections">
      {[1, 2, 3].map(i =>
        <div key={i} className="card p-6 h-32 bg-[#F0F2F1] animate-pulse" />)}</div>;
  if (query.isError || !query.data)
    return <div className="card p-6 text-sm">
      <p className="font-semibold text-[#B91C1C]">Could not load email connections.</p>
      <p className="text-[#555] mt-1">{errText(query.error, "Request failed")}</p>
      <button className="btn-ghost text-sm mt-3" onClick={() => query.refetch()}>Retry</button>
    </div>;
  return <AdminEmailConnections data={query.data} businesses={businesses}
    refresh={refresh} />;
}

/* ------------------------- read-only (regular users) ------------------------- */

const PURPOSES: { id: EmailPurpose; label: string; hint: string }[] = [
  { id: "campaign", label: "Campaigns & sequences", hint: "Senders you can pick in Email" },
  { id: "inbox", label: "Inbox", hint: "Identities you can reply / compose from" },
  { id: "transactional", label: "Transactional", hint: "One-to-one and system-style mail" },
];

function ReadOnlyIdentities({ businessIds, nameOf, activeBusinessId }:
  { businessIds: string[]; nameOf: (id: string) => string;
    activeBusinessId?: string }) {
  const ordered = activeBusinessId && businessIds.includes(activeBusinessId)
    ? [activeBusinessId, ...businessIds.filter(id => id !== activeBusinessId)]
    : businessIds;
  return <div className="space-y-4">
    <section className="card p-5">
      <h2 className="font-semibold flex items-center gap-2">
        <Mail size={18} className="text-[#007A38]" /> Email identities assigned to you</h2>
      <p className="text-sm text-[#555] mt-2">
        Read-only: connections, credentials and assignments are managed by an
        Owner/Admin in All Businesses → Settings → Email / SMTP. You only see
        the identities assigned to you — never any passwords or keys. Ask an
        admin if you need another sender or inbox.</p>
    </section>
    {ordered.length === 0 &&
      <div className="card p-10 text-center text-sm text-[#555]">
        No business selected, so there are no assigned identities to show.</div>}
    {ordered.map(id => <AvailableForBusiness key={id} businessId={id}
      businessName={nameOf(id)} />)}
  </div>;
}

function AvailableForBusiness({ businessId, businessName }:
  { businessId: string; businessName: string }) {
  return <section className="card p-5">
    <h3 className="font-semibold">{businessName}</h3>
    <div className="grid md:grid-cols-3 gap-4 mt-3">
      {PURPOSES.map(p => <AvailablePurpose key={p.id} businessId={businessId}
        purpose={p.id} label={p.label} hint={p.hint} />)}
    </div>
  </section>;
}

function AvailablePurpose({ businessId, purpose, label, hint }:
  { businessId: string; purpose: EmailPurpose; label: string; hint: string }) {
  const q = useAvailableIdentities(businessId, purpose);
  const items = q.data?.items ?? [];
  return <div className="border border-[#E5E7EB] rounded-2xl p-4">
    <div className="font-semibold text-sm">{label}</div>
    <div className="text-xs text-[#777] mb-2">{hint}</div>
    {q.isLoading && <div className="h-14 rounded-xl bg-[#F0F2F1] animate-pulse" />}
    {q.isError && <p className="text-sm text-[#555]">
      {errorStatus(q.error) === 403
        ? "No identities are available to you for this purpose."
        : errText(q.error, "Could not load identities.")}</p>}
    {!q.isLoading && !q.isError && items.length === 0 &&
      <p className="text-sm text-[#777]">None assigned yet.</p>}
    <ul className="space-y-2">{items.map(i =>
      <li key={`${i.identity_id}-${i.business_id}`} className="text-sm">
        <span className="font-medium">{i.name}</span>
        <span className="block text-[#555] break-all">
          {i.from_name ? `${i.from_name} <${i.from_email}>` : i.from_email}</span>
        <span className="flex flex-wrap gap-1.5 mt-1">
          {i.is_default && <Chip tone="bg-[#E3FAF5] text-[#007A38]">Default</Chip>}
          {i.health_status && <Badge s={i.health_status} />}
        </span>
      </li>)}</ul>
  </div>;
}

/* ------------------------------- admin view ------------------------------- */

type ConnFormState = { initial?: EmailConnection; provider: EmailProvider } | null;
type IdentityFormState = { initial?: EmailIdentity; connectionId?: string } | null;
type DnsState = { identity: EmailIdentity; result?: DnsCheckResult;
  error?: string } | null;

function identityPayload(i: EmailIdentity, patch: Partial<EmailIdentity> = {}) {
  const v = { ...i, ...patch };
  return {
    connection_id: v.connection_id, name: v.name,
    from_name: v.from_name || null, from_email: v.from_email,
    reply_to: v.reply_to || null, signature: v.signature || null,
    daily_limit: v.daily_limit, warmup_enabled: v.warmup_enabled,
    warmup_start_cap: v.warmup_start_cap,
    warmup_daily_increment: v.warmup_daily_increment,
    is_active: v.is_active, is_system: v.is_system,
  };
}

function AdminEmailConnections({ data, businesses, refresh }:
  { data: EmailConnectionsData; businesses: BusinessOpt[];
    refresh: () => void }) {
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [connForm, setConnForm] = useState<ConnFormState>(null);
  const [identityForm, setIdentityForm] = useState<IdentityFormState>(null);
  const [assignFor, setAssignFor] = useState<EmailIdentity | null>(null);
  const [testSendFor, setTestSendFor] = useState<EmailConnection | null>(null);
  const [dns, setDns] = useState<DnsState>(null);
  const [systemPick, setSystemPick] = useState("");

  const systemIdentity = data.identities.find(
    i => i.id === data.system_identity_id) ??
    data.identities.find(i => i.is_system);
  useEffect(() => { setSystemPick(systemIdentity?.id ?? ""); },
    [systemIdentity?.id]);

  const directoryBusinesses = data.businesses.length
    ? data.businesses : businesses;
  const assignmentsOf = (identity: EmailIdentity): EmailAssignment[] =>
    identity.assignments ?? data.assignments.filter(
      a => a.identity_id === identity.id);
  const identitiesOf = (connectionId: string) =>
    data.identities.filter(i => i.connection_id === connectionId);
  const orphanIdentities = data.identities.filter(
    i => !data.connections.some(c => c.id === i.connection_id));

  const done = (text: string) => { setMsg(text); setErr(""); refresh(); };
  const fail = (e: unknown, fallback: string) => {
    setErr(errText(e, fallback)); setMsg("");
  };

  const testConnection = useMutation({
    mutationFn: (c: EmailConnection) => api.post<EmailActionResult>(
      `/api/v1/email-connections/${c.id}/test-connection`, {}),
    onSuccess: (r, c) => done(
      `${c.name}: ${r.message || r.health_message || r.status ||
        r.health_status || "connection test finished."}`),
    onError: e => fail(e, "Connection test failed"),
  });
  const deleteConnection = useMutation({
    mutationFn: (c: EmailConnection) =>
      api.del<unknown>(`/api/v1/email-connections/${c.id}`),
    onSuccess: (_r, c) => done(`Connection "${c.name}" deleted.`),
    onError: e => fail(e, "Delete failed"),
  });
  const deleteIdentity = useMutation({
    mutationFn: (i: EmailIdentity) =>
      api.del<unknown>(`/api/v1/email-connections/identities/${i.id}`),
    onSuccess: (_r, i) => done(`Identity "${i.name}" deleted.`),
    onError: e => fail(e, "Delete failed"),
  });
  const dnsCheck = useMutation({
    mutationFn: (i: EmailIdentity) => api.post<DnsCheckResult>(
      `/api/v1/email-connections/identities/${i.id}/dns-check`, {}),
    onSuccess: (result, identity) => setDns({ identity, result }),
    onError: (e, identity) =>
      setDns({ identity, error: errText(e, "DNS check failed") }),
  });
  const setSystem = useMutation({
    mutationFn: async () => {
      if (systemPick) {
        const target = data.identities.find(i => i.id === systemPick);
        if (!target) throw new Error("Pick an identity first.");
        return api.patch<EmailIdentity>(
          `/api/v1/email-connections/identities/${target.id}`,
          identityPayload(target, { is_system: true }));
      }
      if (systemIdentity)
        return api.patch<EmailIdentity>(
          `/api/v1/email-connections/identities/${systemIdentity.id}`,
          identityPayload(systemIdentity, { is_system: false }));
      throw new Error("No system identity is set.");
    },
    onSuccess: () => done(systemPick
      ? "System email identity updated."
      : "System identity cleared — env SMTP fallback will be used."),
    onError: e => fail(e, "Could not update system identity"),
  });

  const identityRow = (identity: EmailIdentity) => {
    const rows = assignmentsOf(identity);
    return <li key={identity.id}
      className="border border-[#E5E7EB] rounded-2xl p-3.5">
      <div className="flex flex-wrap items-start gap-2">
        <div className="flex-1 min-w-[220px]">
          <div className="font-semibold text-sm">{identity.name}
            <span className="ml-2 inline-flex flex-wrap gap-1.5 align-middle">
              {identity.is_system &&
                <Chip tone="bg-[#2E2E2E] text-white">System</Chip>}
              {!identity.is_active && <Chip>Inactive</Chip>}
              {identity.health_status && <Badge s={identity.health_status} />}
            </span></div>
          <div className="text-sm text-[#555] break-all">
            {identity.from_name
              ? `${identity.from_name} <${identity.from_email}>`
              : identity.from_email}
            {identity.reply_to ? ` · reply-to ${identity.reply_to}` : ""}</div>
          <div className="text-xs text-[#777] mt-0.5">
            Daily limit {identity.daily_limit}
            {identity.warmup_enabled
              ? ` · warmup from ${identity.warmup_start_cap} ` +
                `+${identity.warmup_daily_increment}/day` : ""}</div>
          {rows.length > 0
            ? <div className="flex flex-wrap gap-1.5 mt-2">{rows.map(a =>
                <Chip key={a.id}>
                  {a.business_name} · {a.user_name ?? "all eligible users"} ·{" "}
                  {[a.can_campaign && "campaign", a.can_inbox && "inbox",
                    a.can_transactional && "transactional"]
                    .filter(Boolean).join("/") || "no purpose"}
                  {[a.is_default_campaign && "default campaign",
                    a.is_default_inbox && "default inbox",
                    a.is_default_transactional && "default transactional"]
                    .filter(Boolean).map(d => ` · ${d}`).join("")}
                </Chip>)}</div>
            : <p className="text-xs text-[#92400E] mt-2">
                Not assigned to any business/user yet — nobody can use it
                until you set assignments.</p>}
        </div>
        <div className="flex flex-wrap gap-1.5">
          <button className="btn-ghost text-sm"
            onClick={() => setAssignFor(identity)}>
            <Users size={14} className="inline mr-1" />Assignments</button>
          <button className="btn-ghost text-sm" disabled={dnsCheck.isPending}
            onClick={() => { setDns({ identity }); dnsCheck.mutate(identity); }}>
            <ShieldCheck size={14} className="inline mr-1" />DNS check</button>
          <button className="btn-ghost text-sm" aria-label={`Edit ${identity.name}`}
            onClick={() => setIdentityForm({ initial: identity })}>
            <Pencil size={14} className="inline mr-1" />Edit</button>
          <button className="btn-ghost text-sm !text-[#B91C1C]"
            aria-label={`Delete ${identity.name}`}
            onClick={() => { if (confirm(
              `Delete identity "${identity.name}" and its assignments?`))
              deleteIdentity.mutate(identity); }}>
            <Trash2 size={14} /></button>
        </div>
      </div>
    </li>;
  };

  return <div className="space-y-4">
    <section className="card p-5">
      <h2 className="font-semibold flex items-center gap-2">
        <Mail size={18} className="text-[#007A38]" /> Email connections</h2>
      <p className="text-sm text-[#555] mt-2 max-w-3xl">
        One place for every business: add a connection (Simple SMTP, Amazon
        SES SMTP or Amazon SES API), create sender/inbox identities on it,
        then assign each identity to businesses and users for campaigns,
        inbox and/or transactional mail. Only Owner/Admin can see or change
        credentials; regular users only see identities assigned to them.</p>
      <div className="grid sm:grid-cols-3 gap-3 mt-4">
        {PROVIDERS.map(p =>
          <button key={p.id} type="button"
            onClick={() => setConnForm({ provider: p.id })}
            className="text-left border border-[#E5E7EB] rounded-2xl p-4 hover:border-[#00B14F] hover:bg-[#F7FAF8]">
            {p.id === "smtp"
              ? <Server size={20} className="text-[#007A38]" />
              : <Cloud size={20} className="text-[#007A38]" />}
            <span className="block font-semibold text-sm mt-2">{p.label}</span>
            <span className="block text-xs text-[#777] mt-0.5">{p.hint}</span>
            <span className="block text-sm font-semibold text-[#007A38] mt-2">
              <Plus size={14} className="inline" /> Add connection</span>
          </button>)}
      </div>
    </section>

    {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">{msg}</p>}
    {err && <p className="text-sm bg-[#FEE2E2] text-[#B91C1C] rounded-xl px-4 py-3">{err}</p>}

    <section className="card p-5">
      <h3 className="font-semibold">System email</h3>
      <p className="text-sm text-[#555] mt-1 max-w-3xl">
        Password resets, invites and other system mail use the system
        identity. If none is set, the server env SMTP fallback is used.
        The system identity is hard-blocked from campaigns and sequences —
        use a separate identity for outreach.</p>
      <p className="text-sm mt-3">Current:{" "}
        <strong>{systemIdentity
          ? `${systemIdentity.name} <${systemIdentity.from_email}>`
          : "none — env SMTP fallback"}</strong></p>
      <div className="flex flex-wrap gap-2 mt-3">
        <select className="input !w-auto flex-1 min-w-[240px]" value={systemPick}
          aria-label="System email identity"
          onChange={e => setSystemPick(e.target.value)}>
          <option value="">None (env SMTP fallback)</option>
          {data.identities.map(i =>
            <option key={i.id} value={i.id}>
              {i.name} ({i.from_email}){i.is_active ? "" : " — inactive"}
            </option>)}
        </select>
        <button className="btn-primary text-sm" disabled={setSystem.isPending ||
          systemPick === (systemIdentity?.id ?? "")}
          onClick={() => setSystem.mutate()}>Set system identity</button>
      </div>
      {data.identities.length === 0 &&
        <p className="text-sm text-[#777] mt-2">
          Add a connection and an identity first, then pick it here.</p>}
    </section>

    {data.connections.length === 0
      ? <div className="card p-10 text-center">
          <Mail className="mx-auto text-[#00B14F]" size={32} />
          <p className="font-semibold mt-2">No email connections yet</p>
          <p className="text-sm text-[#555] mt-1">
            Pick Simple SMTP, Amazon SES SMTP or Amazon SES API above to add
            your first connection, then create identities on it.</p></div>
      : data.connections.map(c => {
          const identities = identitiesOf(c.id);
          return <section key={c.id} className="card p-5">
            <div className="flex flex-wrap items-start gap-3">
              <div className="flex-1 min-w-[240px]">
                <div className="font-semibold">{c.name}
                  <span className="ml-2 inline-flex flex-wrap gap-1.5 align-middle">
                    <Chip tone="bg-[#E3FAF5] text-[#007A38]">
                      {providerLabel(c.provider)}</Chip>
                    {!c.is_active && <Chip>Inactive</Chip>}
                    <Badge s={c.is_active
                      ? (c.health_status ?? "not_checked") : "inactive"} />
                  </span></div>
                <div className="text-sm text-[#555] mt-1 break-all">
                  {c.provider === "ses_api"
                    ? `Region ${c.region ?? "—"}` +
                      (c.configuration_set
                        ? ` · configuration set ${c.configuration_set}` : "")
                    : `${c.host ?? "—"}:${c.port ?? "—"}` +
                      (c.use_tls ? " · STARTTLS" : "") +
                      (c.use_ssl ? " · SSL" : "") +
                      (c.username ? ` · ${c.username}` : "") +
                      (c.region ? ` · ${c.region}` : "")}
                </div>
                {c.imap_host &&
                  <div className="text-sm text-[#555] break-all">
                    IMAP {c.imap_host}:{c.imap_port ?? 993}
                    {c.imap_use_ssl ? " · SSL" : ""} · folder{" "}
                    {c.imap_folder || "INBOX"}
                    {c.imap_username ? ` · ${c.imap_username}` : ""}</div>}
                <div className="flex flex-wrap gap-1.5 mt-2">
                  {c.provider === "ses_api" ? <>
                    <span className="text-xs text-[#777] self-center">Access key</span>
                    <SecretBadge saved={c.has_access_key} />
                    <span className="text-xs text-[#777] self-center">Secret key</span>
                    <SecretBadge saved={c.has_secret_key} />
                  </> : <>
                    <span className="text-xs text-[#777] self-center">Password</span>
                    <SecretBadge saved={c.has_password} />
                  </>}
                  {c.imap_host && <>
                    <span className="text-xs text-[#777] self-center">IMAP password</span>
                    <SecretBadge saved={c.has_imap_password} />
                  </>}
                </div>
                {(c.health_message || c.last_checked_at) &&
                  <div className="text-xs text-[#777] mt-2">
                    {c.health_message}
                    {c.last_checked_at
                      ? ` · checked ${new Date(c.last_checked_at).toLocaleString()}`
                      : ""}</div>}
              </div>
              <div className="flex flex-wrap gap-1.5">
                <button className="btn-ghost text-sm"
                  disabled={testConnection.isPending}
                  onClick={() => testConnection.mutate(c)}>Test connection</button>
                <button className="btn-ghost text-sm"
                  onClick={() => setTestSendFor(c)}>
                  <Send size={14} className="inline mr-1" />Send test email</button>
                <button className="btn-ghost text-sm"
                  onClick={() => setConnForm({ initial: c, provider: c.provider })}>
                  <Pencil size={14} className="inline mr-1" />Edit</button>
                <button className="btn-ghost text-sm !text-[#B91C1C]"
                  aria-label={`Delete connection ${c.name}`}
                  onClick={() => { if (confirm(
                    `Delete connection "${c.name}"? Its identities must be ` +
                    "removed or moved first if the server requires it."))
                    deleteConnection.mutate(c); }}>
                  <Trash2 size={14} /></button>
              </div>
            </div>
            <div className="mt-4">
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="font-semibold text-sm flex-1">
                  Identities ({identities.length})</h4>
                <button className="btn-ghost text-sm"
                  onClick={() => setIdentityForm({ connectionId: c.id })}>
                  <Plus size={14} className="inline" /> Add identity</button>
              </div>
              {identities.length === 0
                ? <p className="text-sm text-[#777] mt-2">
                    No identities on this connection yet. Add one (from
                    name/email), then assign it to businesses and users.</p>
                : <ul className="space-y-2 mt-2">{identities.map(identityRow)}</ul>}
            </div>
          </section>;
        })}

    {orphanIdentities.length > 0 &&
      <section className="card p-5">
        <h3 className="font-semibold">Other identities</h3>
        <ul className="space-y-2 mt-3">{orphanIdentities.map(identityRow)}</ul>
      </section>}

    {connForm && <ConnectionForm initial={connForm.initial}
      provider={connForm.provider} onClose={() => setConnForm(null)}
      onSaved={name => { setConnForm(null); done(`Connection "${name}" saved.`); }} />}
    {identityForm && <IdentityForm initial={identityForm.initial}
      connectionId={identityForm.connectionId} connections={data.connections}
      onClose={() => setIdentityForm(null)}
      onSaved={name => { setIdentityForm(null); done(`Identity "${name}" saved.`); }} />}
    {assignFor && <AssignmentsEditor identity={assignFor}
      assignments={assignmentsOf(assignFor)} businesses={directoryBusinesses}
      users={data.users} onClose={() => setAssignFor(null)}
      onSaved={() => { setAssignFor(null);
        done(`Assignments for "${assignFor.name}" saved.`); }} />}
    {testSendFor && <TestSendModal connection={testSendFor}
      identities={identitiesOf(testSendFor.id)}
      onClose={() => setTestSendFor(null)}
      onSent={text => { setTestSendFor(null); done(text); }} />}
    {dns && <DnsModal state={dns} pending={dnsCheck.isPending}
      onClose={() => setDns(null)} />}
  </div>;
}

/* ----------------------------- connection form ----------------------------- */

type ConnectionPayload = {
  name: string; provider: EmailProvider;
  host: string | null; port: number | null; username: string | null;
  use_tls: boolean; use_ssl: boolean;
  region: string | null; configuration_set: string | null;
  is_active: boolean;
  imap_host: string | null; imap_port: number | null;
  imap_username: string | null; imap_use_ssl: boolean;
  imap_folder: string | null;
  password?: string; access_key_id?: string; secret_access_key?: string;
  imap_password?: string;
};

function ConnectionForm({ initial, provider: startProvider, onClose, onSaved }:
  { initial?: EmailConnection; provider: EmailProvider;
    onClose: () => void; onSaved: (name: string) => void }) {
  const sesHost = (region: string) => `email-smtp.${region}.amazonaws.com`;
  const startRegion = initial?.region || "eu-central-1";
  const [provider, setProvider] = useState<EmailProvider>(
    initial?.provider ?? startProvider);
  const [name, setName] = useState(initial?.name ?? "");
  const [host, setHost] = useState(initial?.host ??
    (startProvider === "ses_smtp" ? sesHost(startRegion) : ""));
  const [port, setPort] = useState(initial?.port ?? 587);
  const [username, setUsername] = useState(initial?.username ?? "");
  const [password, setPassword] = useState("");
  const [useTls, setUseTls] = useState(initial?.use_tls ?? true);
  const [useSsl, setUseSsl] = useState(initial?.use_ssl ?? false);
  const [region, setRegion] = useState(startRegion);
  const [accessKey, setAccessKey] = useState("");
  const [secretKey, setSecretKey] = useState("");
  const [configSet, setConfigSet] = useState(initial?.configuration_set ?? "");
  const [isActive, setIsActive] = useState(initial?.is_active ?? true);
  const [imapOn, setImapOn] = useState(Boolean(initial?.imap_host));
  const [imapHost, setImapHost] = useState(initial?.imap_host ?? "");
  const [imapPort, setImapPort] = useState(initial?.imap_port ?? 993);
  const [imapUsername, setImapUsername] = useState(initial?.imap_username ?? "");
  const [imapPassword, setImapPassword] = useState("");
  const [imapSsl, setImapSsl] = useState(initial?.imap_use_ssl ?? true);
  const [imapFolder, setImapFolder] = useState(initial?.imap_folder || "INBOX");
  const [err, setErr] = useState("");

  const isSes = provider !== "smtp";
  const applyRegion = (next: string) => {
    setRegion(next);
    if (provider === "ses_smtp" && next) {
      setHost(sesHost(next)); setPort(587); setUseTls(true); setUseSsl(false);
    }
  };
  const applyProvider = (next: EmailProvider) => {
    setProvider(next);
    if (next === "ses_smtp") {
      setHost(sesHost(region || "eu-central-1"));
      setPort(587); setUseTls(true); setUseSsl(false);
    }
  };

  const save = useMutation({
    mutationFn: () => {
      if (!name.trim()) throw new Error("Give the connection a name.");
      if (provider !== "ses_api" && !host.trim())
        throw new Error("SMTP host is required.");
      if (isSes && !region.trim()) throw new Error("SES region is required.");
      if (imapOn && !imapHost.trim())
        throw new Error("IMAP host is required, or turn IMAP off.");
      const payload: ConnectionPayload = {
        name: name.trim(), provider,
        host: provider === "ses_api" ? null : host.trim(),
        port: provider === "ses_api" ? null : port,
        username: provider === "ses_api" ? null : (username.trim() || null),
        use_tls: provider === "ses_api" ? false : useTls,
        use_ssl: provider === "ses_api" ? false : useSsl,
        region: isSes ? region.trim() : null,
        configuration_set: isSes ? (configSet.trim() || null) : null,
        is_active: isActive,
        imap_host: imapOn ? imapHost.trim() : null,
        imap_port: imapOn ? imapPort : null,
        imap_username: imapOn ? (imapUsername.trim() || null) : null,
        imap_use_ssl: imapOn ? imapSsl : false,
        imap_folder: imapOn ? (imapFolder.trim() || "INBOX") : null,
      };
      // Write-only secrets: blank means keep the stored value.
      if (provider !== "ses_api" && password) payload.password = password;
      if (provider === "ses_api" && accessKey.trim())
        payload.access_key_id = accessKey.trim();
      if (provider === "ses_api" && secretKey)
        payload.secret_access_key = secretKey;
      if (imapOn && imapPassword) payload.imap_password = imapPassword;
      return initial
        ? api.patch<EmailConnection>(
            `/api/v1/email-connections/${initial.id}`, payload)
        : api.post<EmailConnection>("/api/v1/email-connections", payload);
    },
    onSuccess: c => onSaved(c.name),
    onError: e => setErr(errText(e, "Save failed")),
  });

  const regionSelect = SES_REGIONS.includes(region) ? region : "__custom";
  const secretHint = (saved: boolean | undefined) => saved
    ? "Saved on the server — leave blank to keep it. Never shown again."
    : "Stored encrypted on the server, never shown again.";

  return <Modal title={initial ? `Edit connection — ${initial.name}`
      : "Add email connection"} onClose={onClose}>
    <div className="space-y-4">
      <div className="grid sm:grid-cols-3 gap-2" role="radiogroup"
        aria-label="Provider">
        {PROVIDERS.map(p =>
          <button key={p.id} type="button" role="radio"
            aria-checked={provider === p.id}
            onClick={() => applyProvider(p.id)}
            className={`text-left rounded-2xl border p-3.5 ${provider === p.id
              ? "border-[#00B14F] bg-[#E3FAF5]" : "border-[#E5E7EB] hover:bg-[#F7FAF8]"}`}>
            <span className="block font-semibold text-sm">{p.label}</span>
            <span className="block text-xs text-[#777] mt-0.5">{p.hint}</span>
          </button>)}
      </div>

      <Field label="Connection name">
        <input className="input" value={name} onChange={e => setName(e.target.value)}
          placeholder={provider === "smtp" ? "Main SMTP" : "Amazon SES (EU)"} />
      </Field>

      {isSes && <div className="grid sm:grid-cols-2 gap-3">
        <Field label="SES region">
          <select className="input" value={regionSelect}
            onChange={e => { if (e.target.value !== "__custom")
              applyRegion(e.target.value); else setRegion(""); }}>
            {SES_REGIONS.map(r => <option key={r} value={r}>{r}</option>)}
            <option value="__custom">Custom region…</option>
          </select></Field>
        {regionSelect === "__custom" &&
          <Field label="Custom region">
            <input className="input" value={region}
              onChange={e => applyRegion(e.target.value.trim())}
              placeholder="eu-central-1" /></Field>}
        <Field label="Configuration set (optional)">
          <input className="input" value={configSet}
            onChange={e => setConfigSet(e.target.value)}
            placeholder="crm-events" /></Field>
      </div>}

      {provider === "ses_api" && <div className="grid sm:grid-cols-2 gap-3">
        <Field label="AWS access key ID"
          hint={secretHint(initial?.has_access_key)}>
          <input className="input" value={accessKey} autoComplete="off"
            onChange={e => setAccessKey(e.target.value)}
            placeholder={initial?.has_access_key ? "•••••••• (saved)" : "AKIA…"} />
        </Field>
        <Field label="AWS secret access key"
          hint={secretHint(initial?.has_secret_key)}>
          <input className="input" type="password" value={secretKey}
            autoComplete="new-password"
            onChange={e => setSecretKey(e.target.value)}
            placeholder={initial?.has_secret_key ? "•••••••• (saved)" : ""} />
        </Field>
        <p className="sm:col-span-2 text-xs text-[#777]">
          Use an IAM user limited to SES sending in this region. Verify the
          sending domain/identity in SES (DKIM) before sending.</p>
      </div>}

      {provider !== "ses_api" && <>
        <div className="grid sm:grid-cols-[1fr_130px] gap-3">
          <Field label={provider === "ses_smtp" ? "SES SMTP host" : "SMTP host"}
            hint={provider === "ses_smtp"
              ? "Auto-filled from the region; edit only if you use a custom endpoint."
              : undefined}>
            <input className="input" value={host}
              onChange={e => setHost(e.target.value)}
              placeholder="smtp.example.com" /></Field>
          <Field label="Port">
            <input className="input" type="number" min={1} max={65535}
              value={port}
              onChange={e => setPort(parseInt(e.target.value) || 587)} /></Field>
        </div>
        <div className="grid sm:grid-cols-2 gap-3">
          <Field label={provider === "ses_smtp"
              ? "SES SMTP username" : "SMTP username"}>
            <input className="input" value={username} autoComplete="off"
              onChange={e => setUsername(e.target.value)} /></Field>
          <Field label={provider === "ses_smtp"
              ? "SES SMTP password" : "SMTP password"}
            hint={secretHint(initial?.has_password)}>
            <input className="input" type="password" value={password}
              autoComplete="new-password"
              onChange={e => setPassword(e.target.value)}
              placeholder={initial?.has_password ? "•••••••• (saved)" : ""} />
          </Field>
        </div>
        <div className="flex flex-wrap gap-5 text-sm">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={useTls}
              onChange={e => setUseTls(e.target.checked)} /> STARTTLS</label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={useSsl}
              onChange={e => setUseSsl(e.target.checked)} /> SSL/TLS</label>
        </div>
      </>}

      <div className="border border-[#E5E7EB] rounded-2xl p-4">
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5" checked={imapOn}
            onChange={e => setImapOn(e.target.checked)} />
          <span><span className="font-semibold">IMAP inbox sync (optional)</span>
            <span className="block text-[#555] mt-0.5">
              Needed when an identity on this connection is assigned for
              Inbox use, so replies sync into the unified inbox.</span></span>
        </label>
        {imapOn && <div className="grid sm:grid-cols-2 gap-3 mt-3">
          <Field label="IMAP host">
            <input className="input" value={imapHost}
              onChange={e => setImapHost(e.target.value)}
              placeholder="imap.example.com" /></Field>
          <Field label="IMAP port">
            <input className="input" type="number" min={1} max={65535}
              value={imapPort}
              onChange={e => setImapPort(parseInt(e.target.value) || 993)} /></Field>
          <Field label="IMAP username">
            <input className="input" value={imapUsername} autoComplete="off"
              onChange={e => setImapUsername(e.target.value)} /></Field>
          <Field label="IMAP password"
            hint={secretHint(initial?.has_imap_password)}>
            <input className="input" type="password" value={imapPassword}
              autoComplete="new-password"
              onChange={e => setImapPassword(e.target.value)}
              placeholder={initial?.has_imap_password ? "•••••••• (saved)" : ""} />
          </Field>
          <Field label="Folder">
            <input className="input" value={imapFolder}
              onChange={e => setImapFolder(e.target.value)} /></Field>
          <label className="flex items-end gap-2 text-sm pb-2.5">
            <input type="checkbox" checked={imapSsl}
              onChange={e => setImapSsl(e.target.checked)} /> Use SSL</label>
        </div>}
      </div>

      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={isActive}
          onChange={e => setIsActive(e.target.checked)} />
        Connection active</label>

      {err && <div className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm"
          disabled={!name.trim() || save.isPending}
          onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : initial ? "Save connection" : "Add connection"}
        </button>
      </div>
    </div></Modal>;
}

/* ------------------------------ identity form ------------------------------ */

function IdentityForm({ initial, connectionId, connections, onClose, onSaved }:
  { initial?: EmailIdentity; connectionId?: string;
    connections: EmailConnection[]; onClose: () => void;
    onSaved: (name: string) => void }) {
  const [connId, setConnId] = useState(
    initial?.connection_id ?? connectionId ?? connections[0]?.id ?? "");
  const [name, setName] = useState(initial?.name ?? "");
  const [fromName, setFromName] = useState(initial?.from_name ?? "");
  const [fromEmail, setFromEmail] = useState(initial?.from_email ?? "");
  const [replyTo, setReplyTo] = useState(initial?.reply_to ?? "");
  const [signature, setSignature] = useState(initial?.signature ?? "");
  const [dailyLimit, setDailyLimit] = useState(initial?.daily_limit ?? 100);
  const [warmup, setWarmup] = useState(initial?.warmup_enabled ?? false);
  const [warmupStart, setWarmupStart] = useState(initial?.warmup_start_cap ?? 10);
  const [warmupInc, setWarmupInc] = useState(
    initial?.warmup_daily_increment ?? 5);
  const [isActive, setIsActive] = useState(initial?.is_active ?? true);
  const [isSystem, setIsSystem] = useState(initial?.is_system ?? false);
  const [err, setErr] = useState("");

  const save = useMutation({
    mutationFn: () => {
      if (!connId) throw new Error("Pick a connection first.");
      if (!name.trim()) throw new Error("Give the identity a name.");
      if (!fromEmail.includes("@"))
        throw new Error("From email must be a valid email address.");
      const payload = {
        connection_id: connId, name: name.trim(),
        from_name: fromName.trim() || null, from_email: fromEmail.trim(),
        reply_to: replyTo.trim() || null, signature: signature || null,
        daily_limit: dailyLimit, warmup_enabled: warmup,
        warmup_start_cap: warmupStart, warmup_daily_increment: warmupInc,
        is_active: isActive, is_system: isSystem,
      };
      return initial
        ? api.patch<EmailIdentity>(
            `/api/v1/email-connections/identities/${initial.id}`, payload)
        : api.post<EmailIdentity>("/api/v1/email-connections/identities",
            payload);
    },
    onSuccess: i => onSaved(i.name),
    onError: e => setErr(errText(e, "Save failed")),
  });

  return <Modal title={initial ? `Edit identity — ${initial.name}`
      : "Add email identity"} onClose={onClose}>
    <div className="space-y-3">
      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Connection">
          <select className="input" value={connId}
            onChange={e => setConnId(e.target.value)}>
            <option value="">Select connection…</option>
            {connections.map(c =>
              <option key={c.id} value={c.id}>
                {c.name} ({providerLabel(c.provider)})
                {c.is_active ? "" : " — inactive"}</option>)}
          </select></Field>
        <Field label="Identity name"
          hint="Internal label, e.g. “Khutbif outreach” or “Sellwithmi support”.">
          <input className="input" value={name}
            onChange={e => setName(e.target.value)} /></Field>
        <Field label="From name">
          <input className="input" value={fromName}
            onChange={e => setFromName(e.target.value)}
            placeholder="Khutbif AI" /></Field>
        <Field label="From email">
          <input className="input" type="email" value={fromEmail}
            onChange={e => setFromEmail(e.target.value)}
            placeholder="hello@example.com" /></Field>
        <Field label="Reply-to (optional)">
          <input className="input" type="email" value={replyTo}
            onChange={e => setReplyTo(e.target.value)} /></Field>
        <Field label="Daily limit">
          <input className="input" type="number" min={1} value={dailyLimit}
            onChange={e => setDailyLimit(parseInt(e.target.value) || 1)} /></Field>
      </div>
      <Field label="Signature (optional)">
        <textarea className="input !h-24 py-2" value={signature}
          onChange={e => setSignature(e.target.value)}
          placeholder={"Best regards,\nYour team"} /></Field>
      <div className="flex flex-wrap gap-5 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={warmup}
            onChange={e => setWarmup(e.target.checked)} /> Warmup ramp</label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={isActive}
            onChange={e => setIsActive(e.target.checked)} /> Active</label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={isSystem}
            onChange={e => setIsSystem(e.target.checked)} />
          System identity</label>
      </div>
      {warmup && <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Warmup start cap / day">
          <input className="input" type="number" min={1} value={warmupStart}
            onChange={e => setWarmupStart(parseInt(e.target.value) || 1)} /></Field>
        <Field label="Warmup increase / day">
          <input className="input" type="number" min={0} value={warmupInc}
            onChange={e => setWarmupInc(parseInt(e.target.value) || 0)} /></Field>
      </div>}
      {isSystem &&
        <p className="text-sm bg-[#FEF3C7] text-[#92400E] rounded-xl px-4 py-3">
          Warning: the system identity sends password resets, invites and
          system mail only. It is hard-blocked from campaigns and cold
          sequences, even if assigned for campaign use.</p>}
      <p className="text-sm text-[#555]">
        After saving, use <strong>Assignments</strong> on the identity to
        choose which businesses and users may use it for campaigns, inbox
        and transactional mail.</p>
      {err && <div className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm"
          disabled={!name.trim() || !fromEmail.includes("@") || !connId ||
            save.isPending}
          onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : initial ? "Save identity" : "Add identity"}
        </button>
      </div>
    </div></Modal>;
}

/* --------------------------- assignments editor --------------------------- */

type AssignmentRow = {
  key: string; business_id: string; user_id: string;
  can_campaign: boolean; can_inbox: boolean; can_transactional: boolean;
  is_default_campaign: boolean; is_default_inbox: boolean;
  is_default_transactional: boolean;
};
type PurposeKey = "campaign" | "inbox" | "transactional";
const PURPOSE_COLS: { key: PurposeKey; label: string;
  can: "can_campaign" | "can_inbox" | "can_transactional";
  def: "is_default_campaign" | "is_default_inbox" |
    "is_default_transactional" }[] = [
  { key: "campaign", label: "Campaign", can: "can_campaign",
    def: "is_default_campaign" },
  { key: "inbox", label: "Inbox", can: "can_inbox", def: "is_default_inbox" },
  { key: "transactional", label: "Transactional", can: "can_transactional",
    def: "is_default_transactional" },
];

function AssignmentsEditor({ identity, assignments, businesses, users,
  onClose, onSaved }:
  { identity: EmailIdentity; assignments: EmailAssignment[];
    businesses: { id: string; name: string }[];
    users: EmailConnectionsData["users"];
    onClose: () => void; onSaved: () => void }) {
  const [rows, setRows] = useState<AssignmentRow[]>(() =>
    assignments.length
      ? assignments.map(a => ({
          key: a.id, business_id: a.business_id, user_id: a.user_id ?? "",
          can_campaign: a.can_campaign, can_inbox: a.can_inbox,
          can_transactional: a.can_transactional,
          is_default_campaign: a.is_default_campaign,
          is_default_inbox: a.is_default_inbox,
          is_default_transactional: a.is_default_transactional }))
      : [{ key: "new-1", business_id: businesses[0]?.id ?? "", user_id: "",
          can_campaign: true, can_inbox: false, can_transactional: false,
          is_default_campaign: false, is_default_inbox: false,
          is_default_transactional: false }]);
  const [err, setErr] = useState("");

  const usersFor = (businessId: string) => users.filter(u =>
    u.memberships.some(m => m.business_id === businessId));
  const roleOf = (userId: string, businessId: string) =>
    users.find(u => u.id === userId)?.memberships
      .find(m => m.business_id === businessId)?.role;

  const patchRow = (key: string, patch: Partial<AssignmentRow>) =>
    setRows(prev => prev.map(r => {
      if (r.key !== key) {
        // One default per business + purpose: clear competing defaults.
        const next = { ...r };
        for (const col of PURPOSE_COLS)
          if (patch[col.def] && r.business_id ===
              (patch.business_id ?? prev.find(x => x.key === key)?.business_id))
            next[col.def] = false;
        return next;
      }
      const next = { ...r, ...patch };
      if (!next.user_id) { next.can_inbox = false; next.is_default_inbox = false; }
      for (const col of PURPOSE_COLS)
        if (!next[col.can]) next[col.def] = false;
      return next;
    }));

  const save = useMutation({
    mutationFn: () => {
      const seen = new Set<string>();
      for (const r of rows) {
        if (!r.business_id) throw new Error("Every row needs a business.");
        if (!r.can_campaign && !r.can_inbox && !r.can_transactional)
          throw new Error(
            "Every row needs at least one purpose (Campaign, Inbox or " +
            "Transactional), or remove the row.");
        if (r.can_inbox && !r.user_id)
          throw new Error(
            "Inbox assignments need a specific user — an inbox belongs to " +
            "one person. Pick a user or untick Inbox.");
        const dup = `${r.business_id}:${r.user_id}`;
        if (seen.has(dup))
          throw new Error(
            "Duplicate row for the same business + user. Merge them into " +
            "one row with all purposes ticked.");
        seen.add(dup);
      }
      return api.put<unknown>(
        `/api/v1/email-connections/identities/${identity.id}/assignments`,
        { assignments: rows.map(r => ({
            business_id: r.business_id, user_id: r.user_id || null,
            can_campaign: r.can_campaign, can_inbox: r.can_inbox,
            can_transactional: r.can_transactional,
            is_default_campaign: r.is_default_campaign,
            is_default_inbox: r.is_default_inbox,
            is_default_transactional: r.is_default_transactional })) });
    },
    onSuccess: onSaved,
    onError: e => setErr(errText(e, "Save failed")),
  });

  return <Modal title={`Assignments — ${identity.name} <${identity.from_email}>`}
    onClose={onClose}>
    <div className="space-y-4">
      <div className="text-sm text-[#555] bg-[#E3FAF5] rounded-2xl px-4 py-3">
        <p>Each row grants one business (and optionally one user) purposes
          for this identity. Leaving the user empty means
          <strong> all eligible users</strong> in that business may use it
          for campaigns/transactional mail; <strong>Inbox always needs a
          specific user</strong>.</p>
        <p className="mt-1.5">Example: the same identity can be the campaign
          sender for Khutbif AI (all eligible users) <em>and</em> the inbox
          of one specific user — while another user stays campaign-eligible
          without getting inbox access. Tick “Default” to preselect it for
          that business + purpose.</p>
        {identity.is_system &&
          <p className="mt-1.5 font-semibold text-[#92400E]">
            This is the system identity: campaign use is hard-blocked even
            if ticked here.</p>}
      </div>

      {rows.length === 0 &&
        <p className="text-sm text-[#777]">
          No assignments — nobody can use this identity. Add a row below.</p>}

      <div className="space-y-3">
        {rows.map((r, idx) => {
          const eligible = usersFor(r.business_id);
          const currentMissing = r.user_id &&
            !eligible.some(u => u.id === r.user_id);
          return <div key={r.key}
            className="border border-[#E5E7EB] rounded-2xl p-4">
            <div className="grid sm:grid-cols-[1fr_1fr_auto] gap-3 items-end">
              <Field label="Business">
                <select className="input" value={r.business_id}
                  onChange={e => patchRow(r.key,
                    { business_id: e.target.value, user_id: "" })}>
                  <option value="">Select business…</option>
                  {businesses.map(b =>
                    <option key={b.id} value={b.id}>{b.name}</option>)}
                </select></Field>
              <Field label="User"
                hint="Empty = all eligible users (campaign/transactional only)">
                <select className="input" value={r.user_id}
                  onChange={e => patchRow(r.key, { user_id: e.target.value })}>
                  <option value="">All eligible users</option>
                  {currentMissing &&
                    <option value={r.user_id}>Current user (not a member)</option>}
                  {eligible.map(u =>
                    <option key={u.id} value={u.id}>
                      {u.name} ({u.email})
                      {roleOf(u.id, r.business_id)
                        ? ` — ${roleOf(u.id, r.business_id)}` : ""}
                    </option>)}
                </select></Field>
              <button className="btn-ghost text-sm !text-[#B91C1C]"
                aria-label={`Remove assignment row ${idx + 1}`}
                onClick={() => setRows(rows.filter(x => x.key !== r.key))}>
                <Trash2 size={15} /></button>
            </div>
            <div className="grid sm:grid-cols-3 gap-2 mt-3">
              {PURPOSE_COLS.map(col => {
                const inboxBlocked = col.key === "inbox" && !r.user_id;
                return <div key={col.key}
                  className="bg-[#F7F7F7] rounded-xl px-3 py-2.5 text-sm">
                  <label className={`flex items-center gap-2 font-semibold ${
                    inboxBlocked ? "text-[#777]" : ""}`}>
                    <input type="checkbox" checked={r[col.can]}
                      disabled={inboxBlocked}
                      onChange={e => patchRow(r.key,
                        { [col.can]: e.target.checked })} />
                    {col.label}</label>
                  <label className={`flex items-center gap-2 mt-1.5 ${
                    r[col.can] ? "" : "text-[#777]"}`}>
                    <input type="checkbox" checked={r[col.def]}
                      disabled={!r[col.can]}
                      onChange={e => patchRow(r.key,
                        { [col.def]: e.target.checked })} />
                    Default for this business</label>
                  {inboxBlocked &&
                    <span className="block text-xs text-[#777] mt-1">
                      Pick a specific user to enable Inbox.</span>}
                </div>;
              })}
            </div>
          </div>;
        })}
      </div>

      <button className="btn-ghost text-sm" onClick={() => setRows([...rows, {
        key: `new-${Date.now()}`, business_id: businesses[0]?.id ?? "",
        user_id: "", can_campaign: true, can_inbox: false,
        can_transactional: false, is_default_campaign: false,
        is_default_inbox: false, is_default_transactional: false }])}>
        <Plus size={14} className="inline" /> Add assignment row</button>

      {err && <div className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm" disabled={save.isPending}
          onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : "Save assignments"}</button>
      </div>
    </div></Modal>;
}

/* ------------------------------ test send / DNS ----------------------------- */

function TestSendModal({ connection, identities, onClose, onSent }:
  { connection: EmailConnection; identities: EmailIdentity[];
    onClose: () => void; onSent: (text: string) => void }) {
  const [identityId, setIdentityId] = useState(identities[0]?.id ?? "");
  const [toEmail, setToEmail] = useState("");
  const [err, setErr] = useState("");
  const send = useMutation({
    mutationFn: () => api.post<EmailActionResult>(
      `/api/v1/email-connections/${connection.id}/test-send`,
      { identity_id: identityId || undefined, to_email: toEmail.trim() }),
    onSuccess: r => onSent(r.message ||
      `Test email sent to ${toEmail.trim()} via ${connection.name}.`),
    onError: e => setErr(errText(e, "Test send failed")),
  });
  return <Modal title={`Send test email — ${connection.name}`} onClose={onClose}>
    <div className="space-y-3">
      {identities.length === 0
        ? <p className="text-sm text-[#555]">
            This connection has no identities yet. Add an identity first,
            then send a test from it.</p>
        : <>
          <Field label="Send from identity">
            <select className="input" value={identityId}
              onChange={e => setIdentityId(e.target.value)}>
              {identities.map(i =>
                <option key={i.id} value={i.id}>
                  {i.name} ({i.from_email})</option>)}
            </select></Field>
          <Field label="Recipient email">
            <input className="input" type="email" value={toEmail}
              onChange={e => setToEmail(e.target.value)}
              placeholder="you@example.com" /></Field>
        </>}
      {err && <div className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm"
          disabled={!identityId || !toEmail.includes("@") || send.isPending}
          onClick={() => send.mutate()}>
          {send.isPending ? "Sending…" : "Send test email"}</button>
      </div>
    </div></Modal>;
}

function DnsModal({ state, pending, onClose }:
  { state: NonNullable<DnsState>; pending: boolean; onClose: () => void }) {
  const r = state.result;
  const section = (label: string, status: string, records: string[],
    extra?: string) =>
    <div className="border border-[#E5E7EB] rounded-2xl p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-sm flex-1">{label}
          {extra && <span className="font-normal text-[#777]"> · {extra}</span>}
        </span>
        <Badge s={status} />
      </div>
      {records.length
        ? <ul className="mt-2 space-y-1">{records.map((rec, i) =>
            <li key={i} className="text-xs font-mono break-all bg-[#F7F7F7] rounded-lg px-2.5 py-1.5">
              {rec}</li>)}</ul>
        : <p className="text-sm text-[#777] mt-2">No record found.</p>}
    </div>;
  return <Modal title={`DNS check — ${state.identity.from_email}`}
    onClose={onClose}>
    <div className="space-y-3">
      {pending && !r && !state.error &&
        <div className="space-y-2">{[1, 2, 3].map(i =>
          <div key={i} className="h-20 rounded-2xl bg-[#F0F2F1] animate-pulse" />)}
          <p className="text-sm text-[#555]">Checking SPF, DKIM and DMARC…</p>
        </div>}
      {state.error &&
        <p className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3">
          {state.error}</p>}
      {r && <>
        <p className="text-sm text-[#555]">
          Domain <strong>{r.domain}</strong>
          {r.checked_at
            ? ` · checked ${new Date(r.checked_at).toLocaleString()}` : ""}
          {r.message ? ` · ${r.message}` : ""}</p>
        {section("SPF", r.spf.status, r.spf.records)}
        {section("DKIM", r.dkim.status, r.dkim.records,
          r.dkim.selector ? `selector ${r.dkim.selector}` : undefined)}
        {section("DMARC", r.dmarc.status, r.dmarc.records)}
        <p className="text-xs text-[#777]">
          All three should pass before sending campaigns from this domain.
          For Amazon SES, DKIM records come from the SES verified identity.</p>
      </>}
      <div className="flex justify-end">
        <button className="btn-ghost text-sm" onClick={onClose}>Close</button>
      </div>
    </div></Modal>;
}

/* Small banner reused by Email / Inbox to point at this settings section. */
export function EmailSettingsBanner({ text }: { text: string }) {
  return <div className="card p-4 flex flex-wrap items-center gap-3 bg-[#E3FAF5]">
    <Mail size={18} className="text-[#007A38] shrink-0" />
    <p className="text-sm flex-1 min-w-[240px]">{text}</p>
    <Link to="/settings?tab=email" className="btn-primary text-sm shrink-0">
      Settings → Email / SMTP</Link>
  </div>;
}

