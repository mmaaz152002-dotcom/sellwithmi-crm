/* Per-user UI preferences: density, sidebar collapse, section collapse.
   Persisted in localStorage keyed by user id so shared devices keep each
   person's layout. Default density is compact-ish (Geráld, 2027-01-02:
   "make things a bit smaller ... and a bit collapsible"). */
import { useCallback, useEffect, useState } from "react";

export type Density = "compact" | "comfortable";

export interface UiPrefs {
  density: Density;
  sidebarCollapsed: boolean;
  collapsed: Record<string, boolean>;
}

export const DEFAULT_PREFS: UiPrefs = {
  density: "compact",
  sidebarCollapsed: false,
  collapsed: {},
};

const keyFor = (userId?: string | null) => `crm-ui-prefs:${userId || "anon"}`;

export function loadPrefs(userId?: string | null): UiPrefs {
  try {
    const raw = localStorage.getItem(keyFor(userId));
    if (!raw) return { ...DEFAULT_PREFS };
    const parsed = JSON.parse(raw) as Partial<UiPrefs>;
    return {
      density: parsed.density === "comfortable" ? "comfortable" : "compact",
      sidebarCollapsed: Boolean(parsed.sidebarCollapsed),
      collapsed: parsed.collapsed && typeof parsed.collapsed === "object"
        ? parsed.collapsed : {},
    };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

export function savePrefs(userId: string | null | undefined, prefs: UiPrefs) {
  try {
    localStorage.setItem(keyFor(userId), JSON.stringify(prefs));
  } catch { /* private mode: prefs just don't persist */ }
  window.dispatchEvent(new CustomEvent("crm-ui-prefs", { detail: prefs }));
}

export function applyDensity(density: Density) {
  document.documentElement.dataset.density = density;
}

/** Shared prefs state: every consumer stays in sync via the window event. */
export function useUiPrefs(userId?: string | null) {
  const [prefs, setPrefs] = useState<UiPrefs>(() => loadPrefs(userId));
  useEffect(() => { setPrefs(loadPrefs(userId)); }, [userId]);
  useEffect(() => {
    const onChange = (e: Event) =>
      setPrefs((e as CustomEvent<UiPrefs>).detail);
    window.addEventListener("crm-ui-prefs", onChange);
    return () => window.removeEventListener("crm-ui-prefs", onChange);
  }, []);
  const update = useCallback((patch: Partial<UiPrefs>) => {
    setPrefs(prev => {
      const next = { ...prev, ...patch };
      savePrefs(userId, next);
      return next;
    });
  }, [userId]);
  const toggleSection = useCallback((id: string, defaultCollapsed = false) => {
    setPrefs(prev => {
      const current = prev.collapsed[id] ?? defaultCollapsed;
      const next = { ...prev,
        collapsed: { ...prev.collapsed, [id]: !current } };
      savePrefs(userId, next);
      return next;
    });
  }, [userId]);
  const isCollapsed = useCallback((id: string, defaultCollapsed = false) =>
    prefs.collapsed[id] ?? defaultCollapsed, [prefs]);
  return { prefs, update, toggleSection, isCollapsed };
}
