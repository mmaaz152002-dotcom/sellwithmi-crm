/* Email block-editor design document (version 1) — mirrors
   backend/app/email_design.py. Pure helpers only (node --test covered);
   compilation/checks happen server-side so preview == sent mail. */

export type BlockType = "heading" | "text" | "image" | "button" | "divider"
  | "spacer" | "social" | "product" | "html" | "footer";
export type BlockStyle = {
  background: string; border_color: string; border_width: number;
  radius: number; padding: number; align: "left" | "center" | "right";
  width: number;
};
export type Condition = { kind: "tag" | "lifecycle"; value: string; negate: boolean } | null;
export type EmailBlock = {
  id: string; type: BlockType; props: Record<string, unknown>;
  style: BlockStyle; condition: Condition; locked?: boolean;
};
export type EmailSection = {
  id: string; type: "section"; columns: number; cols: EmailBlock[][];
  style: BlockStyle; condition: Condition;
};
export type DesignItem = EmailSection | EmailBlock;
export type DesignSettings = {
  preheader: string; background: string; content_background: string;
  content_width: number; font_family: string; text_color: string;
  link_color: string;
};
export type EmailDesign = {
  version: 1; mode: "blocks" | "raw"; raw_html: string; lite: boolean;
  settings: DesignSettings; blocks: DesignItem[];
};

export const EMAIL_FONTS: Record<string, string> = {
  arial: "Arial, Helvetica, sans-serif",
  helvetica: "Helvetica, Arial, sans-serif",
  georgia: "Georgia, 'Times New Roman', serif",
  times: "'Times New Roman', Times, serif",
  verdana: "Verdana, Geneva, sans-serif",
  tahoma: "Tahoma, Geneva, sans-serif",
  trebuchet: "'Trebuchet MS', Helvetica, sans-serif",
  courier: "'Courier New', Courier, monospace",
};

export const LIFECYCLES = ["lead", "mql", "sql", "opportunity", "customer",
  "churned", "partner"];

let counter = 0;
export const newId = () =>
  `b${Date.now().toString(36)}${(counter++).toString(36)}${Math.random().toString(36).slice(2, 7)}`;

export const defaultStyle = (patch: Partial<BlockStyle> = {}): BlockStyle => ({
  background: "", border_color: "", border_width: 0, radius: 0,
  padding: 16, align: "left", width: 0, ...patch,
});

export const defaultSettings = (patch: Partial<DesignSettings> = {}): DesignSettings => ({
  preheader: "", background: "#F7F7F7", content_background: "#ffffff",
  content_width: 600, font_family: "arial", text_color: "#2E2E2E",
  link_color: "#007A38", ...patch,
});

export function makeBlock(type: BlockType, brand?: { button_background?: string;
  button_color?: string; button_radius?: number }): EmailBlock {
  const props: Record<BlockType, Record<string, unknown>> = {
    heading: { text: "Heading", level: 1, color: "", font_size: 0 },
    text: { html: "<p>Write something…</p>" },
    image: { src: "", alt: "", href: "", width: 0, media_id: "" },
    button: { label: "Learn more", href: "https://",
      background: brand?.button_background || "#007A38",
      color: brand?.button_color || "#ffffff",
      radius: brand?.button_radius ?? 8, font_size: 16 },
    divider: { color: "#E5E7EB", thickness: 1 },
    spacer: { height: 24 },
    social: { links: [{ network: "Website", url: "https://" },
      { network: "Instagram", url: "https://" }], color: "#2E2E2E" },
    product: { title: "", description: "", price: "", image_url: "",
      image_alt: "", button_label: "Get started", href: "https://", product_id: "" },
    html: { html: "<p>Custom HTML</p>" },
    footer: { text: "", address: "" },
  };
  return { id: newId(), type, props: props[type],
    style: defaultStyle(type === "footer" ? { align: "center", padding: 20 } : {}),
    condition: null, locked: type === "footer" };
}

export function makeSection(columns = 1): EmailSection {
  return { id: newId(), type: "section", columns,
    cols: Array.from({ length: columns }, () => [makeBlock("text")]),
    style: defaultStyle({ padding: 8 }), condition: null };
}

export function emptyDesign(lite = false): EmailDesign {
  const blocks: DesignItem[] = [makeSection(1)];
  if (!lite) blocks.push(makeBlock("footer"));
  return { version: 1, mode: "blocks", raw_html: "", lite,
    settings: defaultSettings(), blocks };
}

