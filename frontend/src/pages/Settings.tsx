import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import {
  canSeeSettingsTab, currentMembership, isAdminAnywhere, membershipHas,
  visibleSettingsTabs,
} from "../lib/navigation";
import { RolesSettings, UsersSettings } from "../components/UsersRoles";
import LlmSettings from "../components/LlmSettings";
import McpSettings from "../components/McpSettings";
import { ApiSettingsSection } from "../components/ApiSettings";
import NotificationSettings from "../components/NotificationSettings";
import SecuritySettings from "../components/SecuritySettings";
import EmailConnections from "../components/EmailConnections";
import AdminLogs from "../components/AdminLogs";
import { CollapsibleSection } from "../components/Collapsible";


/* Settings matrix (see lib/navigation.ts):
 * - General tab always: profile, 2FA/sessions and notifications are
 *   personal and show in every context; the businesses list shows too.
 * - Email + Logs tabs: Owner/Admin in All Businesses only (both span
 *   every business). Direct ?tab=email|logs elsewhere gets a friendly
 *   explanation, never the admin UI.
 * - Per-business sections (team, AI, API & webhooks, audit log) render
 *   only in a specific-business context, further filtered by that
 *   business's role permissions. Backend checks remain authoritative. */
export default function Settings() {
  const qc = useQueryClient();
  const { businessId, setBusinessId, me } = useAuth();
  const [params, setParams] = useSearchParams();
  const tabParam = params.get("tab");
  const tab = tabParam === "users" ? "users"
    : tabParam === "roles" ? "roles"
    : tabParam === "email" ? "email"
    : tabParam === "logs" ? "logs"
    : tabParam === "llm" ? "llm"
    : tabParam === "mcp" ? "mcp" : "general";
  const setTab = (t: string) => setParams(t === "general" ? {} : { tab: t });
  const [name, setName] = useState("");
  const [msg, setMsg] = useState("");
  const { data: businesses = [] } = useQuery({
    queryKey: ["businesses"], queryFn: api.businesses });
  const memberships = me?.memberships ?? [];
  const isAll = businessId === "all";
  const isAdmin = isAdminAnywhere(memberships);
  const tabs = visibleSettingsTabs(businessId, memberships);
  const showEmailTab = canSeeSettingsTab("email", businessId, memberships);
  const showLogsTab = canSeeSettingsTab("logs", businessId, memberships);
  const showLlmTab = canSeeSettingsTab("llm", businessId, memberships);
  const showMcpTab = canSeeSettingsTab("mcp", businessId, memberships);
  const membership = currentMembership(businessId, memberships);
  const can = (permission: string) =>
    Boolean(membership && membershipHas(membership, permission));
  const showUsersTab = canSeeSettingsTab("users", businessId, memberships);
  const showRolesTab = canSeeSettingsTab("roles", businessId, memberships);
  const activeId = isAll ? undefined : businessId;
  const active = businesses.find((b) => b.id === activeId);
  const { data: audit = [] } = useQuery({
    queryKey: ["audit", activeId],
    queryFn: () => api.audit(activeId!),
    enabled: !!activeId && can("audit.view"), retry: false });
  const create = useMutation({
    mutationFn: () => api.createBusiness(name),
    onSuccess: () => { setName("");
      qc.invalidateQueries({ queryKey: ["businesses"] });
      setMsg("Business created."); },
    onError: (e: any) => setMsg(e.message) });

  const hiddenTab = (label: string) => <section className="card p-5">
    <h2 className="font-semibold">{label}</h2>
    <p className="mt-2 text-sm text-[#555]">{!isAdmin
      ? `${label} settings are only available to Owners and Admins.`
      : `${label} covers every business, so it lives under All `
        + "Businesses. Switch to All Businesses to view it."}</p>
    <div className="mt-4 flex flex-wrap gap-2">
      {isAdmin && !isAll && <button className="btn-primary"
        onClick={() => setBusinessId("all")}>Switch to All Businesses</button>}
      <button className="btn-ghost" onClick={() => setTab("general")}>
        Back to General</button>
    </div>
  </section>;

  return <div className="space-y-4">
    <div><h1 className="text-[26px] font-semibold">Settings</h1>
      <p className="text-sm text-[#555]">{tab === "email"
        ? "System email, campaign senders and personal inboxes for all businesses."
        : tab === "logs"
          ? "Admin error and warning logs across all businesses (Owner/Admin only)."
        : tab === "llm"
          ? "OpenRouter models per AI task — global defaults with per-business overrides."
        : tab === "users"
          ? "All users, their role and business access (Admin only)."
        : tab === "roles"
          ? "Configurable roles and the permission matrix (Admin only)."
        : tab === "mcp"
          ? "MCP + chatbot tools: master/group/tool toggles, approval tiers and usage."
          : isAll
            ? "Your profile, security and notifications — plus every business you can access."
            : `Your profile and security, plus ${active?.name ?? "this business"} integrations.`}</p></div>
    <div className="flex gap-1 overflow-x-auto" role="tablist"
      aria-label="Settings sections">
      {tabs.map(({ id, label }) =>
        <button key={id} role="tab" aria-selected={tab === id}
          onClick={() => setTab(id)}
          className={`px-4 py-2 rounded-full text-sm font-semibold whitespace-nowrap ${tab === id ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{label}</button>)}
    </div>
    {tab === "users"
      ? (showUsersTab ? <UsersSettings /> : hiddenTab("Users"))
      : tab === "roles"
        ? (showRolesTab ? <RolesSettings /> : hiddenTab("User Roles"))
      : tab === "email"
      ? (showEmailTab
          ? <EmailConnections activeBusinessId={businesses[0]?.id}
              businesses={businesses} />
          : hiddenTab("Email"))
      : tab === "logs"
        ? (showLogsTab
            ? <AdminLogs businesses={businesses} />
            : hiddenTab("Logs"))
      : tab === "llm"
        ? (showLlmTab
            ? <LlmSettings businessId={activeId} businesses={businesses}
                isAll={isAll} canManage={isAdmin || can("ai.manage")} />
            : hiddenTab("LLM"))
      : tab === "mcp"
        ? (showMcpTab
            ? <McpSettings businesses={businesses} />
            : hiddenTab("MCP"))
      : <>
    {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">{msg}</p>}
    <div className="grid lg:grid-cols-2 gap-4">
      <CollapsibleSection id="settings-profile" title="Profile" className="card p-4">
        <dl className="mt-3 space-y-2 text-sm">
          <div className="flex justify-between gap-3">
            <dt className="text-[#777]">Name</dt>
            <dd className="font-medium">{me?.user.name}</dd></div>
          <div className="flex justify-between gap-3">
            <dt className="text-[#777]">Email</dt>
            <dd className="font-medium truncate">{me?.user.email}</dd></div>
          {membership && <div className="flex justify-between gap-3">
            <dt className="text-[#777]">Role in {active?.name ?? "this business"}</dt>
            <dd className="capitalize text-[#007A38] font-semibold">
              {membership.role}</dd></div>}
        </dl>
      </CollapsibleSection>
      <CollapsibleSection id="settings-businesses" title="Businesses" className="card p-4">
        <ul className="mt-3 space-y-2">{businesses.map((b) =>
          <li key={b.id} className="flex justify-between text-sm">
            <span className="font-medium">{b.name}{" "}
              <span className="text-[#777]">({b.slug} · {b.currency})</span></span>
            <span className="capitalize text-[#007A38] font-semibold">{b.role}</span>
          </li>)}</ul>
        {memberships.some((m) => membershipHas(m, "business.manage")) &&
        <form className="flex gap-2 mt-4"
          onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
          <input className="input" placeholder="New business name" value={name}
            onChange={(e) => setName(e.target.value)} required />
          <button className="btn-primary shrink-0" disabled={create.isPending}>
            Add</button></form>}
      </CollapsibleSection>
      {isAll && memberships.length > 0 &&
      <CollapsibleSection id="settings-per-business" title="Per-business settings" className="card p-4">
        <p className="text-sm text-[#555] mt-2">
          AI, API keys/webhooks and the audit log belong to one.
          Users and roles live under All Businesses → Settings → Users.
          business. Select a business to manage them:</p>
        <div className="mt-4 flex flex-wrap gap-2">
          {memberships.map((m) => <button key={m.business_id}
            className="btn-ghost" onClick={() => setBusinessId(m.business_id)}>
            {m.business_name}</button>)}
        </div>
      </CollapsibleSection>}
    </div>
    <SecuritySettings />
    <NotificationSettings />
    {!isAll && can("api_keys.manage") &&
      <ApiSettingsSection businessId={activeId} businessName={active?.name} />}
    {!isAll && can("audit.view") &&
    <CollapsibleSection id="settings-audit" defaultCollapsed
      title={`Audit log${active ? ` — ${active.name}` : ""}`} className="card p-4">
      {audit.length === 0
        ? <p className="text-sm text-[#777] mt-2">No audit entries yet.</p>
        : <ul className="mt-3 space-y-1.5 text-sm">{audit.slice(0, 20).map((a: any) =>
            <li key={a.id} className="flex gap-3">
              <span className="text-[#777] tabular-nums">
                {new Date(a.created_at).toLocaleString()}</span>
              <span className="font-medium">{a.action}</span>
              <span className="text-[#777]">{a.entity_type}</span></li>)}</ul>}
    </CollapsibleSection>}
    </>}
  </div>;
}
