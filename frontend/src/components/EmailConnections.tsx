import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle, CheckCircle2, Inbox, KeyRound, Mail, Megaphone, Pencil,
  Plus, Search, Send, ShieldCheck, Trash2,
} from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import {
  DnsCheckResult, EmailActionResult, EmailAssignment, EmailConnection,
  EmailConnectionsData, EmailIdentity, EmailPurpose, errText, errorStatus,
  hasAdminRole, useAvailableIdentities,
} from "../lib/email";
import EmailAccountWizard, {
  WizardInitial, WizardPurpose,
} from "./EmailAccountWizard";
import {
  Badge, Chip, DnsPanel, Field, Modal, healthText, providerLabel,
  sesRegionLabel, spfSuggestion, emailLooksValid,
} from "./emailShared";

/* Settings -> Email. Organised by goal, not by database model:
   system email, campaign senders and personal inboxes. Admins add/edit
   accounts through one wizard; everyone else sees only their own
   assigned senders/inboxes, read-only. Secrets are write-only. */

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
    return <div className="space-y-4" aria-label="Loading email accounts">
      {[1, 2, 3].map(i =>
        <div key={i} className="card p-6 h-32 bg-[#F0F2F1] animate-pulse" />)}
    </div>;
  if (query.isError || !query.data)
    return <div className="card p-6 text-sm">
      <p className="font-semibold text-[#B91C1C]">
        Could not load your email accounts.</p>
      <p className="text-[#555] mt-1">{errText(query.error, "Request failed")}</p>
      <button className="btn-ghost text-sm mt-3"
        onClick={() => query.refetch()}>Try again</button>
    </div>;
  return <AdminEmail data={query.data} businesses={businesses}
    currentUserEmail={me?.user.email} refresh={refresh} />;
}

/* ------------------------- read-only (regular users) ------------------------- */

const READONLY_PURPOSES: { id: EmailPurpose; label: string; hint: string }[] = [
  { id: "campaign", label: "Campaign senders",
    hint: "Addresses you can send campaigns from" },
  { id: "inbox", label: "Your inbox",
    hint: "Addresses you can reply and compose from" },
  { id: "transactional", label: "One-to-one mail",
    hint: "Addresses for individual messages" },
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
        <Mail size={18} className="text-[#007A38]" /> Your email accounts</h2>
      <p className="text-sm text-[#555] mt-2">
        These are the senders and inboxes an Owner/Admin has assigned to you.
        This view is read-only and never shows passwords — ask an admin if
        you need another sender or inbox.</p>
    </section>
    {ordered.length === 0 &&
      <div className="card p-10 text-center text-sm text-[#555]">
        No business selected, so there are no assigned accounts to show.</div>}
    {ordered.map(id => <AvailableForBusiness key={id} businessId={id}
      businessName={nameOf(id)} />)}
  </div>;
}

function AvailableForBusiness({ businessId, businessName }:
  { businessId: string; businessName: string }) {
  return <section className="card p-5">
    <h3 className="font-semibold">{businessName}</h3>
    <div className="grid md:grid-cols-3 gap-4 mt-3">
      {READONLY_PURPOSES.map(p => <AvailablePurpose key={p.id}
        businessId={businessId} purpose={p.id} label={p.label}
        hint={p.hint} />)}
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
        ? "Nothing is assigned to you for this yet."
        : errText(q.error, "Could not load your accounts.")}</p>}
    {!q.isLoading && !q.isError && items.length === 0 &&
      <p className="text-sm text-[#777]">None assigned yet.</p>}
    <ul className="space-y-2">{items.map(i =>
      <li key={`${i.identity_id}-${i.business_id}`} className="text-sm">
        <span className="font-medium">{i.name}</span>
        <span className="block text-[#555] break-all">
          {i.from_name ? `${i.from_name} <${i.from_email}>` : i.from_email}</span>
        <span className="flex flex-wrap gap-1.5 mt-1">
          {i.is_default && <Chip tone="bg-[#E3FAF5] text-[#007A38]">Default</Chip>}
          {i.health_status &&
            <Badge s={i.health_status} label={healthText(i.health_status)} />}
        </span>
      </li>)}</ul>
  </div>;
}

/* ------------------------------- admin view ------------------------------- */

