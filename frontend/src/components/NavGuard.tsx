import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { Building2, Lock } from "lucide-react";
import { useAuth } from "../lib/auth";
import {
  businessesWhereVisible, currentMembership, navAccessForPath,
} from "../lib/navigation";

/* Direct-URL guard for nav routes that are hidden in the current
 * context/permission set. Switching context while on a hidden page is
 * handled in Shell (redirect to Dashboard + notice); landing here by
 * URL/bookmark gets a friendly explanation instead of a broken page.
 * UX only — the backend still enforces permissions on every request. */
export default function NavGuard({ children }: { children: ReactNode }) {
  const { me, businessId, setBusinessId } = useAuth();
  const { pathname } = useLocation();
  const memberships = me?.memberships ?? [];
  const access = navAccessForPath(pathname, businessId, memberships);
  if (!access || access.allowed) return <>{children}</>;

  const { item, reason } = access;
  const targets = businessesWhereVisible(item, memberships);
  const current = currentMembership(businessId, memberships);
  const message = reason === "context"
    ? item.context === "business"
      ? `${item.label} works per business, so it isn't part of the `
        + "All Businesses view. Select a business to open it."
      : `${item.label} spans every business, so it lives under `
        + "All Businesses. Switch context to open it."
    : reason === "unknown-business"
      ? "That business isn't in your workspace (or your access was "
        + "removed). Pick one of your businesses, or go to the dashboard."
      : `Your role${current ? ` (${current.role})` : ""} doesn't include `
        + `${item.label} access${current?.business_name
          ? ` in ${current.business_name}` : ""}. `
        + "Ask an owner or admin if you need it.";
  const Icon = reason === "permission" ? Lock : Building2;

  return <section className="card p-8 max-w-xl mx-auto text-center"
    aria-label={`${item.label} unavailable`}>
    <Icon className="mx-auto text-[#00B14F]" size={36} aria-hidden />
    <h1 className="text-xl font-semibold mt-3">{item.label}</h1>
    <p className="text-sm text-[#555] mt-2">{message}</p>
    <div className="mt-5 flex flex-wrap justify-center gap-2">
      {reason === "context" && item.context === "all" && (
        <button className="btn-primary"
          onClick={() => setBusinessId("all")}>
          Switch to All Businesses</button>)}
      {targets.map((m) => (
        <button key={m.business_id} className="btn-primary"
          onClick={() => setBusinessId(m.business_id)}>
          Open in {m.business_name ?? "business"}</button>))}
      <Link to="/" className="btn-ghost inline-block">Go to Dashboard</Link>
    </div>
  </section>;
}
