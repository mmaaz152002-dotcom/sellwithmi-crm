import { useMemo, useRef, useState } from "react";
import {
  AlertTriangle, ArrowLeft, ArrowRight, CheckCircle2, Cloud, Eye, EyeOff,
  Inbox, Mail, Megaphone, Send, Server, ShieldCheck,
} from "lucide-react";
import { api } from "../lib/api";
import {
  DnsCheckResult, EmailActionResult, EmailAssignment, EmailConnection,
  EmailConnectionsData, EmailIdentity, EmailProvider, errText,
} from "../lib/email";
import {
  DnsPanel, Field, Modal, SES_REGIONS, emailLooksValid, sesRegionLabel,
  sesSmtpHost, spfSuggestion,
} from "./emailShared";

/* One "Add email account" wizard for every purpose. The user thinks in
   goals (system mail / campaign sender / personal inbox); underneath it
   creates connection -> identity -> assignments via the existing APIs.
   If a step fails mid-save, retrying reuses the already-created
   connection/identity (PATCH instead of POST) — never duplicates. */

export type WizardPurpose = "system" | "campaign" | "inbox";
type PresetId = "google" | "microsoft" | "ses_smtp" | "ses_api" | "custom";

export type WizardInitial = {
  connection?: EmailConnection;
  identity?: EmailIdentity;
  assignments?: EmailAssignment[];
  /** How many identities share this connection (edit affects them all). */
  sharedCount?: number;
};

const PRESETS: { id: PresetId; label: string; hint: string;
  host: string; port: number; imapHost: string }[] = [
  { id: "google", label: "Google Workspace / Gmail",
    hint: "Your Google mailbox — needs an app password",
    host: "smtp.gmail.com", port: 587, imapHost: "imap.gmail.com" },
  { id: "microsoft", label: "Microsoft 365",
    hint: "Outlook / Microsoft 365 mailbox",
    host: "smtp.office365.com", port: 587, imapHost: "outlook.office365.com" },
  { id: "ses_smtp", label: "Amazon SES (SMTP)",
    hint: "Best for campaigns — SES SMTP credentials",
    host: "", port: 587, imapHost: "" },
  { id: "ses_api", label: "Amazon SES (API keys)",
    hint: "SES via AWS access keys, no SMTP login",
    host: "", port: 587, imapHost: "" },
  { id: "custom", label: "Custom email server",
    hint: "Any other provider — you enter the server details",
    host: "", port: 587, imapHost: "" },
];
const presetOf = (id: PresetId) => PRESETS.find(p => p.id === id)!;
const providerOf = (id: PresetId): EmailProvider =>
  id === "ses_smtp" ? "ses_smtp" : id === "ses_api" ? "ses_api" : "smtp";

function detectPreset(c?: EmailConnection): PresetId {
  if (!c) return "google";
  if (c.provider === "ses_smtp") return "ses_smtp";
  if (c.provider === "ses_api") return "ses_api";
  if (c.host === "smtp.gmail.com") return "google";
  if (c.host === "smtp.office365.com") return "microsoft";
  return "custom";
}

type AssignmentRowOut = {
  business_id: string; user_id: string | null;
  can_campaign: boolean; can_inbox: boolean; can_transactional: boolean;
  is_default_campaign: boolean; is_default_inbox: boolean;
  is_default_transactional: boolean;
};

type Form = {
  primary: WizardPurpose;
  alsoCampaign: boolean; alsoInbox: boolean;
  alsoTransactional: boolean; alsoSystem: boolean;
  preset: PresetId;
  region: string; configSet: string;
  host: string; port: number; useTls: boolean; useSsl: boolean;
  imapOn: boolean; imapHost: string; imapPort: number; imapSsl: boolean;
  imapFolder: string; imapSamePassword: boolean;
  username: string; password: string;
  accessKey: string; secretKey: string;
  imapUsername: string; imapPassword: string;
  fromName: string; fromEmail: string; replyTo: string;
  accountName: string; connectionName: string;
  signature: string; dailyLimit: number;
  warmup: boolean; warmupStart: number; warmupInc: number;
  isActive: boolean;
  campaignBusinessIds: string[]; transactionalBusinessIds: string[];
  campaignMode: "all" | "selected"; campaignUserIds: string[];
  inboxBusinessId: string; inboxUserIds: string[];
  defaultCampaign: boolean; defaultInbox: boolean;
  defaultTransactional: boolean; keepExtra: boolean;
};

const wantSystem = (f: Form) => f.primary === "system" || f.alsoSystem;
const wantCampaign = (f: Form) => f.primary === "campaign" || f.alsoCampaign;
const wantInbox = (f: Form) => f.primary === "inbox" || f.alsoInbox;
const wantTransactional = (f: Form) => f.alsoTransactional;

function initialForm(initial: WizardInitial, startPurpose: WizardPurpose,
  startBusinessId: string | undefined,
  businesses: { id: string; name: string }[]):
  { form: Form; extraRows: AssignmentRowOut[]; legacyInbox: boolean } {
  const { connection: c, identity: i } = initial;
  const rows = initial.assignments ?? [];
  const preset = detectPreset(c);
  const campaignRows = rows.filter(r => r.can_campaign);
  const transactionalRows = rows.filter(r => r.can_transactional);
  const inboxRows = rows.filter(r => r.can_inbox && r.user_id);
  const legacyInbox = rows.some(r => r.can_inbox && !r.user_id);
  const firstBusiness = startBusinessId ?? businesses[0]?.id ?? "";
  const primary: WizardPurpose = i?.is_system ? "system"
    : campaignRows.length && !inboxRows.length ? "campaign"
    : inboxRows.length && !campaignRows.length ? "inbox"
    : campaignRows.length ? "campaign" : startPurpose;
  const form: Form = {
    primary,
    alsoCampaign: primary !== "campaign" && campaignRows.length > 0,
    alsoInbox: primary !== "inbox" && inboxRows.length > 0,
    alsoTransactional: transactionalRows.length > 0,
    alsoSystem: primary !== "system" && Boolean(i?.is_system),
    preset,
    region: c?.region || "eu-central-1",
    configSet: c?.configuration_set ?? "",
    host: c?.host ?? presetOf(preset).host,
    port: c?.port ?? presetOf(preset).port,
    useTls: c?.use_tls ?? true, useSsl: c?.use_ssl ?? false,
    imapOn: Boolean(c?.imap_host) ||
      ((primary === "inbox" || inboxRows.length > 0) &&
        Boolean(presetOf(preset).imapHost)),
    imapHost: c?.imap_host ?? presetOf(preset).imapHost,
    imapPort: c?.imap_port ?? 993, imapSsl: c?.imap_use_ssl ?? true,
    imapFolder: c?.imap_folder || "INBOX", imapSamePassword: true,
    username: c?.username ?? "", password: "",
    accessKey: "", secretKey: "",
    imapUsername: c?.imap_username ?? "", imapPassword: "",
    fromName: i?.from_name ?? "", fromEmail: i?.from_email ?? "",
    replyTo: i?.reply_to ?? "",
    accountName: i?.name ?? "", connectionName: c?.name ?? "",
    signature: i?.signature ?? "", dailyLimit: i?.daily_limit ?? 100,
    warmup: i?.warmup_enabled ?? false,
    warmupStart: i?.warmup_start_cap ?? 10,
    warmupInc: i?.warmup_daily_increment ?? 5,
    isActive: i?.is_active ?? true,
    campaignBusinessIds: campaignRows.length
      ? [...new Set(campaignRows.map(r => r.business_id))]
      : [firstBusiness].filter(Boolean),
    transactionalBusinessIds: transactionalRows.length
      ? [...new Set(transactionalRows.filter(r => !r.user_id)
          .map(r => r.business_id))]
      : [firstBusiness].filter(Boolean),
    campaignMode: campaignRows.some(r => r.user_id) &&
      !campaignRows.some(r => !r.user_id) ? "selected" : "all",
    campaignUserIds: [...new Set(campaignRows
      .map(r => r.user_id).filter((u): u is string => Boolean(u)))],
    inboxBusinessId: inboxRows[0]?.business_id ?? firstBusiness,
    inboxUserIds: [...new Set(inboxRows
      .filter(r => r.business_id === (inboxRows[0]?.business_id ?? firstBusiness))
      .map(r => r.user_id).filter((u): u is string => Boolean(u)))],
    defaultCampaign: campaignRows.some(r => r.is_default_campaign),
    defaultInbox: inboxRows.some(r => r.is_default_inbox),
    defaultTransactional:
      transactionalRows.some(r => r.is_default_transactional),
    keepExtra: true,
  };
  if (preset === "ses_smtp" && !c?.host)
    form.host = sesSmtpHost(form.region);
  // Existing access the simple model cannot express is kept verbatim
  // (extra inbox people, per-person transactional, …) unless unticked.
  const modeled = buildRows(form, [], businessesUsersStub(rows));
  const key = (r: AssignmentRowOut) =>
    `${r.business_id}:${r.user_id ?? ""}`;
  const extraRows: AssignmentRowOut[] = rows
    .filter(r => !(r.can_inbox && !r.user_id)) // legacy shared inbox: dropped
    .filter(r => {
      const m = modeled.find(x => key(x) ===
        `${r.business_id}:${r.user_id ?? ""}`);
      if (!m) return true;
      return (r.can_campaign && !m.can_campaign) ||
        (r.can_inbox && !m.can_inbox) ||
        (r.can_transactional && !m.can_transactional);
    })
    .map(r => ({
      business_id: r.business_id, user_id: r.user_id,
      can_campaign: r.can_campaign, can_inbox: r.can_inbox,
      can_transactional: r.can_transactional,
      is_default_campaign: r.is_default_campaign,
      is_default_inbox: r.is_default_inbox,
      is_default_transactional: r.is_default_transactional,
    }));
  return { form, extraRows, legacyInbox };
}