export function designFromHtml(html: string, lite = false): EmailDesign {
  const design = emptyDesign(lite);
  const block = makeBlock("html");
  block.props = { html: html || "" };
  block.style = defaultStyle({ padding: 0 });
  design.blocks = lite ? [block] : [block, makeBlock("footer")];
  return design;
}

export function parseDesign(raw: string | null | undefined,
  fallbackHtml = "", lite = false): EmailDesign {
  if (raw) {
    try {
      const parsed = JSON.parse(raw) as EmailDesign;
      if (parsed && Array.isArray(parsed.blocks)) {
        return { ...emptyDesign(lite), ...parsed,
          settings: defaultSettings(parsed.settings ?? {}),
          blocks: parsed.blocks };
      }
    } catch { /* fall through to HTML wrap */ }
  }
  return fallbackHtml ? designFromHtml(fallbackHtml, lite) : emptyDesign(lite);
}

export const cloneDesign = (d: EmailDesign): EmailDesign =>
  JSON.parse(JSON.stringify(d)) as EmailDesign;

/** Re-id a cloned item/block tree (duplicate + saved-block insert). */
export function reId<T extends DesignItem | EmailBlock>(item: T): T {
  const copy = JSON.parse(JSON.stringify(item)) as T;
  const walk = (node: DesignItem | EmailBlock) => {
    node.id = newId();
    if (node.type === "section") node.cols.flat().forEach(walk);
  };
  walk(copy);
  return copy;
}

export function moveItem<T>(list: T[], from: number, to: number): T[] {
  if (from === to || from < 0 || to < 0 || from >= list.length || to >= list.length)
    return list;
  const next = [...list];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

export function ensureFooter(design: EmailDesign): EmailDesign {
  if (design.lite) return design;
  const has = design.blocks.some(item => item.type === "footer"
    || (item.type === "section" && item.cols.flat().some(b => b.type === "footer")));
  return has ? design : { ...design, blocks: [...design.blocks, makeBlock("footer")] };
}

export function variableToken(name: string, fallback = ""): string {
  const clean = name.trim().replace(/[^a-zA-Z0-9_]/g, "");
  return fallback.trim() ? `{{${clean}|${fallback.trim()}}}` : `{{${clean}}}`;
}

export function buildUtmUrl(base: string, utm: { source?: string; medium?: string;
  campaign?: string; term?: string; content?: string }): string {
  const url = (base || "").trim();
  if (!/^https?:\/\//i.test(url)) return url;
  const params = new URLSearchParams();
  const hashIndex = url.indexOf("#");
  const hash = hashIndex >= 0 ? url.slice(hashIndex) : "";
  const withoutHash = hashIndex >= 0 ? url.slice(0, hashIndex) : url;
  const [path, existing] = withoutHash.split("?", 2);
  if (existing) for (const [k, v] of new URLSearchParams(existing)) params.set(k, v);
  for (const [key, value] of Object.entries(utm)) {
    if (value?.trim()) params.set(`utm_${key}`, value.trim());
  }
  const query = params.toString();
  return path + (query ? `?${query}` : "") + hash;
}

const SPAM_WORDS = ["free money", "act now", "limited time", "buy now",
  "click here", "guarantee", "no risk", "winner", "cash bonus", "100% free",
  "urgent", "!!!", "$$$"];

export function subjectWarnings(subject: string): string[] {
  const warnings: string[] = [];
  const s = (subject || "").trim();
  if (!s) warnings.push("Subject is empty");
  if (s.length > 60)
    warnings.push(`Subject is ${s.length} characters — over 60 may be cut off on mobile`);
  const letters = [...s].filter(c => /[a-z]/i.test(c));
  if (letters.length > 8
      && letters.filter(c => c === c.toUpperCase()).length / letters.length > 0.6)
    warnings.push("Subject is mostly ALL CAPS — spam filters dislike this");
  for (const word of SPAM_WORDS)
    if (s.toLowerCase().includes(word))
      warnings.push(`Subject contains spam-trigger phrase "${word}"`);
  if ((s.match(/!/g) || []).length > 1)
    warnings.push("Multiple exclamation marks in subject");
  return warnings;
}

/** Force the compiled dark-mode media query on for preview. */
export const darkPreviewHtml = (html: string) =>
  html.replace("@media (prefers-color-scheme:dark)", "@media all");