type Account = {
  identity: EmailIdentity;
  connection?: EmailConnection;
  assignments: EmailAssignment[];
  isSystem: boolean; canCampaign: boolean; canInbox: boolean;
  canTransactional: boolean; warnings: string[];
};

function accountWarnings(identity: EmailIdentity,
  connection: EmailConnection | undefined,
  assignments: EmailAssignment[]): string[] {
  const warnings: string[] = [];
  if (!identity.is_active) warnings.push("Disabled");
  if (connection && !connection.is_active)
    warnings.push("Login disabled");
  if (connection?.health_status === "error")
    warnings.push(connection.health_message
      ? `Last test failed: ${connection.health_message}`
      : "Last connection test failed");
  else if (!connection?.last_checked_at && identity.is_active)
    warnings.push("Not tested yet");
  if (connection) {
    const missingSecret = connection.provider === "ses_api"
      ? !connection.has_access_key || !connection.has_secret_key
      : !connection.has_password;
    if (missingSecret) warnings.push("No password/key saved");
  }
  if (!identity.is_system && assignments.length === 0)
    warnings.push("Nobody can use it yet — edit to choose who can");
  if (assignments.some(a => a.can_inbox && !a.user_id))
    warnings.push("Inbox is legacy business-wide — assign it to specific people for omni inbox segregation");
  if (assignments.some(a => a.can_inbox) && connection &&
    !connection.imap_host)
    warnings.push("Replies won't sync (no receiving/IMAP set up)");
  return warnings;
}

type WizardState = {
  initial: WizardInitial; startPurpose: WizardPurpose;
  startBusinessId?: string;
} | null;

