import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

/* Email connections contract (Settings -> Email / SMTP).
   Secrets are write-only: the API only ever returns has_* booleans. */

export type EmailProvider = "smtp" | "ses_smtp" | "ses_api";
export type EmailPurpose = "campaign" | "inbox" | "transactional";

export type EmailConnection = {
  id: string; name: string; provider: EmailProvider;
  host: string | null; port: number | null; username: string | null;
  use_tls: boolean; use_ssl: boolean;
  region: string | null; configuration_set: string | null;
  has_password: boolean; has_access_key: boolean; has_secret_key: boolean;
  health_status: string | null; health_message: string | null;
  last_checked_at: string | null; is_active: boolean;
  imap_host: string | null; imap_port: number | null;
  imap_username: string | null; imap_use_ssl: boolean;
  imap_folder: string | null; has_imap_password: boolean;
};

export type EmailAssignment = {
  id: string; identity_id: string;
  business_id: string; business_name: string;
  user_id: string | null; user_name: string | null; user_email: string | null;
  can_campaign: boolean; can_inbox: boolean; can_transactional: boolean;
  is_default_campaign: boolean; is_default_inbox: boolean;
  is_default_transactional: boolean;
};

export type EmailIdentity = {
  id: string; connection_id: string; name: string;
  from_name: string | null; from_email: string; reply_to: string | null;
  signature: string | null; daily_limit: number;
  warmup_enabled: boolean; warmup_start_cap: number;
  warmup_daily_increment: number; is_active: boolean; is_system: boolean;
  health_status: string | null; assignments?: EmailAssignment[];
};

export type EmailDirectoryUser = {
  id: string; name: string; email: string;
  memberships: { business_id: string; role: string }[];
};

export type EmailConnectionsData = {
  connections: EmailConnection[]; identities: EmailIdentity[];
  assignments: EmailAssignment[];
  businesses: { id: string; name: string; slug?: string }[];
  users: EmailDirectoryUser[]; system_identity_id: string | null;
};

export type AvailableIdentity = {
  identity_id: string; sending_account_id: string | null;
  mailbox_id: string | null; name: string;
  from_name: string | null; from_email: string; reply_to: string | null;
  signature: string | null; business_id: string; purpose: EmailPurpose;
  is_default: boolean; health_status: string | null;
};

export type DnsCheckResult = {
  domain: string;
  spf: { status: string; records: string[] };
  dkim: { status: string; records: string[]; selector: string | null };
  dmarc: { status: string; records: string[] };
  checked_at: string; message: string | null;
};

export type EmailActionResult = {
  ok?: boolean; status?: string; message?: string;
  health_status?: string; health_message?: string;
};

export const availableIdentitiesKey = (businessId: string, purpose: EmailPurpose) =>
  ["email-identities-available", businessId, purpose] as const;

/** Identities the signed-in user may use for a purpose in one business. */
export function useAvailableIdentities(
  businessId: string | undefined, purpose: EmailPurpose, enabled = true) {
  return useQuery({
    queryKey: availableIdentitiesKey(businessId ?? "", purpose),
    queryFn: () => api.get<{ items: AvailableIdentity[] }>(
      `/api/v1/email-identities/available?business_id=${encodeURIComponent(businessId!)}` +
      `&purpose=${purpose}`),
    enabled: enabled && Boolean(businessId),
    retry: false,
  });
}

export function errorStatus(e: unknown): number | undefined {
  if (e instanceof Error && "status" in e) {
    const s = (e as Error & { status?: unknown }).status;
    return typeof s === "number" ? s : undefined;
  }
  return undefined;
}

export const errText = (e: unknown, fallback: string) =>
  e instanceof Error ? e.message : fallback;

/** Owner/Admin in any business may manage email connections. */
export const hasAdminRole = (memberships: { role: string }[] | undefined) =>
  Boolean(memberships?.some(m => m.role === "owner" || m.role === "admin"));