/** buildRows only needs memberships to expand selected campaign users;
    for the initial extra-row diff the existing rows themselves prove
    membership, so synthesize a directory from them. */
function businessesUsersStub(rows: EmailAssignment[]):
  EmailConnectionsData["users"] {
  const byUser = new Map<string, EmailConnectionsData["users"][number]>();
  for (const r of rows) {
    if (!r.user_id) continue;
    const entry = byUser.get(r.user_id) ?? {
      id: r.user_id, name: r.user_name ?? "", email: r.user_email ?? "",
      memberships: [] };
    entry.memberships.push({ business_id: r.business_id, role: "" });
    byUser.set(r.user_id, entry);
  }
  return [...byUser.values()];
}

function buildRows(f: Form, extraRows: AssignmentRowOut[],
  users: EmailConnectionsData["users"]): AssignmentRowOut[] {
  const map = new Map<string, AssignmentRowOut>();
  const put = (row: AssignmentRowOut) => {
    const key = `${row.business_id}:${row.user_id ?? ""}`;
    const prev = map.get(key);
    if (!prev) { map.set(key, { ...row }); return; }
    prev.can_campaign ||= row.can_campaign;
    prev.can_inbox ||= row.can_inbox;
    prev.can_transactional ||= row.can_transactional;
    prev.is_default_campaign ||= row.is_default_campaign;
    prev.is_default_inbox ||= row.is_default_inbox;
    prev.is_default_transactional ||= row.is_default_transactional;
  };
  const blank = (business_id: string, user_id: string | null):
    AssignmentRowOut => ({
      business_id, user_id, can_campaign: false, can_inbox: false,
      can_transactional: false, is_default_campaign: false,
      is_default_inbox: false, is_default_transactional: false });
  if (wantCampaign(f) && !wantSystem(f)) {
    for (const businessId of f.campaignBusinessIds) {
      if (f.campaignMode === "all") {
        const row = blank(businessId, null);
        row.can_campaign = true;
        row.is_default_campaign = f.defaultCampaign;
        put(row);
      } else {
        for (const userId of f.campaignUserIds) {
          const member = users.find(u => u.id === userId)
            ?.memberships.some(m => m.business_id === businessId);
          if (!member) continue;
          const row = blank(businessId, userId);
          row.can_campaign = true;
          row.is_default_campaign = f.defaultCampaign;
          put(row);
        }
      }
    }
  }
  if (wantTransactional(f)) {
    for (const businessId of f.transactionalBusinessIds) {
      const row = blank(businessId, null);
      row.can_transactional = true;
      row.is_default_transactional = f.defaultTransactional;
      put(row);
    }
  }
  if (wantInbox(f) && f.inboxBusinessId) {
    for (const userId of f.inboxUserIds) {
      const row = blank(f.inboxBusinessId, userId);
      row.can_inbox = true;
      row.is_default_inbox = f.defaultInbox;
      put(row);
    }
  }
  if (f.keepExtra) {
    for (const row of extraRows) {
      const copy = { ...row };
      if (wantSystem(f)) {
        copy.can_campaign = false; copy.is_default_campaign = false;
      }
      if (copy.can_inbox && !copy.user_id) continue;
      if (!copy.can_campaign && !copy.can_inbox && !copy.can_transactional)
        continue;
      put(copy);
    }
  }
  // Defaults must not point at a purpose the row does not allow, and the
  // API allows only one default per business + purpose.
  const seenDefaults = new Set<string>();
  for (const row of map.values()) {
    for (const flag of ["is_default_campaign",
        "is_default_transactional"] as const) {
      if (!row[flag]) continue;
      const scope = `${flag}:${row.business_id}`;
      if (seenDefaults.has(scope)) row[flag] = false;
      else seenDefaults.add(scope);
    }
  }
  for (const row of map.values()) {
    if (!row.can_campaign) row.is_default_campaign = false;
    if (!row.can_inbox) row.is_default_inbox = false;
    if (!row.can_transactional) row.is_default_transactional = false;
  }
  return [...map.values()];
}

const PURPOSE_CARDS: { id: WizardPurpose; label: string; hint: string;
  example: string; icon: typeof Mail }[] = [
  { id: "system", label: "System email",
    hint: "Password recovery, invites and other automatic mail from the CRM itself.",
    example: "Example: no-reply@youragency.com", icon: ShieldCheck },
  { id: "campaign", label: "Campaign sender",
    hint: "Marketing and cold-email campaigns for one or more businesses.",
    example: "Example: sales@khutbif-ai.hu for Khutbif AI campaigns",
    icon: Megaphone },
  { id: "inbox", label: "Personal inbox",
    hint: "One or more people send and receive mail for a business inside the CRM omni inbox (shared mailbox supported).",
    example: "Example: your own name@ address as your inbox", icon: Inbox },
];

const STEPS = ["What is it for?", "Email provider", "Account details",
  "Who can use it?", "Test & finish"];

