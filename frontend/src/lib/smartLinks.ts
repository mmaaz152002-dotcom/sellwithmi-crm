/* Smart Links pure helpers (no React): slug/placeholder rules mirror
 * backend/app/smart_link_service.py validate_slug + placeholder, and the
 * action catalog mirrors its ACTION_TYPES/_CONFIG_KEYS. The placeholder
 * form {{smart_link:<slug>}} is what the block editor stores as href:
 * the design compiler (_url) and canvas sanitizer allow {{...}} hrefs
 * but reject/strip the smartlink: scheme; send-time substitution turns
 * the placeholder into the per-contact signed URL. */

export type SmartLinkAction = {
  type: string;
  config: Record<string, unknown>;
};

export const SMART_LINK_ACTION_TYPES: { type: string; label: string }[] = [
  { type: "add_tag", label: "Add tag" },
  { type: "remove_tag", label: "Remove tag" },
  { type: "add_list", label: "Add to list" },
  { type: "remove_list", label: "Remove from list" },
  { type: "start_automation", label: "Start automation" },
  { type: "stop_automation", label: "Stop automation" },
  { type: "start_sequence", label: "Start sequence" },
  { type: "stop_sequence", label: "Stop sequence" },
  { type: "move_deal_stage", label: "Move deal to stage" },
  { type: "create_deal", label: "Create deal" },
  { type: "set_custom_field", label: "Set custom field" },
  { type: "set_lifecycle", label: "Set lifecycle stage" },
  { type: "notify_owner", label: "Notify owner" },
  { type: "create_task", label: "Create task" },
  { type: "webhook", label: "Send webhook" },
];

export const LIFECYCLE_STAGES = ["lead", "mql", "sql", "opportunity",
  "customer", "churned", "partner"] as const;

export function actionLabel(type: string): string {
  return SMART_LINK_ACTION_TYPES.find(a => a.type === type)?.label
    ?? type.replaceAll("_", " ");
}

/** Name -> slug: lowercase, accents stripped, non-alphanumerics become
 * single hyphens. Backend still validates (3-80 chars, reserved list). */
export function slugifySmartLink(name: string): string {
  return (name || "")
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 80)
    .replace(/-+$/g, "");
}

export function smartLinkPlaceholder(slug: string): string {
  return `{{smart_link:${slug}}}`;
}

const SLUG_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

export function validateSmartLinkForm(input: {
  name: string; slug: string; destinationUrl: string;
}): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!input.name.trim()) errors.name = "Name is required";
  const slug = input.slug.trim().toLowerCase();
  if (!(slug.length >= 3 && slug.length <= 80 && SLUG_RE.test(slug)))
    errors.slug = "Slug must be 3-80 chars: lowercase letters, numbers " +
      "and single hyphens (e.g. book-a-demo)";
  const url = input.destinationUrl.trim();
  let ok = false;
  try {
    const parsed = new URL(url);
    ok = (parsed.protocol === "http:" || parsed.protocol === "https:")
      && Boolean(parsed.hostname) && !parsed.username && !parsed.password;
  } catch { ok = false; }
  if (!ok)
    errors.destinationUrl =
      "Destination must be an http(s) URL without credentials";
  return errors;
}

/** Drop empty config values before sending; keep "***" webhook secret
 * (backend restores the stored secret) and false/0 values. */
export function cleanAction(action: SmartLinkAction): SmartLinkAction {
  const config: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(action.config || {})) {
    if (key === "has_secret") continue; // display-only, backend rejects it
    if (value === undefined || value === null || value === "") continue;
    config[key] = value;
  }
  return { type: action.type, config };
}