function AdminEmail({ data, businesses, currentUserEmail, refresh }:
  { data: EmailConnectionsData; businesses: BusinessOpt[];
    currentUserEmail?: string; refresh: () => void }) {
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [search, setSearch] = useState("");
  const [wizard, setWizard] = useState<WizardState>(null);
  const [testSendFor, setTestSendFor] = useState<Account | null>(null);
  const [dnsFor, setDnsFor] = useState<{
    account: Account; result?: DnsCheckResult; error?: string } | null>(null);
  const [busyId, setBusyId] = useState("");

  const directoryBusinesses = data.businesses.length
    ? data.businesses : businesses;
  const assignmentsOf = (identity: EmailIdentity): EmailAssignment[] =>
    identity.assignments ?? data.assignments.filter(
      a => a.identity_id === identity.id);
  const accounts: Account[] = useMemo(() => data.identities.map(identity => {
    const connection = data.connections.find(
      c => c.id === identity.connection_id);
    const assignments = assignmentsOf(identity);
    return {
      identity, connection, assignments,
      isSystem: identity.is_system,
      canCampaign: assignments.some(a => a.can_campaign),
      canInbox: assignments.some(a => a.can_inbox),
      canTransactional: assignments.some(a => a.can_transactional),
      warnings: accountWarnings(identity, connection, assignments),
    };
  }), [data]); // eslint-disable-line react-hooks/exhaustive-deps
  const unfinishedAll = data.connections.filter(c =>
    !data.identities.some(i => i.connection_id === c.id));
  const systemAccount = accounts.find(a => a.isSystem);
  const campaignAccounts = accounts.filter(a => a.canCampaign);
  const inboxAccounts = accounts.filter(a => a.canInbox);
  const campaignBusinessIds = new Set(campaignAccounts.flatMap(a =>
    a.assignments.filter(x => x.can_campaign).map(x => x.business_id)));
  const businessesWithoutCampaign = directoryBusinesses.filter(
    b => !campaignBusinessIds.has(b.id));
  const warningCount = accounts.reduce(
    (n, a) => n + a.warnings.filter(w => w !== "Not tested yet").length, 0);

  const done = (text: string) => { setMsg(text); setErr(""); refresh(); };
  const fail = (e: unknown, fallback: string) => {
    setErr(errText(e, fallback)); setMsg(""); refresh();
  };
  const openWizard = (startPurpose: WizardPurpose,
    startBusinessId?: string, initial: WizardInitial = {}) =>
    setWizard({ initial, startPurpose, startBusinessId });
  const editAccount = (account: Account) => openWizard(
    account.isSystem ? "system" : account.canCampaign ? "campaign" : "inbox",
    undefined, {
      connection: account.connection, identity: account.identity,
      assignments: account.assignments,
      sharedCount: account.connection
        ? data.identities.filter(
            i => i.connection_id === account.connection!.id).length
        : 1,
    });

  const testConnection = useMutation({
    mutationFn: (account: Account) => api.post<EmailActionResult>(
      `/api/v1/email-connections/${account.connection!.id}/test-connection`,
      { identity_id: account.identity.id }),
    onMutate: account => setBusyId(account.identity.id),
    onSuccess: (r, account) => done(
      `${account.identity.from_email}: ${r.message || r.health_message ||
        "connection works — the server accepted the login."}`),
    onError: e => fail(e, "Connection test failed — check the password " +
      "and provider settings in Edit."),
    onSettled: () => setBusyId(""),
  });
  const toggleActive = useMutation({
    mutationFn: (account: Account) => {
      const i = account.identity;
      return api.patch<EmailIdentity>(
        `/api/v1/email-connections/identities/${i.id}`, {
          connection_id: i.connection_id, name: i.name,
          from_name: i.from_name ?? "", from_email: i.from_email,
          reply_to: i.reply_to, signature: i.signature,
          daily_limit: i.daily_limit, warmup_enabled: i.warmup_enabled,
          warmup_start_cap: i.warmup_start_cap,
          warmup_daily_increment: i.warmup_daily_increment,
          is_active: !i.is_active, is_system: i.is_system });
    },
    onMutate: account => setBusyId(account.identity.id),
    onSuccess: (_r, account) => done(account.identity.is_active
      ? `${account.identity.from_email} disabled — it can no longer send or receive.`
      : `${account.identity.from_email} enabled again.`),
    onError: e => fail(e, "Could not change the account"),
    onSettled: () => setBusyId(""),
  });
  const deleteAccount = useMutation({
    mutationFn: async (account: Account) => {
      await api.del<unknown>(
        `/api/v1/email-connections/identities/${account.identity.id}`);
      const soleIdentity = account.connection && data.identities.filter(
        i => i.connection_id === account.connection!.id).length === 1;
      if (soleIdentity)
        await api.del<unknown>(
          `/api/v1/email-connections/${account.connection!.id}`);
      return soleIdentity;
    },
    onMutate: account => setBusyId(account.identity.id),
    onSuccess: (_sole, account) => done(
      `${account.identity.from_email} deleted. Past sent mail is kept.`),
    onError: e => fail(e, "Delete failed"),
    onSettled: () => setBusyId(""),
  });
  const deleteConnection = useMutation({
    mutationFn: (c: EmailConnection) =>
      api.del<unknown>(`/api/v1/email-connections/${c.id}`),
    onSuccess: (_r, c) => done(`Unfinished setup "${c.name}" deleted.`),
    onError: e => fail(e, "Delete failed"),
  });
  const dnsCheck = useMutation({
    mutationFn: (account: Account) => api.post<DnsCheckResult>(
      `/api/v1/email-connections/identities/${account.identity.id}/dns-check`,
      {}),
    onSuccess: (result, account) => setDnsFor({ account, result }),
    onError: (e, account) => setDnsFor({
      account, error: errText(e, "DNS check failed") }),
  });

  const matches = (account: Account) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    const haystack = [
      account.identity.name, account.identity.from_email,
      account.identity.from_name ?? "",
      account.connection
        ? providerLabel(account.connection.provider, account.connection.host)
        : "",
      account.isSystem ? "system" : "",
      account.canCampaign ? "campaign" : "",
      account.canInbox ? "inbox" : "",
      ...account.assignments.flatMap(a =>
        [a.business_name, a.user_name ?? "", a.user_email ?? ""]),
    ].join(" ").toLowerCase();
    return haystack.includes(q);
  };
  const visible = accounts.filter(matches);
  const unfinished = unfinishedAll.filter(c => {
    const q = search.trim().toLowerCase();
    const haystack = `${c.name} ${c.username ?? ""} ` +
      providerLabel(c.provider, c.host);
    return !q || haystack.toLowerCase().includes(q);
  });
  const groups: { id: string; title: string; hint: string;
    accounts: Account[] }[] = [
    { id: "system", title: "System email",
      hint: "Password recovery and invites",
      accounts: visible.filter(a => a.isSystem) },
    { id: "campaign", title: "Campaign senders",
      hint: "Marketing and cold-email campaigns",
      accounts: visible.filter(a => a.canCampaign) },
    { id: "inbox", title: "Personal inboxes",
      hint: "One person sending and receiving per business",
      accounts: visible.filter(a => a.canInbox) },
    { id: "other", title: "Other accounts",
      hint: "One-to-one mail only, or not assigned to anyone yet",
      accounts: visible.filter(a => !a.isSystem && !a.canCampaign &&
        !a.canInbox) },
  ].filter(g => g.accounts.length > 0);

  const checklist: { text: string; actionLabel: string;
    action: () => void }[] = [];
  if (!systemAccount) checklist.push({
    text: "No system email yet — password recovery and invites use the " +
      "server fallback until you add one (e.g. no-reply@youragency.com).",
    actionLabel: "Add system email",
    action: () => openWizard("system") });
  for (const b of businessesWithoutCampaign) checklist.push({
    text: `${b.name} has no campaign sender yet (e.g. sales@… for ${b.name}).`,
    actionLabel: `Add sender for ${b.name}`,
    action: () => openWizard("campaign", b.id) });
  if (inboxAccounts.length === 0) checklist.push({
    text: "No personal inbox yet — add your own mailbox so replies land " +
      "in the CRM inbox.",
    actionLabel: "Add my inbox",
    action: () => openWizard("inbox") });
  if (unfinishedAll.length) checklist.push({
    text: `${unfinishedAll.length} setup${unfinishedAll.length > 1 ? "s were" : " was"} ` +
      "started but not finished — finish or delete below.",
    actionLabel: "Finish setup",
    action: () => openWizard("campaign", undefined,
      { connection: unfinishedAll[0] }) });
  if (warningCount) checklist.push({
    text: `${warningCount} warning${warningCount > 1 ? "s" : ""} on existing ` +
      "accounts — see the notes on each account below.",
    actionLabel: "Review accounts",
    action: () => document.getElementById("email-accounts-list")
      ?.scrollIntoView({ behavior: "smooth" }) });

  const purposeCards = [
    { id: "system" as WizardPurpose, icon: ShieldCheck,
      title: "System email",
      hint: "Password recovery, invites and automatic CRM mail.",
      count: systemAccount ? 1 : 0,
      status: systemAccount
        ? `Configured — ${systemAccount.identity.from_email}`
        : "Missing — server fallback is used",
      ok: Boolean(systemAccount),
      warnings: systemAccount?.warnings ?? [],
      addLabel: systemAccount ? "Replace" : "Add system email" },
    { id: "campaign" as WizardPurpose, icon: Megaphone,
      title: "Campaign senders",
      hint: "Marketing and cold-email campaigns, per business.",
      count: campaignAccounts.length,
      status: campaignAccounts.length
        ? `${campaignBusinessIds.size} of ${directoryBusinesses.length} ` +
          `business${directoryBusinesses.length === 1 ? "" : "es"} covered`
        : "Missing — no business can send campaigns yet",
      ok: businessesWithoutCampaign.length === 0 &&
        campaignAccounts.length > 0,
      warnings: campaignAccounts.flatMap(a => a.warnings)
        .filter(w => w !== "Not tested yet"),
      addLabel: "Add campaign sender" },
    { id: "inbox" as WizardPurpose, icon: Inbox,
      title: "Personal inboxes",
      hint: "One person sends and receives for a business.",
      count: inboxAccounts.length,
      status: inboxAccounts.length
        ? `${inboxAccounts.length} inbox${inboxAccounts.length > 1 ? "es" : ""} set up`
        : "Missing — replies won't land in the CRM",
      ok: inboxAccounts.length > 0,
      warnings: inboxAccounts.flatMap(a => a.warnings)
        .filter(w => w !== "Not tested yet"),
      addLabel: "Add personal inbox" },
  ];

  const roleChips = (account: Account) => <>
    {account.isSystem &&
      <Chip tone="bg-[#2E2E2E] text-white">System email</Chip>}
    {account.canCampaign &&
      <Chip tone="bg-[#E3FAF5] text-[#007A38]">Campaigns</Chip>}
    {account.canInbox &&
      <Chip tone="bg-[#DBEAFE] text-[#1D4ED8]">Inbox</Chip>}
    {account.canTransactional && <Chip>One-to-one</Chip>}
    {!account.identity.is_active && <Chip>Disabled</Chip>}
  </>;
  const whoChips = (account: Account) => {
    const chips: string[] = [];
    for (const a of account.assignments) {
      const purposes = [a.can_campaign && "campaigns",
        a.can_inbox && "inbox", a.can_transactional && "one-to-one"]
        .filter(Boolean).join(" + ");
      const defaults = [a.is_default_campaign && "default sender",
        a.is_default_inbox && "default inbox",
        a.is_default_transactional && "default one-to-one"]
        .filter(Boolean).join(", ");
      chips.push(`${a.business_name} · ` +
        `${a.user_name ?? (a.can_inbox ? "shared (legacy)" : "everyone eligible")}` +
        ` · ${purposes}${defaults ? ` · ${defaults}` : ""}`);
    }
    return chips;
  };

  const accountRow = (account: Account) => {
    const { identity, connection } = account;
    const busy = busyId === identity.id;
    return <li key={identity.id}
      className="border border-[#E5E7EB] rounded-2xl p-4">
      <div className="flex flex-wrap items-start gap-3">
        <div className="flex-1 min-w-[240px]">
          <div className="font-semibold text-sm break-all">
            {identity.from_name
              ? `${identity.from_name} <${identity.from_email}>`
              : identity.from_email}
          </div>
          <div className="text-sm text-[#555] mt-0.5">
            {connection
              ? providerLabel(connection.provider, connection.host)
              : "Provider unknown"}
            {connection?.last_checked_at
              ? ` · last tested ${new Date(connection.last_checked_at)
                  .toLocaleString()}`
              : " · never tested"}
          </div>
          <div className="flex flex-wrap gap-1.5 mt-2">
            {roleChips(account)}
            <Badge s={identity.is_active
              ? (connection?.health_status ?? "unknown") : "disabled"}
              label={identity.is_active
                ? healthText(connection?.health_status) : "Disabled"} />
          </div>
          {whoChips(account).length > 0 &&
            <div className="flex flex-wrap gap-1.5 mt-1.5">
              {whoChips(account).map(chip =>
                <Chip key={chip}>{chip}</Chip>)}
            </div>}
          {account.warnings.length > 0 &&
            <ul className="mt-2 space-y-1">
              {account.warnings.map(w =>
                <li key={w} className="text-xs font-semibold text-[#92400E] flex gap-1.5">
                  <AlertTriangle size={13} className="shrink-0 mt-px" />{w}</li>)}
            </ul>}
          <details className="mt-2.5">
            <summary className="text-xs font-semibold text-[#555] cursor-pointer">
              Details</summary>
            <div className="text-xs text-[#555] mt-1.5 space-y-1 break-all">
              <p>Account label: {identity.name}
                {identity.reply_to ? ` · reply-to ${identity.reply_to}` : ""}
                {" "}· daily limit {identity.daily_limit}
                {identity.warmup_enabled
                  ? ` · warmup from ${identity.warmup_start_cap} ` +
                    `+${identity.warmup_daily_increment}/day` : ""}</p>
              {connection && <>
                <p>Login: {connection.name}
                  {connection.provider === "ses_api"
                    ? ` · Amazon SES API · ${sesRegionLabel(connection.region)}` +
                      (connection.configuration_set
                        ? ` · configuration set ${connection.configuration_set}`
                        : "")
                    : ` · ${connection.host ?? "—"}:${connection.port ?? "—"}` +
                      (connection.use_tls ? " · STARTTLS" : "") +
                      (connection.use_ssl ? " · SSL" : "") +
                      (connection.username ? ` · ${connection.username}` : "") +
                      (connection.region
                        ? ` · ${sesRegionLabel(connection.region)}` : "")}
                </p>
                {connection.imap_host &&
                  <p>Receiving (IMAP): {connection.imap_host}:
                    {connection.imap_port ?? 993}
                    {connection.imap_use_ssl ? " · SSL" : ""} · folder{" "}
                    {connection.imap_folder || "INBOX"}
                    {connection.imap_username
                      ? ` · ${connection.imap_username}` : ""}</p>}
                <p className="flex flex-wrap items-center gap-1.5">
                  <KeyRound size={12} />
                  {connection.provider === "ses_api"
                    ? `Access key ${connection.has_access_key ? "saved" : "not set"}` +
                      ` · secret key ${connection.has_secret_key ? "saved" : "not set"}`
                    : `Password ${connection.has_password ? "saved" : "not set"}`}
                  {connection.imap_host &&
                    ` · receiving password ${connection.has_imap_password
                      ? "saved" : "not set"}`}
                  {" "}(never shown)</p>
                {connection.health_message &&
                  <p>Last test: {connection.health_message}</p>}
              </>}
            </div>
          </details>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <button className="btn-ghost text-sm" onClick={() => editAccount(account)}>
            <Pencil size={14} className="inline mr-1" />Edit</button>
          <button className="btn-ghost text-sm"
            disabled={busy || !connection}
            onClick={() => testConnection.mutate(account)}>
            {busy ? "Working…" : "Test"}</button>
          <button className="btn-ghost text-sm" disabled={!connection}
            onClick={() => setTestSendFor(account)}>
            <Send size={14} className="inline mr-1" />Send test</button>
          <button className="btn-ghost text-sm" disabled={dnsCheck.isPending}
            onClick={() => { setDnsFor({ account }); dnsCheck.mutate(account); }}>
            <ShieldCheck size={14} className="inline mr-1" />Domain check</button>
          <button className="btn-ghost text-sm" disabled={busy}
            onClick={() => toggleActive.mutate(account)}>
            {identity.is_active ? "Disable" : "Enable"}</button>
          <button className="btn-ghost text-sm !text-[#B91C1C]" disabled={busy}
            aria-label={`Delete ${identity.from_email}`}
            onClick={() => { if (confirm(
              `Delete ${identity.from_email}? It will stop sending and ` +
              "receiving. Past sent mail and conversations are kept."))
              deleteAccount.mutate(account); }}>
            <Trash2 size={14} className="inline mr-1" />Delete</button>
        </div>
      </div>
    </li>;
  };

  return <div className="space-y-4">
    <section className="card p-5">
      <div className="flex flex-wrap items-start gap-3">
        <div className="flex-1 min-w-[260px]">
          <h2 className="font-semibold flex items-center gap-2">
            <Mail size={18} className="text-[#007A38]" /> Email accounts</h2>
          <p className="text-sm text-[#555] mt-2 max-w-3xl">
            Three jobs, set up once for all businesses: <strong>system
            email</strong> for password recovery and invites,{" "}
            <strong>campaign senders</strong> per business (e.g.
            sales@khutbif-ai.hu), and a <strong>personal inbox</strong> per
            person. One account can do more than one job — except system
            email, which never sends campaigns.</p>
        </div>
        <button className="btn-primary text-sm shrink-0"
          onClick={() => openWizard(
            !systemAccount ? "system"
              : businessesWithoutCampaign.length ? "campaign" : "inbox",
            businessesWithoutCampaign[0]?.id)}>
          <Plus size={15} className="inline mr-1" />Add email account</button>
      </div>
      <div className="grid md:grid-cols-3 gap-3 mt-4">
        {purposeCards.map(card => {
          const Icon = card.icon;
          return <div key={card.id}
            className="border border-[#E5E7EB] rounded-2xl p-4 flex flex-col">
            <div className="flex items-center gap-2">
              <Icon size={19} className="text-[#007A38]" />
              <h3 className="font-semibold text-sm flex-1">{card.title}</h3>
              <span className="text-lg font-semibold tabular-nums">
                {card.count}</span>
            </div>
            <p className="text-sm text-[#555] mt-1.5">{card.hint}</p>
            <p className={`text-sm font-semibold mt-2 flex items-center gap-1.5 ${
              card.ok ? "text-[#007A38]" : "text-[#92400E]"}`}>
              {card.ok
                ? <CheckCircle2 size={15} className="shrink-0" />
                : <AlertTriangle size={15} className="shrink-0" />}
              {card.status}</p>
            {card.warnings.length > 0 &&
              <p className="text-xs text-[#92400E] mt-1">
                {card.warnings.length} warning
                {card.warnings.length > 1 ? "s" : ""} — see accounts below.</p>}
            <button className="btn-ghost text-sm mt-3 self-start"
              onClick={() => openWizard(card.id,
                card.id === "campaign"
                  ? businessesWithoutCampaign[0]?.id : undefined)}>
              <Plus size={14} className="inline mr-1" />{card.addLabel}</button>
          </div>;
        })}
      </div>
    </section>

    {checklist.length > 0 &&
      <section className="card p-5" aria-label="Email setup checklist">
        <h3 className="font-semibold text-sm">Setup checklist</h3>
        <ul className="mt-2.5 space-y-2.5">
          {checklist.map(item =>
            <li key={item.text}
              className="flex flex-wrap items-center gap-2.5 text-sm">
              <span className="w-5 h-5 rounded-full border-2 border-[#C9C9C9] shrink-0"
                aria-hidden="true" />
              <span className="flex-1 min-w-[240px] text-[#555]">{item.text}</span>
              <button className="btn-ghost text-sm shrink-0"
                onClick={item.action}>{item.actionLabel}</button>
            </li>)}
        </ul>
      </section>}

    {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">{msg}</p>}
    {err && <p className="text-sm bg-[#FEE2E2] text-[#B91C1C] rounded-xl px-4 py-3">{err}</p>}

    <section className="card p-5" id="email-accounts-list">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="font-semibold flex-1 min-w-[180px]">
          Your email accounts ({accounts.length})</h3>
        {accounts.length > 0 &&
          <div className="relative flex-1 max-w-sm min-w-[220px]">
            <Search size={16}
              className="absolute left-3 top-1/2 -translate-y-1/2 text-[#777]" />
            <input className="input !pl-9" value={search}
              aria-label="Search email accounts"
              placeholder="Search address, business, person…"
              onChange={e => setSearch(e.target.value)} />
          </div>}
      </div>
      {accounts.length === 0 && unfinished.length === 0
        ? <div className="text-center py-10">
            <Mail className="mx-auto text-[#00B14F]" size={32} />
            <p className="font-semibold mt-2">No email accounts yet</p>
            <p className="text-sm text-[#555] mt-1 max-w-md mx-auto">
              Start with system email for password recovery, then add a
              campaign sender like sales@khutbif-ai.hu and your personal inbox.</p>
            <button className="btn-primary text-sm mt-4"
              onClick={() => openWizard("system")}>
              <Plus size={15} className="inline mr-1" />Add email account</button>
          </div>
        : visible.length === 0 && unfinished.length === 0
          ? <p className="text-sm text-[#555] mt-4">
              No accounts match “{search}”.{" "}
              <button className="font-semibold text-[#007A38]"
                onClick={() => setSearch("")}>Clear search</button></p>
          : <div className="space-y-5 mt-4">
              {groups.map(group =>
                <div key={group.id}>
                  <h4 className="font-semibold text-sm">{group.title}
                    <span className="font-normal text-[#777]">
                      {" "}· {group.hint}</span></h4>
                  <ul className="space-y-2 mt-2">
                    {group.accounts.map(accountRow)}</ul>
                </div>)}
              {unfinished.length > 0 &&
                <div>
                  <h4 className="font-semibold text-sm">Needs finishing
                    <span className="font-normal text-[#777]">
                      {" "}· setup was started but no sender was saved yet</span></h4>
                  <ul className="space-y-2 mt-2">
                    {unfinished.map(c =>
                      <li key={c.id}
                        className="border border-[#E5E7EB] rounded-2xl p-4 flex flex-wrap items-center gap-3">
                        <div className="flex-1 min-w-[220px]">
                          <div className="font-semibold text-sm">{c.name}</div>
                          <div className="text-sm text-[#555]">
                            {providerLabel(c.provider, c.host)}
                            {c.username ? ` · ${c.username}` : ""}
                            {" "}· not sending anything yet</div>
                        </div>
                        <button className="btn-primary text-sm"
                          onClick={() => openWizard("campaign", undefined,
                            { connection: c })}>Finish setup</button>
                        <button className="btn-ghost text-sm !text-[#B91C1C]"
                          onClick={() => { if (confirm(
                            `Delete the unfinished setup "${c.name}"?`))
                            deleteConnection.mutate(c); }}>
                          <Trash2 size={14} className="inline mr-1" />Delete</button>
                      </li>)}
                  </ul>
                </div>}
            </div>}
    </section>

    {wizard && <EmailAccountWizard
      initial={wizard.initial} startPurpose={wizard.startPurpose}
      startBusinessId={wizard.startBusinessId}
      businesses={directoryBusinesses} users={data.users}
      currentUserEmail={currentUserEmail}
      onClose={() => setWizard(null)}
      onSaved={message => { setWizard(null); done(message); }}
      refresh={refresh} />}
    {testSendFor && <TestSendModal account={testSendFor}
      currentUserEmail={currentUserEmail}
      onClose={() => setTestSendFor(null)}
      onSent={text => { setTestSendFor(null); done(text); }} />}
    {dnsFor && <Modal title={`Domain check — ${dnsFor.account.identity.from_email}`}
      onClose={() => setDnsFor(null)} wide>
      <div className="space-y-3">
        {dnsCheck.isPending && !dnsFor.result && !dnsFor.error &&
          <div className="space-y-2">{[1, 2, 3].map(i =>
            <div key={i} className="h-20 rounded-2xl bg-[#F0F2F1] animate-pulse" />)}
            <p className="text-sm text-[#555]">
              Checking SPF, DKIM and DMARC…</p></div>}
        {dnsFor.error &&
          <p className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3">
            {dnsFor.error}</p>}
        {dnsFor.result && <DnsPanel result={dnsFor.result}
          spfSuggested={dnsFor.account.connection
            ? spfSuggestion(dnsFor.account.connection) : null} />}
        <div className="flex justify-end">
          <button className="btn-ghost text-sm"
            onClick={() => setDnsFor(null)}>Close</button>
        </div>
      </div>
    </Modal>}
  </div>;
}