export default function EmailAccountWizard({ initial, startPurpose,
  startBusinessId, businesses, users, currentUserEmail, onClose, onSaved,
  refresh }:
  { initial: WizardInitial; startPurpose: WizardPurpose;
    startBusinessId?: string;
    businesses: { id: string; name: string }[];
    users: EmailConnectionsData["users"];
    currentUserEmail?: string;
    onClose: () => void; onSaved: (message: string) => void;
    refresh: () => void }) {
  const seed = useMemo(() => initialForm(initial, startPurpose,
    startBusinessId, businesses), []); // eslint-disable-line react-hooks/exhaustive-deps
  const [form, setForm] = useState<Form>(seed.form);
  const [step, setStep] = useState(0);
  const [touched, setTouched] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState("");
  const [saveError, setSaveError] = useState("");
  const [savedIds, setSavedIds] = useState<{
    connectionId: string; identityId: string } | null>(
    initial.connection && initial.identity
      ? { connectionId: initial.connection.id,
          identityId: initial.identity.id } : null);
  const [testResult, setTestResult] = useState("");
  const [testError, setTestError] = useState("");
  const [testing, setTesting] = useState("");
  const [testTo, setTestTo] = useState(currentUserEmail ?? "");
  const [dns, setDns] = useState<DnsCheckResult | null>(null);
  const [showSecret, setShowSecret] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const createdRef = useRef<{ connectionId?: string; identityId?: string }>({
    connectionId: initial.connection?.id,
    identityId: initial.identity?.id });
  const secretSavedRef = useRef(false);
  const isEdit = Boolean(initial.identity);
  const patch = (p: Partial<Form>) => {
    setForm(prev => ({ ...prev, ...p })); setDirty(true);
  };
  const businessName = (id: string) =>
    businesses.find(b => b.id === id)?.name ?? "Business";
  const userName = (id: string) =>
    users.find(u => u.id === id)?.name ?? "User";
  const membersOf = (businessId: string) => users.filter(u =>
    u.memberships.some(m => m.business_id === businessId));

  const applyPreset = (preset: PresetId) => {
    const p = presetOf(preset);
    patch({
      preset,
      host: preset === "ses_smtp" ? sesSmtpHost(form.region) : p.host,
      port: p.port, useTls: true, useSsl: false,
      imapHost: p.imapHost, imapPort: 993, imapSsl: true,
      imapOn: wantInbox(form) && Boolean(p.imapHost),
    });
  };
  const applyPrimary = (primary: WizardPurpose) => {
    const next = { ...form, primary,
      alsoCampaign: primary === "campaign" ? false : form.alsoCampaign,
      alsoInbox: primary === "inbox" ? false : form.alsoInbox,
      alsoSystem: primary === "system" ? false : form.alsoSystem };
    if (wantInbox(next) && presetOf(next.preset).imapHost && !next.imapOn)
      next.imapOn = true;
    setForm(next); setDirty(true);
  };

  /* ------------------------------ validation ------------------------------ */
  const stepErrors = (s: number): string[] => {
    const errors: string[] = [];
    if (s === 0) {
      if (wantSystem(form) && wantCampaign(form))
        errors.push("System email can never send campaigns, so one account " +
          "cannot be both. Keep system email separate and add a second " +
          "account for campaigns.");
      if (wantInbox(form) && !form.inboxBusinessId)
        errors.push("Pick the business this inbox belongs to (next steps " +
          "ask who the person is).");
    }
    if (s === 1) {
      if (form.preset === "custom" && !form.host.trim())
        errors.push("Enter your provider's outgoing (SMTP) server name.");
      if ((form.preset === "ses_smtp" || form.preset === "ses_api") &&
        !form.region.trim())
        errors.push("Pick the Amazon SES region where your domain is verified.");
      if (form.imapOn && !form.imapHost.trim())
        errors.push("Enter the incoming (IMAP) server, or turn receiving off " +
          "in Advanced.");
    }
    if (s === 2) {
      if (!emailLooksValid(form.fromEmail))
        errors.push("Enter the email address mail will be sent from.");
      if (form.replyTo && !emailLooksValid(form.replyTo))
        errors.push("Reply-to must be a valid email address, or leave it empty.");
      const hasPassword = initial.connection?.has_password ||
        secretSavedRef.current;
      if (form.preset === "ses_api") {
        if (!form.accessKey.trim() && !initial.connection?.has_access_key)
          errors.push("Enter the AWS access key ID.");
        if (!form.secretKey && !initial.connection?.has_secret_key)
          errors.push("Enter the AWS secret access key.");
      } else {
        if (form.preset === "ses_smtp" && !form.username.trim())
          errors.push("Enter the SES SMTP username (created in the SES console).");
        if (!form.password && !hasPassword)
          errors.push(form.preset === "google"
            ? "Enter the Google app password for this mailbox."
            : "Enter the password for this email account.");
      }
      if (form.imapOn && !form.imapSamePassword && !form.imapPassword &&
        !initial.connection?.has_imap_password)
        errors.push("Enter the receiving (IMAP) password, or tick " +
          "“same password as sending”.");
    }
    if (s === 3) {
      if (wantCampaign(form)) {
        if (!form.campaignBusinessIds.length)
          errors.push("Pick at least one business for campaigns.");
        if (form.campaignMode === "selected") {
          if (!form.campaignUserIds.length)
            errors.push("Pick who may send campaigns, or allow everyone eligible.");
          for (const businessId of form.campaignBusinessIds) {
            const anyMember = form.campaignUserIds.some(userId =>
              users.find(u => u.id === userId)?.memberships
                .some(m => m.business_id === businessId));
            if (!anyMember)
              errors.push(`None of the selected people belong to ` +
                `${businessName(businessId)} — pick someone from that business.`);
          }
        }
      }
      if (wantTransactional(form) && !form.transactionalBusinessIds.length &&
        !(form.keepExtra && seed.extraRows.some(r => r.can_transactional)))
        errors.push("Pick at least one business for one-to-one mail.");
      if (wantInbox(form)) {
        if (!form.inboxBusinessId)
          errors.push("Pick the business this inbox belongs to.");
        if (!form.inboxUserIds.length)
          errors.push("Pick at least one person for this inbox — tick " +
            "several for a shared mailbox (info@, sales@).");
        else if (form.inboxBusinessId &&
          form.inboxUserIds.some(id => !membersOf(form.inboxBusinessId)
            .some(u => u.id === id)))
          errors.push("A selected person is not a member of the selected business.");
      }
    }
    return errors;
  };
  const allErrors = [0, 1, 2, 3].flatMap(stepErrors);
  const currentErrors = touched ? stepErrors(step) : [];

  /* --------------------------------- save --------------------------------- */
  const save = async () => {
    if (allErrors.length) {
      setTouched(true);
      setSaveError(allErrors[0]);
      const badStep = [0, 1, 2, 3].find(s => stepErrors(s).length);
      if (badStep !== undefined) setStep(badStep);
      return;
    }
    setSaveError(""); setTestResult(""); setTestError("");
    const provider = providerOf(form.preset);
    const isSes = provider !== "smtp";
    const accountName = form.accountName.trim() ||
      `${form.fromName.trim() || form.fromEmail.trim()} — ` +
      PURPOSE_CARDS.find(p => p.id === form.primary)!.label;
    const connectionName = form.connectionName.trim() ||
      `${presetOf(form.preset).label} — ${form.fromEmail.trim()}`;
    try {
      setSaving(createdRef.current.connectionId
        ? "Updating the email account…" : "Connecting the email account…");
      const connectionPayload: Record<string, unknown> = {
        name: connectionName, provider,
        // Concrete host/ports even when unused: the API applies model
        // defaults only at insert, so explicit nulls would break create.
        host: provider === "ses_api"
          ? `email.${form.region.trim()}.amazonaws.com` : form.host.trim(),
        port: provider === "ses_api" ? 443 : form.port,
        username: provider === "ses_api" ? null
          : (form.username.trim() || form.fromEmail.trim()),
        use_tls: provider === "ses_api" ? false : form.useTls,
        use_ssl: provider === "ses_api" ? false : form.useSsl,
        region: isSes ? form.region.trim() : null,
        configuration_set: isSes ? (form.configSet.trim() || null) : null,
        is_active: true,
        imap_host: form.imapOn ? form.imapHost.trim() : null,
        imap_port: form.imapPort,
        imap_username: form.imapOn
          ? (form.imapUsername.trim() || form.username.trim() ||
             form.fromEmail.trim()) : null,
        imap_use_ssl: form.imapOn ? form.imapSsl : false,
        imap_folder: form.imapFolder.trim() || "INBOX",
      };
      // Write-only secrets: blank keeps the stored value.
      if (provider !== "ses_api" && form.password)
        connectionPayload.password = form.password;
      if (provider === "ses_api" && form.accessKey.trim())
        connectionPayload.access_key_id = form.accessKey.trim();
      if (provider === "ses_api" && form.secretKey)
        connectionPayload.secret_access_key = form.secretKey;
      if (form.imapOn) {
        const imapSecret = form.imapSamePassword
          ? form.password : form.imapPassword;
        if (imapSecret) connectionPayload.imap_password = imapSecret;
      }
      const connection = createdRef.current.connectionId
        ? await api.patch<EmailConnection>(
            `/api/v1/email-connections/${createdRef.current.connectionId}`,
            connectionPayload)
        : await api.post<EmailConnection>("/api/v1/email-connections",
            connectionPayload);
      createdRef.current.connectionId = connection.id;
      if (form.password || form.accessKey.trim() || form.secretKey)
        secretSavedRef.current = true;

      setSaving("Saving who mail is sent from…");
      const identityPayload = {
        connection_id: connection.id, name: accountName,
        from_name: form.fromName.trim(),
        from_email: form.fromEmail.trim().toLowerCase(),
        reply_to: form.replyTo.trim()
          ? form.replyTo.trim().toLowerCase() : null,
        signature: form.signature || null,
        daily_limit: form.dailyLimit,
        warmup_enabled: form.warmup, warmup_start_cap: form.warmupStart,
        warmup_daily_increment: form.warmupInc,
        is_active: form.isActive, is_system: wantSystem(form),
      };
      const identity = createdRef.current.identityId
        ? await api.patch<EmailIdentity>(
            `/api/v1/email-connections/identities/${createdRef.current.identityId}`,
            identityPayload)
        : await api.post<EmailIdentity>(
            "/api/v1/email-connections/identities", identityPayload);
      createdRef.current.identityId = identity.id;

      setSaving("Saving who can use it…");
      await api.put<unknown>(
        `/api/v1/email-connections/identities/${identity.id}/assignments`,
        { assignments: buildRows(form, seed.extraRows, users) });

      setSavedIds({ connectionId: connection.id, identityId: identity.id });
      setDirty(false);
      refresh();
      setStep(4);
    } catch (e) {
      const partial = createdRef.current.identityId
        ? "The account itself was saved, but who can use it was not. " +
          "Fix the problem and press Save again — nothing will be duplicated."
        : createdRef.current.connectionId && !initial.connection
          ? "The connection was created, but setup did not finish. " +
            "Fix the problem and press Save again — the same connection " +
            "will be reused, not duplicated. You can also finish later " +
            "from “Needs finishing” in the list."
          : "Nothing was saved yet. Fix the problem and press Save again.";
      setSaveError(`${errText(e, "Save failed")} ${partial}`);
    } finally {
      setSaving("");
    }
  };

  const runTest = async (kind: "connection" | "send" | "dns") => {
    if (!savedIds) return;
    setTesting(kind); setTestError("");
    try {
      if (kind === "connection") {
        const r = await api.post<EmailActionResult>(
          `/api/v1/email-connections/${savedIds.connectionId}/test-connection`,
          { identity_id: savedIds.identityId });
        setTestResult(r.message || r.health_message ||
          "Connection works — the server accepted the login.");
        refresh();
      } else if (kind === "send") {
        if (!emailLooksValid(testTo))
          throw new Error("Enter a valid email address for the test mail.");
        const r = await api.post<EmailActionResult>(
          `/api/v1/email-connections/${savedIds.connectionId}/test-send`,
          { identity_id: savedIds.identityId, to_email: testTo.trim() });
        setTestResult(r.message ||
          `Test email sent to ${testTo.trim()} — check that inbox.`);
        refresh();
      } else {
        const r = await api.post<DnsCheckResult>(
          `/api/v1/email-connections/identities/${savedIds.identityId}/dns-check`,
          {});
        setDns(r);
      }
    } catch (e) {
      setTestError(errText(e, kind === "dns"
        ? "DNS check failed" : "Test failed — check the password and " +
          "provider settings, then try again."));
      refresh();
    } finally { setTesting(""); }
  };

  const close = () => {
    if (dirty && !savedIds &&
      !confirm("Close without saving this email account?")) return;
    if (dirty && savedIds &&
      !confirm("You have unsaved changes. Close anyway? The last saved " +
        "version stays active.")) return;
    onClose();
  };
  const next = () => {
    if (stepErrors(step).length) { setTouched(true); return; }
    setTouched(false); setStep(Math.min(step + 1, 4));
  };
  const summaryRoles = [
    wantSystem(form) && "system email (password recovery & invites)",
    wantCampaign(form) &&
      `campaign sender for ${form.campaignBusinessIds.map(businessName).join(", ")}`,
    wantInbox(form) &&
      `inbox for ${form.inboxUserIds.map(userName).join(", ")} (${businessName(form.inboxBusinessId)})`,
    wantTransactional(form) &&
      `one-to-one mail for ${form.transactionalBusinessIds.map(businessName).join(", ")}`,
  ].filter(Boolean) as string[];

  const secretField = (label: string, value: string,
    onChange: (v: string) => void, hint: string, placeholder = "") =>
    <Field label={label} hint={hint}>
      <div className="relative">
        <input className="input pr-11" type={showSecret ? "text" : "password"}
          value={value} autoComplete="new-password" placeholder={placeholder}
          onChange={e => onChange(e.target.value)} />
        <button type="button" aria-label={showSecret ? "Hide" : "Show"}
          className="absolute right-1.5 top-1/2 -translate-y-1/2 p-1.5 text-[#777] hover:text-[#2E2E2E]"
          onClick={() => setShowSecret(!showSecret)}>
          {showSecret ? <EyeOff size={17} /> : <Eye size={17} />}</button>
      </div>
    </Field>;
  const savedHint = (saved: boolean | undefined, what: string) => saved
    ? `${what} is saved securely — leave blank to keep it. It is never shown again.`
    : `${what} is stored encrypted and never shown again.`;

  return <Modal wide onClose={close}
    title={isEdit ? `Edit email account — ${initial.identity!.from_email}`
      : initial.connection
        ? `Finish setting up — ${initial.connection.name}`
        : "Add email account"}>
    <ol className="flex flex-wrap gap-1.5 mb-5" aria-label="Setup steps">
      {STEPS.map((label, i) =>
        <li key={label}>
          <button type="button" disabled={i > step && !savedIds}
            onClick={() => { setTouched(false); setStep(i); }}
            aria-current={i === step ? "step" : undefined}
            className={`px-3 py-1.5 rounded-full text-xs sm:text-sm font-semibold ${
              i === step ? "bg-[#2E2E2E] text-white"
              : i < step || savedIds
                ? "bg-[#E3FAF5] text-[#007A38]"
                : "bg-[#F0F2F1] text-[#777]"}`}>
            {i + 1}. {label}</button>
        </li>)}
    </ol>

    {initial.sharedCount !== undefined && initial.sharedCount > 1 &&
      step <= 2 &&
      <p className="text-sm bg-[#FEF3C7] text-[#92400E] rounded-xl px-4 py-3 mb-4 flex gap-2">
        <AlertTriangle size={17} className="shrink-0 mt-0.5" />
        This login is shared by {initial.sharedCount} email accounts —
        changing the provider or password here affects all of them.</p>}
    {seed.legacyInbox && step === 3 &&
      <p className="text-sm bg-[#FEF3C7] text-[#92400E] rounded-xl px-4 py-3 mb-4">
        This inbox used to be shared by the whole business. Saving now
        assigns it to the one person you pick below.</p>}

    {step === 0 && <div className="space-y-4">
      <p className="text-sm text-[#555]">
        What will this email account do? Pick the main job — you can add
        extra jobs below, and change this later.</p>
      <div className="grid sm:grid-cols-3 gap-3" role="radiogroup"
        aria-label="What is this email account for?">
        {PURPOSE_CARDS.map(card => {
          const Icon = card.icon;
          const active = form.primary === card.id;
          return <button key={card.id} type="button" role="radio"
            aria-checked={active} onClick={() => applyPrimary(card.id)}
            className={`text-left rounded-2xl border p-4 ${
              active ? "border-[#00B14F] bg-[#E3FAF5]"
                : "border-[#E5E7EB] hover:bg-[#F7FAF8]"}`}>
            <Icon size={20} className="text-[#007A38]" />
            <span className="block font-semibold text-sm mt-2">{card.label}</span>
            <span className="block text-sm text-[#555] mt-1">{card.hint}</span>
            <span className="block text-xs text-[#777] mt-2">{card.example}</span>
          </button>;
        })}
      </div>
      {form.primary === "campaign" &&
        <Field label="For which business?"
          hint="You can add more businesses in “Who can use it?”.">
          <select className="input" value={form.campaignBusinessIds[0] ?? ""}
            onChange={e => patch({
              campaignBusinessIds: [e.target.value, ...form.campaignBusinessIds
                .filter(id => id !== e.target.value && id !==
                  form.campaignBusinessIds[0])].filter(Boolean) })}>
            {businesses.map(b =>
              <option key={b.id} value={b.id}>{b.name}</option>)}
          </select></Field>}
      {form.primary === "inbox" &&
        <Field label="For which business?">
          <select className="input" value={form.inboxBusinessId}
            onChange={e => patch({ inboxBusinessId: e.target.value,
              inboxUserIds: [] })}>
            <option value="">Select business…</option>
            {businesses.map(b =>
              <option key={b.id} value={b.id}>{b.name}</option>)}
          </select></Field>}
      <fieldset className="border border-[#E5E7EB] rounded-2xl p-4">
        <legend className="font-semibold text-sm px-1">
          Also use it for… (optional)</legend>
        <div className="space-y-2.5 text-sm mt-1">
          {form.primary !== "campaign" &&
            <label className="flex items-start gap-2">
              <input type="checkbox" className="mt-0.5"
                checked={form.alsoCampaign}
                onChange={e => patch({ alsoCampaign: e.target.checked })} />
              <span><strong>Campaigns</strong> — also send marketing /
                cold-email campaigns from this address.</span></label>}
          {form.primary !== "inbox" &&
            <label className="flex items-start gap-2">
              <input type="checkbox" className="mt-0.5"
                checked={form.alsoInbox}
                onChange={e => {
                  const next = { ...form, alsoInbox: e.target.checked };
                  if (e.target.checked &&
                    presetOf(form.preset).imapHost) next.imapOn = true;
                  setForm(next); setDirty(true);
                }} />
              <span><strong>Inbox</strong> — one or more people also
                receive and reply to mail here (shared omni mailbox).</span></label>}
          {form.primary !== "system" &&
            <label className="flex items-start gap-2">
              <input type="checkbox" className="mt-0.5"
                checked={form.alsoSystem}
                onChange={e => patch({ alsoSystem: e.target.checked })} />
              <span><strong>System email</strong> — also send password
                recovery and invites. Only one system account can exist;
                this replaces the current one.</span></label>}
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-0.5"
              checked={form.alsoTransactional}
              onChange={e => patch({ alsoTransactional: e.target.checked })} />
            <span><strong>One-to-one mail</strong> — automations and
              individual messages (not bulk campaigns).</span></label>
        </div>
        {wantSystem(form) && wantCampaign(form) &&
          <div className="text-sm bg-[#FEE2E2] text-[#B91C1C] rounded-xl px-4 py-3 mt-3">
            System email can never send campaigns, so one account cannot be
            both. Keep the system account separate (e.g. no-reply@…) and add
            a second account for campaigns (e.g. sales@khutbif-ai.hu).
            <div className="flex flex-wrap gap-2 mt-2">
              <button type="button" className="btn-ghost text-sm"
                onClick={() => patch({ alsoCampaign: false,
                  alsoSystem: form.primary === "campaign" ? false
                    : form.alsoSystem })}>
                {form.primary === "system"
                  ? "Remove campaigns from this account"
                  : "Don't make this the system account"}</button>
            </div>
          </div>}
      </fieldset>
    </div>}

    {step === 1 && <div className="space-y-4">
      <p className="text-sm text-[#555]">
        Where does this mailbox live? Server settings are filled in for you.</p>
      <div className="grid sm:grid-cols-2 gap-3" role="radiogroup"
        aria-label="Email provider">
        {PRESETS.map(p => {
          const active = form.preset === p.id;
          return <button key={p.id} type="button" role="radio"
            aria-checked={active} onClick={() => applyPreset(p.id)}
            className={`text-left rounded-2xl border p-4 ${
              active ? "border-[#00B14F] bg-[#E3FAF5]"
                : "border-[#E5E7EB] hover:bg-[#F7FAF8]"}`}>
            {p.id.startsWith("ses")
              ? <Cloud size={20} className="text-[#007A38]" />
              : p.id === "custom"
                ? <Server size={20} className="text-[#007A38]" />
                : <Mail size={20} className="text-[#007A38]" />}
            <span className="block font-semibold text-sm mt-2">{p.label}</span>
            <span className="block text-sm text-[#555] mt-0.5">{p.hint}</span>
          </button>;
        })}
      </div>

      {form.preset === "google" &&
        <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">
          Google does not accept your normal password here. Turn on
          2-Step Verification, then create an <strong>app password</strong> for
          “Mail” in your Google Account and use that in the next step.</p>}
      {form.preset === "microsoft" &&
        <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">
          Use the mailbox password, or an app password if your Microsoft 365
          admin requires one. If login fails, your admin may need to enable
          “Authenticated SMTP” for this mailbox.</p>}
      {(form.preset === "ses_smtp" || form.preset === "ses_api") && <>
        <Field label="Amazon SES region"
          hint="The region where you verified your domain in SES.">
          <select className="input" value={form.region}
            onChange={e => patch({ region: e.target.value,
              host: form.preset === "ses_smtp"
                ? sesSmtpHost(e.target.value) : form.host })}>
            {SES_REGIONS.map(r =>
              <option key={r.code} value={r.code}>
                {r.label} ({r.code})</option>)}
            {!SES_REGIONS.some(r => r.code === form.region) &&
              <option value={form.region}>{form.region}</option>}
          </select></Field>
        <div className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3 space-y-1.5">
          <p><strong>SES SMTP credentials</strong> are a special username +
            password created inside Amazon SES (SMTP settings) — use them
            with “Amazon SES (SMTP)”.</p>
          <p><strong>AWS access keys</strong> are IAM keys for the AWS API —
            use them only with “Amazon SES (API keys)”. They are not
            interchangeable.</p>
          <p>Before real campaigns: verify your domain in SES (DKIM) and
            move out of the <strong>SES sandbox</strong>, otherwise SES only
            delivers to verified addresses.</p>
        </div>
      </>}
      {wantInbox(form) && form.preset.startsWith("ses") &&
        <p className="text-sm bg-[#FEF3C7] text-[#92400E] rounded-xl px-4 py-3 flex gap-2">
          <AlertTriangle size={17} className="shrink-0 mt-0.5" />
          Amazon SES only sends mail — it cannot receive replies into the CRM
          inbox. For a personal inbox, use Google, Microsoft 365 or a custom
          server. You can continue, but replies will not sync here.</p>}
      {form.preset === "custom" &&
        <div className="grid sm:grid-cols-[1fr_130px] gap-3">
          <Field label="Outgoing server (SMTP)"
            hint="From your provider, e.g. smtp.yourhost.com">
            <input className="input" value={form.host}
              onChange={e => patch({ host: e.target.value })}
              placeholder="smtp.example.com" /></Field>
          <Field label="Port">
            <input className="input" type="number" min={1} max={65535}
              value={form.port}
              onChange={e => patch({ port: parseInt(e.target.value) || 587 })} />
          </Field>
        </div>}

      <div className="border border-[#E5E7EB] rounded-2xl">
        <button type="button" aria-expanded={showAdvanced}
          className="w-full text-left px-4 py-3 font-semibold text-sm flex justify-between"
          onClick={() => setShowAdvanced(!showAdvanced)}>
          Advanced server settings
          <span className="text-[#777]">{showAdvanced ? "Hide" : "Show"}</span>
        </button>
        {showAdvanced && <div className="px-4 pb-4 space-y-3">
          {form.preset !== "ses_api" &&
            <div className="grid sm:grid-cols-[1fr_130px] gap-3">
              <Field label="Outgoing server (SMTP host)"
                hint={form.preset === "ses_smtp"
                  ? `Auto-filled for ${sesRegionLabel(form.region)}.` : undefined}>
                <input className="input" value={form.host}
                  onChange={e => patch({ host: e.target.value })} /></Field>
              <Field label="Port">
                <input className="input" type="number" min={1} max={65535}
                  value={form.port}
                  onChange={e => patch({
                    port: parseInt(e.target.value) || 587 })} /></Field>
            </div>}
          {form.preset !== "ses_api" &&
            <div className="flex flex-wrap gap-5 text-sm">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={form.useTls}
                  onChange={e => patch({ useTls: e.target.checked })} />
                STARTTLS (usually on, port 587)</label>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={form.useSsl}
                  onChange={e => patch({ useSsl: e.target.checked })} />
                SSL/TLS (usually port 465)</label>
            </div>}
          {(form.preset === "ses_smtp" || form.preset === "ses_api") &&
            <Field label="SES configuration set (optional)"
              hint="Only if you created one in SES for bounce/complaint events.">
              <input className="input" value={form.configSet}
                onChange={e => patch({ configSet: e.target.value })}
                placeholder="crm-events" /></Field>}
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-0.5" checked={form.imapOn}
              onChange={e => patch({ imapOn: e.target.checked })} />
            <span><strong>Receive mail into the CRM inbox (IMAP)</strong>
              <span className="block text-[#555]">
                Needed for a personal inbox so replies sync in.</span></span>
          </label>
          {form.imapOn && <div className="grid sm:grid-cols-[1fr_130px] gap-3">
            <Field label="Incoming server (IMAP host)">
              <input className="input" value={form.imapHost}
                onChange={e => patch({ imapHost: e.target.value })}
                placeholder="imap.example.com" /></Field>
            <Field label="IMAP port">
              <input className="input" type="number" min={1} max={65535}
                value={form.imapPort}
                onChange={e => patch({
                  imapPort: parseInt(e.target.value) || 993 })} /></Field>
            <Field label="Folder to sync">
              <input className="input" value={form.imapFolder}
                onChange={e => patch({ imapFolder: e.target.value })} /></Field>
            <label className="flex items-end gap-2 text-sm pb-2.5">
              <input type="checkbox" checked={form.imapSsl}
                onChange={e => patch({ imapSsl: e.target.checked })} />
              IMAP SSL (usually on, port 993)</label>
          </div>}
        </div>}
      </div>
    </div>}

    {step === 2 && <div className="space-y-4">
      <p className="text-sm text-[#555]">
        Who mail appears to come from, and the login for{" "}
        {presetOf(form.preset).label}. Passwords are write-only: they are
        stored encrypted and never shown again.</p>
      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Sender name"
          hint="What recipients see, e.g. “Khutbif AI” or your name.">
          <input className="input" value={form.fromName}
            onChange={e => patch({ fromName: e.target.value })}
            placeholder={form.primary === "campaign"
              ? "Khutbif AI" : "Your name"} /></Field>
        <Field label="Sender email *"
          error={touched && !emailLooksValid(form.fromEmail)
            ? "Enter a valid email address." : undefined}>
          <input className="input" type="email" value={form.fromEmail}
            autoComplete="email"
            onChange={e => patch({ fromEmail: e.target.value })}
            placeholder={form.primary === "campaign"
              ? "sales@khutbif-ai.hu" : "you@example.com"} /></Field>
        <Field label="Reply-to (optional)"
          hint="Where replies go, if different from the sender.">
          <input className="input" type="email" value={form.replyTo}
            onChange={e => patch({ replyTo: e.target.value })}
            placeholder="Same as sender" /></Field>
      </div>
      {form.preset === "ses_api" ? <div className="grid sm:grid-cols-2 gap-3">
        {secretField("AWS access key ID *", form.accessKey,
          v => patch({ accessKey: v }),
          savedHint(initial.connection?.has_access_key, "The access key"),
          initial.connection?.has_access_key ? "•••••••• (saved)" : "AKIA…")}
        {secretField("AWS secret access key *", form.secretKey,
          v => patch({ secretKey: v }),
          savedHint(initial.connection?.has_secret_key, "The secret key"),
          initial.connection?.has_secret_key ? "•••••••• (saved)" : "")}
        <p className="sm:col-span-2 text-xs text-[#777]">
          Use an IAM user limited to SES sending in{" "}
          {sesRegionLabel(form.region)}. The sender domain must be verified
          in SES.</p>
      </div> : <div className="grid sm:grid-cols-2 gap-3">
        <Field label={form.preset === "ses_smtp"
            ? "SES SMTP username *" : "Login username"}
          hint={form.preset === "ses_smtp"
            ? "From SES → SMTP settings. Not your AWS access key."
            : "Leave blank to use the sender email."}>
          <input className="input" value={form.username} autoComplete="off"
            onChange={e => patch({ username: e.target.value })}
            placeholder={form.fromEmail || "you@example.com"} /></Field>
        {secretField(form.preset === "google" ? "Google app password *"
            : form.preset === "ses_smtp" ? "SES SMTP password *"
            : "Email password *",
          form.password, v => patch({ password: v }),
          savedHint(initial.connection?.has_password, "The password"),
          initial.connection?.has_password ? "•••••••• (saved)" : "")}
      </div>}
      {form.imapOn && <div className="border border-[#E5E7EB] rounded-2xl p-4 space-y-3">
        <p className="font-semibold text-sm">Receiving mail (inbox sync)</p>
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5"
            checked={form.imapSamePassword}
            onChange={e => patch({ imapSamePassword: e.target.checked })} />
          <span>Same login and password as sending
            <span className="block text-[#555]">True for Google and
              Microsoft 365 mailboxes.</span></span>
        </label>
        {!form.imapSamePassword &&
          <div className="grid sm:grid-cols-2 gap-3">
            <Field label="Receiving username">
              <input className="input" value={form.imapUsername}
                autoComplete="off"
                onChange={e => patch({ imapUsername: e.target.value })}
                placeholder={form.fromEmail || "you@example.com"} /></Field>
            {secretField("Receiving password *", form.imapPassword,
              v => patch({ imapPassword: v }),
              savedHint(initial.connection?.has_imap_password,
                "The receiving password"),
              initial.connection?.has_imap_password ? "•••••••• (saved)" : "")}
          </div>}
      </div>}
      <details className="border border-[#E5E7EB] rounded-2xl px-4 py-3">
        <summary className="font-semibold text-sm cursor-pointer">
          Advanced account settings</summary>
        <div className="space-y-3 mt-3">
          <div className="grid sm:grid-cols-2 gap-3">
            <Field label="Account label (internal)"
              hint="Only shown in this CRM.">
              <input className="input" value={form.accountName}
                onChange={e => patch({ accountName: e.target.value })}
                placeholder="Auto from sender + purpose" /></Field>
            <Field label="Connection label (internal)">
              <input className="input" value={form.connectionName}
                onChange={e => patch({ connectionName: e.target.value })}
                placeholder="Auto from provider + sender" /></Field>
            <Field label="Daily sending limit"
              hint="Safety cap for campaigns from this account.">
              <input className="input" type="number" min={0}
                value={form.dailyLimit}
                onChange={e => patch({
                  dailyLimit: parseInt(e.target.value) || 0 })} /></Field>
          </div>
          <Field label="Signature (optional)">
            <textarea className="input !h-20 py-2" value={form.signature}
              onChange={e => patch({ signature: e.target.value })}
              placeholder={"Best regards,\nYour team"} /></Field>
          <div className="flex flex-wrap gap-5 text-sm">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={form.warmup}
                onChange={e => patch({ warmup: e.target.checked })} />
              Warm up gradually (new sending domain)</label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={form.isActive}
                onChange={e => patch({ isActive: e.target.checked })} />
              Account active</label>
          </div>
          {form.warmup && <div className="grid sm:grid-cols-2 gap-3">
            <Field label="Start at (emails/day)">
              <input className="input" type="number" min={0}
                value={form.warmupStart}
                onChange={e => patch({
                  warmupStart: parseInt(e.target.value) || 0 })} /></Field>
            <Field label="Increase by (emails/day)">
              <input className="input" type="number" min={0}
                value={form.warmupInc}
                onChange={e => patch({
                  warmupInc: parseInt(e.target.value) || 0 })} /></Field>
          </div>}
        </div>
      </details>
    </div>}

    {step === 3 && <div className="space-y-4">
      <p className="text-sm text-[#555]">
        Only people you allow here can use this account. Everyone else never
        sees it — and nobody ever sees the password.</p>
      {wantSystem(form) &&
        <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">
          <strong>System email</strong> needs no people: the CRM itself sends
          password recovery and invites from {form.fromEmail || "this address"}.
          It replaces any previous system account and can never send campaigns.</p>}
      {wantCampaign(form) && <fieldset
        className="border border-[#E5E7EB] rounded-2xl p-4 space-y-3">
        <legend className="font-semibold text-sm px-1">Campaigns</legend>
        <div>
          <p className="text-sm font-semibold text-[#555] mb-1.5">
            Which businesses can send campaigns from this account?</p>
          <div className="flex flex-wrap gap-2">
            {businesses.map(b => {
              const on = form.campaignBusinessIds.includes(b.id);
              return <button key={b.id} type="button" aria-pressed={on}
                onClick={() => patch({ campaignBusinessIds: on
                  ? form.campaignBusinessIds.filter(id => id !== b.id)
                  : [...form.campaignBusinessIds, b.id] })}
                className={`px-3.5 py-2 rounded-full text-sm font-semibold border ${
                  on ? "bg-[#00B14F] text-white border-[#00B14F]"
                    : "bg-white border-[#E5E7EB]"}`}>{b.name}</button>;
            })}
          </div>
        </div>
        <div className="space-y-2 text-sm">
          <p className="font-semibold text-[#555]">Who may send campaigns?</p>
          <label className="flex items-start gap-2">
            <input type="radio" name="campaign-mode" className="mt-0.5"
              checked={form.campaignMode === "all"}
              onChange={() => patch({ campaignMode: "all" })} />
            <span><strong>Everyone eligible</strong> in those businesses
              (anyone allowed to send email there).</span></label>
          <label className="flex items-start gap-2">
            <input type="radio" name="campaign-mode" className="mt-0.5"
              checked={form.campaignMode === "selected"}
              onChange={() => patch({ campaignMode: "selected" })} />
            <span><strong>Only selected people</strong></span></label>
          {form.campaignMode === "selected" &&
            <div className="ml-6 space-y-1.5">
              {users.filter(u => u.memberships.some(m =>
                  form.campaignBusinessIds.includes(m.business_id)))
                .map(u => <label key={u.id}
                  className="flex items-center gap-2">
                  <input type="checkbox"
                    checked={form.campaignUserIds.includes(u.id)}
                    onChange={e => patch({ campaignUserIds: e.target.checked
                      ? [...form.campaignUserIds, u.id]
                      : form.campaignUserIds.filter(id => id !== u.id) })} />
                  <span>{u.name} <span className="text-[#777]">({u.email})</span></span>
                </label>)}
              {users.filter(u => u.memberships.some(m =>
                  form.campaignBusinessIds.includes(m.business_id)))
                .length === 0 &&
                <p className="text-[#777]">No team members in the selected
                  businesses yet.</p>}
            </div>}
        </div>
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5"
            checked={form.defaultCampaign}
            onChange={e => patch({ defaultCampaign: e.target.checked })} />
          <span>Make this the <strong>default campaign sender</strong> for
            the selected businesses (pre-selected in Email).</span></label>
      </fieldset>}
      {wantInbox(form) && <fieldset
        className="border border-[#E5E7EB] rounded-2xl p-4 space-y-3">
        <legend className="font-semibold text-sm px-1">Inbox (shared omni mailbox)</legend>
        <div className="grid sm:grid-cols-2 gap-3">
          <Field label="Business">
            <select className="input" value={form.inboxBusinessId}
              onChange={e => patch({ inboxBusinessId: e.target.value,
                inboxUserIds: [] })}>
              <option value="">Select business…</option>
              {businesses.map(b =>
                <option key={b.id} value={b.id}>{b.name}</option>)}
            </select></Field>
          <Field label="Who can use this mailbox?"
            hint="Tick several people for a shared mailbox — everyone sees the same threads, with assignee + per-person read state. One person can have many mailboxes (info@ + sales@).">
            <div className="space-y-1.5 max-h-44 overflow-y-auto">
              {membersOf(form.inboxBusinessId).map(u =>
                <label key={u.id} className="flex items-center gap-2 text-sm cursor-pointer">
                  <input type="checkbox" className="accent-[#00B14F]"
                    checked={form.inboxUserIds.includes(u.id)}
                    onChange={e => patch({ inboxUserIds: e.target.checked
                      ? [...form.inboxUserIds, u.id]
                      : form.inboxUserIds.filter(id => id !== u.id) })} />
                  {u.name} <span className="text-[#777]">({u.email})</span>
                </label>)}
              {membersOf(form.inboxBusinessId).length === 0 &&
                <p className="text-sm text-[#777]">No team members in this business yet.</p>}
            </div></Field>
        </div>
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5"
            checked={form.defaultInbox}
            onChange={e => patch({ defaultInbox: e.target.checked })} />
          <span>Make this their <strong>default inbox</strong> for that
            business.</span></label>
        {!form.imapOn &&
          <p className="text-sm bg-[#FEF3C7] text-[#92400E] rounded-xl px-4 py-3">
            Receiving is off, so replies will not sync into the CRM inbox.
            Turn it on in step 2 → Advanced server settings if this mailbox
            supports IMAP.</p>}
      </fieldset>}
      {wantTransactional(form) && <fieldset
        className="border border-[#E5E7EB] rounded-2xl p-4 space-y-3">
        <legend className="font-semibold text-sm px-1">One-to-one mail</legend>
        <div>
          <p className="text-sm font-semibold text-[#555] mb-1.5">
            Which businesses can use it for automations and individual mail?</p>
          <div className="flex flex-wrap gap-2">
            {businesses.map(b => {
              const on = form.transactionalBusinessIds.includes(b.id);
              return <button key={b.id} type="button" aria-pressed={on}
                onClick={() => patch({ transactionalBusinessIds: on
                  ? form.transactionalBusinessIds.filter(id => id !== b.id)
                  : [...form.transactionalBusinessIds, b.id] })}
                className={`px-3.5 py-2 rounded-full text-sm font-semibold border ${
                  on ? "bg-[#00B14F] text-white border-[#00B14F]"
                    : "bg-white border-[#E5E7EB]"}`}>{b.name}</button>;
            })}
          </div>
        </div>
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5"
            checked={form.defaultTransactional}
            onChange={e => patch({ defaultTransactional: e.target.checked })} />
          <span>Make this the <strong>default</strong> for one-to-one mail
            in those businesses.</span></label>
      </fieldset>}
      {seed.extraRows.length > 0 &&
        <label className="flex items-start gap-2 text-sm border border-[#E5E7EB] rounded-2xl p-4">
          <input type="checkbox" className="mt-0.5" checked={form.keepExtra}
            onChange={e => patch({ keepExtra: e.target.checked })} />
          <span><strong>Keep existing extra access</strong> that this simple
            view does not show:
            <span className="block text-[#555] mt-1">
              {seed.extraRows.map((r, idx) =>
                <span key={idx} className="block">
                  · {businessName(r.business_id)}
                  {r.user_id ? ` — ${userName(r.user_id)}` : " — everyone eligible"}
                  : {[r.can_campaign && "campaigns", r.can_inbox && "inbox",
                      r.can_transactional && "one-to-one"]
                    .filter(Boolean).join(", ")}
                </span>)}
            </span>
            Untick only if you want to remove that access.</span>
        </label>}
      {!wantCampaign(form) && !wantInbox(form) &&
        !wantTransactional(form) && !wantSystem(form) &&
        <p className="text-sm text-[#777]">Nothing selected yet — go back to
          step 1 and pick what this account is for.</p>}
    </div>}

    {step === 4 && <div className="space-y-4">
      {savedIds ? <>
        <div className="bg-[#E3FAF5] rounded-2xl px-4 py-3.5 flex gap-2.5">
          <CheckCircle2 size={20} className="text-[#007A38] shrink-0 mt-0.5" />
          <div className="text-sm">
            <p className="font-semibold">Saved — {form.fromEmail} is set up as:</p>
            <ul className="mt-1 space-y-0.5">
              {summaryRoles.map(role => <li key={role}>· {role}</li>)}
            </ul>
            <p className="text-[#555] mt-1.5">It is already active. Run the
              checks below, or just finish — you can test anytime from the list.</p>
          </div>
        </div>
        <div className="border border-[#E5E7EB] rounded-2xl p-4 space-y-3">
          <p className="font-semibold text-sm">1. Check the login works</p>
          <button type="button" className="btn-ghost text-sm"
            disabled={Boolean(testing)}
            onClick={() => runTest("connection")}>
            {testing === "connection" ? "Testing…" : "Test connection"}</button>
          <p className="font-semibold text-sm pt-1">2. Send yourself a test email</p>
          <div className="flex flex-wrap gap-2">
            <input className="input flex-1 min-w-[220px]" type="email"
              value={testTo} aria-label="Send test email to"
              onChange={e => setTestTo(e.target.value)}
              placeholder="you@example.com" />
            <button type="button" className="btn-ghost text-sm"
              disabled={Boolean(testing) || !emailLooksValid(testTo)}
              onClick={() => runTest("send")}>
              <Send size={14} className="inline mr-1" />
              {testing === "send" ? "Sending…" : "Send test email"}</button>
          </div>
          <p className="font-semibold text-sm pt-1">
            3. Check your domain can be trusted (SPF / DKIM / DMARC)</p>
          <button type="button" className="btn-ghost text-sm"
            disabled={Boolean(testing)} onClick={() => runTest("dns")}>
            <ShieldCheck size={14} className="inline mr-1" />
            {testing === "dns" ? "Checking…" : "Check domain records"}</button>
          {dns && <DnsPanel result={dns}
            spfSuggested={spfSuggestion({
              provider: providerOf(form.preset), host: form.host })}
            dkimHint={form.preset.startsWith("ses")
              ? "In Amazon SES, open your verified domain identity and copy " +
                "the DKIM CNAME records SES shows you into your DNS."
              : form.preset === "google"
                ? "In Google Admin → Apps → Gmail → Authenticate email, " +
                  "generate the DKIM record and add it to your DNS."
                : form.preset === "microsoft"
                  ? "In Microsoft 365 Defender → Email authentication → DKIM, " +
                    "copy the CNAME records into your DNS."
                  : undefined} />}
        </div>
        {testResult &&
          <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">{testResult}</p>}
        {testError &&
          <p className="text-sm bg-[#FEE2E2] text-[#B91C1C] rounded-xl px-4 py-3">
            {testError}</p>}
      </> : <div className="text-sm space-y-3">
        <p className="font-semibold">Review, then save</p>
        <ul className="space-y-1 text-[#555]">
          <li>· Sends as <strong className="text-[#2E2E2E]">
            {form.fromName ? `${form.fromName} <${form.fromEmail}>`
              : form.fromEmail || "—"}</strong> via {presetOf(form.preset).label}</li>
          {summaryRoles.map(role => <li key={role}>· {role}</li>)}
          {form.imapOn && <li>· Replies sync into the CRM inbox</li>}
        </ul>
        <p className="text-[#555]">Saving creates the account; then you can
          test the login, send a test email and check domain records here.</p>
      </div>}
    </div>}

    {currentErrors.length > 0 && step < 4 &&
      <div className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3 mt-4 space-y-1">
        {currentErrors.map(e => <p key={e}>{e}</p>)}</div>}
    {saveError &&
      <div className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-4 py-3 mt-4">
        {saveError}</div>}

    <div className="flex flex-wrap items-center gap-2 mt-6">
      <button type="button" className="btn-ghost text-sm" onClick={close}>
        {savedIds && !dirty ? "Close" : "Cancel"}</button>
      <span className="flex-1" />
      {step > 0 &&
        <button type="button" className="btn-ghost text-sm"
          disabled={Boolean(saving)}
          onClick={() => { setTouched(false); setStep(step - 1); }}>
          <ArrowLeft size={14} className="inline mr-1" />Back</button>}
      {step < 3 &&
        <button type="button" className="btn-primary text-sm" onClick={next}>
          Continue<ArrowRight size={14} className="inline ml-1" /></button>}
      {step === 3 &&
        <button type="button" className="btn-primary text-sm"
          disabled={Boolean(saving)} onClick={save}>
          {saving || (isEdit ? "Save changes" : "Save email account")}
        </button>}
      {step === 4 && !savedIds &&
        <button type="button" className="btn-primary text-sm"
          disabled={Boolean(saving)} onClick={save}>
          {saving || "Save email account"}</button>}
      {step === 4 && savedIds && dirty &&
        <button type="button" className="btn-primary text-sm"
          disabled={Boolean(saving)} onClick={save}>
          {saving || "Save changes"}</button>}
      {step === 4 && savedIds && !dirty &&
        <button type="button" className="btn-primary text-sm"
          onClick={() => onSaved(
            `${form.fromEmail} saved as ${summaryRoles.join("; ")}.`)}
        >Done</button>}
    </div>
    {step === 4 && savedIds && dirty &&
      <p className="text-xs text-[#777] mt-2 text-right">
        You changed something after saving — save again to apply it.</p>}
  </Modal>;
}
