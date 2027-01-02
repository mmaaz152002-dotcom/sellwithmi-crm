/* Paced campaign estimate — mirrors backend app/campaign_service.py pace
   rules so the wizard estimate matches the server schedule:
   cap(day) = round(base * (1 + rampPercent/100)^day) + rampAmount*day,
   clamped to paceCap; weekdays-only skips Sat/Sun; the account cap is a
   second ceiling and the lower wins. Pure + node-tested. */

export type PacePlan = {
  sendMode: "immediate" | "scheduled" | "paced";
  perDay: number;
  startDate: string; // YYYY-MM-DD local, "" = today
  weekdaysOnly: boolean;
  rampAmount: number;
  rampPercent: number;
  paceCap: number | null;
  accountCap: number | null;
};

export type PaceEstimate = {
  total: number;
  sendingDays: number;
  finishDate: string | null; // YYYY-MM-DD local
  startDate: string | null;
  effectivePerDay: number | null;
  batches: { date: string; count: number; cap: number; effectiveCap: number }[];
};

export function capForDay(plan: PacePlan, dayIndex: number): number {
  const cap = Math.round(plan.perDay * Math.pow(1 + plan.rampPercent / 100, dayIndex))
    + plan.rampAmount * dayIndex;
  return Math.max(0, plan.paceCap ? Math.min(cap, plan.paceCap) : cap);
}

const iso = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** ISO instant -> <input type="datetime-local"> value in the viewer's local
 *  timezone. Slicing the UTC ISO string instead shifts the shown time by
 *  the UTC offset (and re-saving then moves the actual send time). */
export function isoToLocalInput(value?: string | null): string {
  if (!value) return "";
  // Naive ISO strings from older API responses are UTC, not local.
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(value.trim())
    ? value : `${value.trim()}Z`;
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    + `T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** datetime-local value (viewer-local) -> ISO instant, "" when unset/invalid. */
export function localInputToIso(value: string): string | null {
  if (!value) return null;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

export function estimatePace(total: number, plan: PacePlan, today = new Date()): PaceEstimate {
  if (plan.sendMode !== "paced" || total <= 0 || plan.perDay < 1) {
    return { total, sendingDays: total > 0 ? 1 : 0,
      finishDate: total > 0 ? iso(today) : null,
      startDate: total > 0 ? iso(today) : null,
      effectivePerDay: plan.accountCap, batches: [] };
  }
  const start = plan.startDate
    ? new Date(`${plan.startDate}T12:00:00`)
    : new Date(today.getFullYear(), today.getMonth(), today.getDate(), 12);
  const todayNoon = new Date(today.getFullYear(), today.getMonth(), today.getDate(), 12);
  let d = start < todayNoon ? new Date(todayNoon) : new Date(start);
  let dayIndex = 0;
  const probe = new Date(start);
  while (probe < d) {
    if (!plan.weekdaysOnly || (probe.getDay() >= 1 && probe.getDay() <= 5)) dayIndex++;
    probe.setDate(probe.getDate() + 1);
  }
  const batches: PaceEstimate["batches"] = [];
  let remaining = total;
  let guard = 0;
  while (remaining > 0 && guard++ < 3650) {
    const weekday = d.getDay() >= 1 && d.getDay() <= 5;
    if (plan.weekdaysOnly && !weekday) { d.setDate(d.getDate() + 1); continue; }
    const cap = capForDay(plan, dayIndex);
    const effective = plan.accountCap !== null
      ? Math.min(cap, Math.max(0, plan.accountCap)) : cap;
    if (effective <= 0) break;
    const take = Math.min(remaining, effective);
    batches.push({ date: iso(d), count: take, cap, effectiveCap: effective });
    remaining -= take;
    d.setDate(d.getDate() + 1);
    dayIndex++;
  }
  return {
    total,
    sendingDays: batches.length,
    startDate: batches[0]?.date ?? null,
    finishDate: batches[batches.length - 1]?.date ?? null,
    effectivePerDay: plan.accountCap !== null
      ? Math.min(plan.perDay, plan.accountCap) : plan.perDay,
    batches,
  };
}