function TestSendModal({ account, currentUserEmail, onClose, onSent }:
  { account: Account; currentUserEmail?: string;
    onClose: () => void; onSent: (text: string) => void }) {
  const [toEmail, setToEmail] = useState(currentUserEmail ?? "");
  const [error, setError] = useState("");
  const send = useMutation({
    mutationFn: () => api.post<EmailActionResult>(
      `/api/v1/email-connections/${account.connection!.id}/test-send`,
      { identity_id: account.identity.id, to_email: toEmail.trim() }),
    onSuccess: r => onSent(r.message ||
      `Test email sent from ${account.identity.from_email} to ` +
      `${toEmail.trim()} — check that inbox.`),
    onError: e => setError(errText(e, "Test send failed")),
  });
  return <Modal title={`Send test email from ${account.identity.from_email}`}
    onClose={onClose}>
    <div className="space-y-3">
      <Field label="Send the test to">
        <input className="input" type="email" value={toEmail}
          onChange={e => setToEmail(e.target.value)}
          placeholder="you@example.com" /></Field>
      {error &&
        <p className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3">
          {error}</p>}
      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm"
          disabled={!emailLooksValid(toEmail) || send.isPending}
          onClick={() => send.mutate()}>
          {send.isPending ? "Sending…" : "Send test email"}</button>
      </div>
    </div>
  </Modal>;
}

/* Small banner reused by Email / Inbox to point at this settings section.
 * Settings -> Email is Owner/Admin in All Businesses only, so the button
 * switches context first and is hidden for everyone else. */
export function EmailSettingsBanner({ text }: { text: string }) {
  const { me, setBusinessId } = useAuth();
  const navigate = useNavigate();
  const isAdmin = hasAdminRole(me?.memberships);
  return <div className="card p-4 flex flex-wrap items-center gap-3 bg-[#E3FAF5]">
    <Mail size={18} className="text-[#007A38] shrink-0" />
    <p className="text-sm flex-1 min-w-[240px]">{text}</p>
    {isAdmin && <button className="btn-primary text-sm shrink-0"
      onClick={() => { setBusinessId("all"); navigate("/settings?tab=email"); }}>
      Settings → Email</button>}
  </div>;
}
