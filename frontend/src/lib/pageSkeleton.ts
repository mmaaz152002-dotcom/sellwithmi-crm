/* Pure route -> skeleton shape mapping (node-tested). */
export type PageSkeletonVariant =
  | "dashboard" | "table" | "board" | "cards" | "detail" | "settings" | "chat";

export function skeletonVariantForPath(pathname: string): PageSkeletonVariant {
  if (pathname === "/") return "dashboard";
  if (pathname === "/pipeline" || pathname === "/projects") return "board";
  if (pathname === "/chat") return "chat";
  if (pathname === "/settings") return "settings";
  if (/^\/(contacts|companies)\/[^/]+\/[^/]+/.test(pathname)) return "detail";
  if (pathname === "/automations" || pathname === "/calendar") return "cards";
  return "table";
}
