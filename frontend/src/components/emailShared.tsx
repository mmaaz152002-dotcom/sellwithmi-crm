import { useEffect, useState } from "react";
import { Check, Copy, X } from "lucide-react";
import type {
  DnsCheckResult, EmailConnection, EmailProvider,
} from "../lib/email";

/* Shared pieces for Settings -> Email (overview + add/edit wizard).
   Plain language first; technical terms only in Advanced/details. */

export const providerLabel = (p: EmailProvider, host?: string | null) => {
  if (p === "ses_smtp") return "Amazon SES";
  if (p === "ses_api") return "Amazon SES (API)";
  if (host === "smtp.gmail.com") return "Google Workspace / Gmail";
  if (host === "smtp.office365.com") return "Microsoft 365";
  return "Custom email server";
};

export const SES_REGIONS: { code: string; label: string }[] = [
  { code: "eu-central-1", label: "Europe (Frankfurt)" },
  { code: "eu-west-1", label: "Europe (Ireland)" },
  { code: "eu-west-2", label: "Europe (London)" },
  { code: "eu-west-3", label: "Europe (Paris)" },
  { code: "eu-north-1", label: "Europe (Stockholm)" },
  { code: "us-east-1", label: "US East (N. Virginia)" },
  { code: "us-east-2", label: "US East (Ohio)" },
  { code: "us-west-1", label: "US West (N. California)" },
  { code: "us-west-2", label: "US West (Oregon)" },
  { code: "ca-central-1", label: "Canada (Central)" },
  { code: "ap-south-1", label: "Asia Pacific (Mumbai)" },
  { code: "ap-southeast-1", label: "Asia Pacific (Singapore)" },
  { code: "ap-southeast-2", label: "Asia Pacific (Sydney)" },
  { code: "ap-northeast-1", label: "Asia Pacific (Tokyo)" },
  { code: "sa-east-1", label: "South America (São Paulo)" },
  { code: "af-south-1", label: "Africa (Cape Town)" },
  { code: "me-central-1", label: "Middle East (UAE)" },
];
export const sesRegionLabel = (code: string | null | undefined) => {
  if (!code) return "—";
  const found = SES_REGIONS.find(r => r.code === code);
  return found ? `${found.label} (${code})` : code;
};
export const sesSmtpHost = (region: string) =>
  `email-smtp.${region}.amazonaws.com`;

/** Suggested SPF record for well-known providers (never invent DKIM keys). */
export function spfSuggestion(c: Pick<EmailConnection, "provider" | "host">):
  string | null {
  if (c.provider !== "smtp") return "v=spf1 include:amazonses.com ~all";
  if (c.host === "smtp.gmail.com") return "v=spf1 include:_spf.google.com ~all";
  if (c.host === "smtp.office365.com")
    return "v=spf1 include:spf.protection.outlook.com -all";
  return null;
}

