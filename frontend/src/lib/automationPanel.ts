/* Node-config panel sizing for the automation builder (pure, node-tested).
 * Two remembered widths per user: a normal config width and a wide width
 * for email steps, whose block editor needs room for canvas + settings.
 * The panel is a right-hand drawer, so it may never cover the whole
 * canvas on desktop: max is the smaller of an absolute cap and a share
 * of the viewport. On phones the panel becomes a bottom sheet instead
 * (CSS), so these widths only apply from the `sm` breakpoint up. */

export const PANEL_MIN = 320;
export const PANEL_MAX = 1180;
export const PANEL_DEFAULT = 400;
/** Wide enough for the block editor canvas + 300px settings column. */
export const PANEL_EMAIL_DEFAULT = 860;

export type PanelWidths = { normal: number; email: number };

export const panelStorageKey = (userId?: string | null): string =>
  `crm-automation-panel:${userId || "anon"}`;

export function clampPanelWidth(width: number, viewportWidth: number): number {
  const viewportCap = viewportWidth > 0
    ? Math.max(PANEL_MIN, Math.floor(viewportWidth * 0.92))
    : PANEL_MAX;
  const cap = Math.min(PANEL_MAX, viewportCap);
  if (!Number.isFinite(width)) return PANEL_DEFAULT;
  return Math.round(Math.min(cap, Math.max(PANEL_MIN, width)));
}

export function defaultPanelWidth(email: boolean): number {
  return email ? PANEL_EMAIL_DEFAULT : PANEL_DEFAULT;
}

/** Parse the persisted JSON; anything malformed falls back to defaults. */
export function parsePanelWidths(raw: string | null | undefined): PanelWidths {
  const fallback = { normal: PANEL_DEFAULT, email: PANEL_EMAIL_DEFAULT };
  if (!raw) return fallback;
  try {
    const parsed = JSON.parse(raw) as Partial<PanelWidths>;
    return {
      normal: typeof parsed.normal === "number" && parsed.normal > 0
        ? clampPanelWidth(parsed.normal, 0) : fallback.normal,
      email: typeof parsed.email === "number" && parsed.email > 0
        ? clampPanelWidth(parsed.email, 0) : fallback.email,
    };
  } catch {
    return fallback;
  }
}

/** Width to render for the current selection. */
export function resolvePanelWidth(
  widths: PanelWidths, email: boolean, viewportWidth: number): number {
  return clampPanelWidth(email ? widths.email : widths.normal, viewportWidth);
}

/** Steps whose config embeds the email block editor (needs the wide panel).
 * send_email only embeds it when no shared template is chosen. */
export function isEmailEditorStep(
  type: string | undefined, config?: Record<string, unknown> | null): boolean {
  if (type === "send_custom_email") return true;
  if (type === "send_email") {
    return !(config?.template_id || config?.template_name);
  }
  return false;
}
