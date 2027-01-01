# CRM Color Theme (Sellwithmi scheme)

Base brand colors sampled from sellwithmi.hu: charcoal `#2E2E2E`, green `#00B14F`,
off-white `#F7F7F7`, pale mint `#E3FAF5`. Hover/active/subtle shades are derived
from those. Put these tokens in `FRONTEND.md` and implement them as CSS variables +
Tailwind theme colors. Never hard-code hex values in components; always use tokens.

| Token | Value |
|---|---|
| BRAND_PRIMARY | #00B14F |
| BRAND_PRIMARY_HOVER | #009544 |
| BRAND_PRIMARY_ACTIVE | #007A38 |
| BRAND_PRIMARY_SUBTLE | #E3FAF5 |
| BRAND_PRIMARY_FOREGROUND | #FFFFFF |
| BRAND_SECONDARY | #2E2E2E |
| BRAND_SECONDARY_HOVER | #1F1F1F |
| BRAND_SECONDARY_ACTIVE | #141414 |
| BRAND_SECONDARY_SUBTLE | #F0F0F0 |
| BRAND_SECONDARY_FOREGROUND | #FFFFFF |
| BACKGROUND | #F7F7F7 |
| SURFACE | #FFFFFF |
| SURFACE_MUTED | #F0F2F1 |
| SURFACE_HOVER | #F7FAF8 |
| SIDEBAR_BACKGROUND | #2E2E2E |
| SIDEBAR_FOREGROUND | #E8E8E8 |
| SIDEBAR_MUTED | #A3A3A3 |
| SIDEBAR_ACTIVE_BACKGROUND | #00B14F |
| SIDEBAR_ACTIVE_FOREGROUND | #FFFFFF |
| SIDEBAR_HOVER_BACKGROUND | #3D3D3D |
| TEXT_PRIMARY | #2E2E2E |
| TEXT_SECONDARY | #555555 |
| TEXT_MUTED | #777777 |
| TEXT_INVERSE | #FFFFFF |
| TEXT_LINK | #007A38 |
| BORDER | #E5E7E5 |
| BORDER_STRONG | #C9C9C9 |
| FOCUS_RING | #00B14F |
| SUCCESS | #00B14F |
| SUCCESS_SUBTLE | #E3FAF5 |
| WARNING | #D97706 |
| WARNING_SUBTLE | #FEF3C7 |
| DANGER | #DC2626 |
| DANGER_SUBTLE | #FEE2E2 |
| INFO | #2563EB |
| INFO_SUBTLE | #DBEAFE |
| CHART_1 | #00B14F |
| CHART_2 | #2E2E2E |
| CHART_3 | #7ED3B2 |
| CHART_4 | #F59E0B |
| CHART_5 | #8B5CF6 |
| CHART_6 | #3B82F6 |
| STAGE_NEW | #9CA3AF |
| STAGE_CONTACTED | #3B82F6 |
| STAGE_REPLIED | #06B6D4 |
| STAGE_INTERESTED | #F59E0B |
| STAGE_DEMO | #8B5CF6 |
| STAGE_TRIAL | #14B8A6 |
| STAGE_WON | #00B14F |
| STAGE_LOST | #DC2626 |

## CSS variables

```css
:root {
  --brand-primary: #00B14F;
  --brand-primary-hover: #009544;
  --brand-primary-active: #007A38;
  --brand-primary-subtle: #E3FAF5;
  --brand-primary-foreground: #FFFFFF;

  --brand-secondary: #2E2E2E;
  --brand-secondary-hover: #1F1F1F;
  --brand-secondary-active: #141414;
  --brand-secondary-subtle: #F0F0F0;
  --brand-secondary-foreground: #FFFFFF;

  --background: #F7F7F7;
  --surface: #FFFFFF;
  --surface-muted: #F0F2F1;
  --surface-hover: #F7FAF8;

  --sidebar-background: #2E2E2E;
  --sidebar-foreground: #E8E8E8;
  --sidebar-muted: #A3A3A3;
  --sidebar-active-background: #00B14F;
  --sidebar-active-foreground: #FFFFFF;
  --sidebar-hover-background: #3D3D3D;

  --text-primary: #2E2E2E;
  --text-secondary: #555555;
  --text-muted: #777777;
  --text-inverse: #FFFFFF;
  --text-link: #007A38;

  --border: #E5E7E5;
  --border-strong: #C9C9C9;
  --focus-ring: #00B14F;

  --success: #00B14F;
  --success-subtle: #E3FAF5;
  --warning: #D97706;
  --warning-subtle: #FEF3C7;
  --danger: #DC2626;
  --danger-subtle: #FEE2E2;
  --info: #2563EB;
  --info-subtle: #DBEAFE;

  --chart-1: #00B14F;
  --chart-2: #2E2E2E;
  --chart-3: #7ED3B2;
  --chart-4: #F59E0B;
  --chart-5: #8B5CF6;
  --chart-6: #3B82F6;

  --radius-card: 20px;
  --radius-control: 12px;
  --radius-pill: 999px;
}
```

## Usage rules

- Primary (green): main CTA buttons, active nav item, positive metrics, Won stage, links hover.
- Secondary (charcoal): sidebar, headings, secondary buttons, dark cards.
- Primary subtle (mint): selected rows/cards, AI panels, success badges, highlight sections.
- Text on BRAND_PRIMARY: white, bold, button-size text only. For small green text on
  white, use TEXT_LINK (#007A38) for contrast.
- Flat colors only, no gradients. Cards ~20px radius, buttons/tags pill-shaped.