const healthBadge = (s: string | null | undefined) => {
  const v = (s ?? "").toLowerCase();
  if (["ok", "healthy", "active", "pass", "valid", "verified"].includes(v))
    return "bg-[#E3FAF5] text-[#007A38]";
  if (["error", "failed", "fail", "missing", "invalid", "unhealthy"]
    .includes(v)) return "bg-[#FEE2E2] text-[#B91C1C]";
  if (!v || ["unknown", "not_checked", "unchecked"].includes(v))
    return "bg-[#F0F0F0] text-[#555]";
  return "bg-[#FEF3C7] text-[#92400E]";
};
export const healthText = (s: string | null | undefined) => {
  const v = (s ?? "").toLowerCase();
  if (v === "ok") return "Working";
  if (v === "error") return "Problem";
  if (v === "disabled") return "Disabled";
  if (!v || v === "unknown") return "Not tested yet";
  return s!.replaceAll("_", " ");
};
export const Badge = ({ s, label }: { s: string; label?: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${healthBadge(s)}`}>
    {label ?? s.replaceAll("_", " ")}</span>;
export const Chip = ({ children, tone = "bg-[#F0F2F1] text-[#555]" }:
  { children: React.ReactNode; tone?: string }) =>
  <span className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold ${tone}`}>
    {children}</span>;

export const Field = ({ label, children, hint, error }:
  { label: string; children: React.ReactNode; hint?: string;
    error?: string }) =>
  <label className="block text-sm">
    <span className="font-semibold text-[#555]">{label}</span>
    <div className="mt-1">{children}</div>
    {error
      ? <span className="block text-xs text-[#B91C1C] mt-1">{error}</span>
      : hint && <span className="block text-xs text-[#777] mt-1">{hint}</span>}
  </label>;

export function Modal({ title, onClose, children, wide }:
  { title: string; onClose: () => void; children: React.ReactNode;
    wide?: boolean }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-3 sm:p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className={`bg-white rounded-[20px] w-full ${wide ? "max-w-3xl" : "max-w-xl"} max-h-[92dvh] overflow-y-auto p-4 sm:p-6`}>
      <div className="flex items-center justify-between gap-3 mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close"
          className="p-1.5 hover:bg-[#F0F2F1] rounded-full shrink-0">
          <X size={20} /></button>
      </div>{children}
    </div></div>;
}

export function CopyButton({ text, label = "Copy" }:
  { text: string; label?: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  return <button type="button" className="btn-ghost text-xs !px-2.5 !py-1 shrink-0"
    aria-label={`${label}: ${text}`}
    onClick={async () => {
      try {
        await navigator.clipboard.writeText(text);
        setState("copied");
      } catch { setState("failed"); }
      window.setTimeout(() => setState("idle"), 2500);
    }}>
    {state === "copied"
      ? <><Check size={12} className="inline mr-1" />Copied</>
      : state === "failed" ? "Select & copy manually"
      : <><Copy size={12} className="inline mr-1" />{label}</>}
  </button>;
}

const dnsPlain: Record<string, { title: string; what: string }> = {
  spf: { title: "SPF — who may send for your domain",
    what: "Tells receiving servers this provider is allowed to send your mail." },
  dkim: { title: "DKIM — signed mail",
    what: "Proves the mail really came from your domain and was not changed." },
  dmarc: { title: "DMARC — what to do with fake mail",
    what: "Tells receivers to quarantine or reject mail that fails the checks." },
};

/** DNS results with copyable found records + labelled suggestions. */
export function DnsPanel({ result, spfSuggested, dkimHint }:
  { result: DnsCheckResult; spfSuggested?: string | null;
    dkimHint?: string }) {
  const section = (key: "spf" | "dkim" | "dmarc", status: string,
    records: string[], extra?: string) => {
    const ok = status.toLowerCase() === "ok";
    const suggestion = key === "spf" && !ok ? spfSuggested
      : key === "dmarc" && status.toLowerCase() === "missing"
        ? "v=DMARC1; p=none" : null;
    return <div className="border border-[#E5E7EB] rounded-2xl p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-sm flex-1">{dnsPlain[key].title}
          {extra && <span className="font-normal text-[#777]"> · {extra}</span>}
        </span>
        <Badge s={status} label={ok ? "Looks good"
          : status.toLowerCase() === "missing" ? "Missing"
          : status.replaceAll("_", " ")} />
      </div>
      <p className="text-xs text-[#777] mt-1">{dnsPlain[key].what}</p>
      {records.length
        ? <ul className="mt-2 space-y-1.5">{records.map((rec, i) =>
            <li key={i} className="flex items-start gap-2">
              <code className="flex-1 text-xs font-mono break-all bg-[#F7F7F7] rounded-lg px-2.5 py-1.5">
                {rec}</code>
              <CopyButton text={rec} /></li>)}</ul>
        : <p className="text-sm text-[#777] mt-2">No record found for {result.domain}.</p>}
      {suggestion && <div className="mt-2.5">
        <p className="text-xs font-semibold text-[#555]">
          Suggested record to add at your domain host
          {key === "dmarc" ? " (starter: monitor first, tighten later)" : ""}:</p>
        <div className="flex items-start gap-2 mt-1">
          <code className="flex-1 text-xs font-mono break-all bg-[#E3FAF5] rounded-lg px-2.5 py-1.5">
            {key === "dmarc" ? `_dmarc.${result.domain}  TXT  ${suggestion}`
              : `${result.domain}  TXT  ${suggestion}`}</code>
          <CopyButton text={suggestion} label="Copy value" />
        </div>
        {key === "spf" && <p className="text-xs text-[#777] mt-1">
          If an SPF record already exists, merge the include into it —
          a domain must have only one SPF record.</p>}
      </div>}
      {key === "dkim" && !ok && <p className="text-xs text-[#777] mt-2">
        {dkimHint ?? "DKIM records are generated by your email provider — " +
          "copy them from the provider's domain setup page into your DNS."}</p>}
    </div>;
  };
  return <div className="space-y-3">
    <p className="text-sm text-[#555]">
      Domain <strong>{result.domain}</strong>
      {result.checked_at
        ? ` · checked ${new Date(result.checked_at).toLocaleString()}` : ""}
      {result.message ? ` · ${result.message}` : ""}</p>
    {section("spf", result.spf.status, result.spf.records)}
    {section("dkim", result.dkim.status, result.dkim.records,
      result.dkim.selector ? `selector ${result.dkim.selector}` : undefined)}
    {section("dmarc", result.dmarc.status, result.dmarc.records)}
    <p className="text-xs text-[#777]">
      All three should look good before sending campaigns from this domain.
      DNS changes can take a while to appear — re-run the check later.</p>
  </div>;
}

export const emailLooksValid = (v: string) =>
  /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v.trim());
