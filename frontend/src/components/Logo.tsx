/* SellWithMI company mark, recreated as clean vector geometry from the
 * supplied logo (green "MI": two pillars + inverted triangle, white arch
 * caps, eyes + smile in the negative space). Company branding stays
 * primary; "CRM" is a small badge. Variants: dark (white+green, for the
 * charcoal sidebar), light (charcoal+green). Static copies for external
 * use live in public/logo-{dark,light,icon}.svg + favicon.svg. */

const GREEN = "#00B14F";

/** The "M" face mark alone, in a 100x72 box. `face` = eyes/smile/arch colour. */
function MarkShapes({ face }: { face: string }) {
  return <>
    {/* arch caps peeking above the pillars */}
    <path d="M0 30 A11 11 0 0 1 22 30 Z" fill={face} />
    <path d="M78 30 A11 11 0 0 1 100 30 Z" fill={face} />
    {/* pillars */}
    <rect x="0" y="28" width="22" height="44" fill={GREEN} />
    <rect x="78" y="28" width="22" height="44" fill={GREEN} />
    {/* inverted triangle */}
    <polygon points="6,2 94,2 50,52" fill={GREEN} />
    {/* face */}
    <circle cx="35" cy="58" r="4.6" fill={face} />
    <circle cx="65" cy="58" r="4.6" fill={face} />
    <path d="M39 64 Q50 73 61 64" fill="none" stroke={face}
      strokeWidth="3.6" strokeLinecap="round" />
  </>;
}

export function LogoIcon({ size = 40, variant = "dark", rounded = true,
    title = "SellWithMI CRM" }: {
  size?: number; variant?: "dark" | "light"; rounded?: boolean; title?: string;
}) {
  const dark = variant === "dark";
  return <svg width={size} height={size} viewBox="0 0 100 100" role="img"
      aria-label={title} className="shrink-0">
    <rect width="100" height="100" rx={rounded ? 22 : 0}
      fill={dark ? "#2E2E2E" : "#FFFFFF"} />
    <g transform="translate(14 24) scale(0.72)">
      <MarkShapes face={dark ? "#FFFFFF" : "#2E2E2E"} />
    </g>
  </svg>;
}

/** Inline lockup: icon + SellWithMI wordmark + CRM badge (sidebar, headers). */
export function LogoInline({ variant = "dark", iconSize = 44 }: {
  variant?: "dark" | "light"; iconSize?: number;
}) {
  const dark = variant === "dark";
  return <span className="inline-flex items-center gap-2.5 whitespace-nowrap" role="img"
      aria-label="SellWithMI CRM">
    <svg width={iconSize} height={iconSize * 0.72} viewBox="0 0 100 72"
        aria-hidden className="shrink-0">
      <MarkShapes face={dark ? "#FFFFFF" : "#2E2E2E"} />
    </svg>
    <span className={`text-[19px] font-extrabold tracking-tight leading-none ${
      dark ? "text-white" : "text-[#2E2E2E]"}`}>
      SellWith<span className="text-[#00B14F]">MI</span>
      <span className={`ml-2 align-middle rounded-full border px-1.5 py-0.5
        text-[10px] font-bold tracking-widest ${
        dark ? "border-white/30 text-[#A3A3A3]" : "border-[#C9C9C9] text-[#777]"}`}>
        CRM</span>
    </span>
  </span>;
}

/** Full stacked lockup echoing the original logo: Sell / With + MI shapes. */
export function LogoLockup({ variant = "light", width = 230 }: {
  variant?: "dark" | "light"; width?: number;
}) {
  const dark = variant === "dark";
  const ink = dark ? "#FFFFFF" : "#2E2E2E";
  return <svg width={width} viewBox="0 0 330 104" role="img"
      aria-label="SellWithMI CRM" className="max-w-full h-auto">
    <text x="0" y="42" fontFamily="Inter, system-ui, sans-serif"
      fontSize="46" fontWeight="800" letterSpacing="-1.5" fill={ink}>Sell</text>
    <text x="0" y="92" fontFamily="Inter, system-ui, sans-serif"
      fontSize="46" fontWeight="800" letterSpacing="-1.5" fill={ink}>With</text>
    <g transform="translate(128 16)">
      <MarkShapes face={ink} />
      <rect x="114" y="2" width="24" height="70" fill={GREEN} />
    </g>
    <g transform="translate(272 66)">
      <rect width="52" height="24" rx="12" fill="none"
        stroke={dark ? "rgba(255,255,255,.35)" : "#C9C9C9"} strokeWidth="1.5" />
      <text x="26" y="16.5" textAnchor="middle"
        fontFamily="Inter, system-ui, sans-serif" fontSize="12"
        fontWeight="700" letterSpacing="2.5"
        fill={dark ? "#A3A3A3" : "#777777"}>CRM</text>
    </g>
  </svg>;
}
