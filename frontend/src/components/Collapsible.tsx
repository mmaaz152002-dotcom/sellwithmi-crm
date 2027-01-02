/* Collapsible card/section with per-user remembered state
   (lib/uiPrefs). Use for long secondary sections: settings groups,
   dashboard insights, contact detail, inbox filters. */
import type { ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { useAuth } from "../lib/auth";
import { useUiPrefs } from "../lib/uiPrefs";

export function CollapsibleSection({ id, title, subtitle, defaultCollapsed,
  className = "card p-4", headerRight, children }: {
  id: string;
  title: ReactNode;
  subtitle?: ReactNode;
  defaultCollapsed?: boolean;
  className?: string;
  headerRight?: ReactNode;
  children: ReactNode;
}) {
  const { me } = useAuth();
  const { isCollapsed, toggleSection } = useUiPrefs(me?.user.id);
  const collapsed = isCollapsed(id, defaultCollapsed);
  return <section className={className} aria-label={typeof title === "string" ? title : id}>
    <div className="flex items-center gap-2">
      <button type="button" aria-expanded={!collapsed}
        aria-label={`${collapsed ? "Expand" : "Collapse"} ${typeof title === "string" ? title : id}`}
        className="flex items-center gap-1.5 flex-1 min-w-0 text-left rounded-lg py-0.5"
        onClick={() => toggleSection(id, defaultCollapsed)}>
        <ChevronDown size={16} aria-hidden
          className={`shrink-0 text-[#777] transition-transform ${collapsed ? "-rotate-90" : ""}`} />
        <span className="min-w-0">
          <span className="block font-semibold truncate">{title}</span>
          {subtitle && <span className="block text-xs text-[#777] truncate">{subtitle}</span>}
        </span>
      </button>
      {headerRight}
    </div>
    {!collapsed && <div className="mt-3">{children}</div>}
  </section>;
}
