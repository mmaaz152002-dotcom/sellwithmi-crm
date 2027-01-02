/* Pure validation helpers for Projects forms (node-tested in
 * scripts/projects.test.mjs). The backend re-validates everything;
 * these exist so bad input is caught with a field message instead of
 * a silent failure or a server 422 the user cannot map to a field. */

export type FieldErrors = Record<string, string>;

/** Parse an optional non-negative number field. Blank = 0. */
export function parseAmount(raw: string, label: string):
  { value: number; error?: string } {
  const text = raw.trim();
  if (!text) return { value: 0 };
  const value = Number(text.replace(",", "."));
  if (!Number.isFinite(value)) return { value: 0, error: `${label} must be a number` };
  if (value < 0) return { value: 0, error: `${label} must not be negative` };
  // Money columns are 32-bit minor units server-side; catch overflow here.
  if (value > 20_000_000) return { value: 0, error: `${label} is too large` };
  return { value };
}

export const toMinor = (amount: number) => Math.round(amount * 100);
export const hoursToMinutes = (hours: number) => Math.round(hours * 60);

export function dateOrderError(start: string, due: string): string | undefined {
  if (!start || !due) return undefined;
  const s = new Date(start).getTime();
  const d = new Date(due).getTime();
  if (Number.isNaN(s) || Number.isNaN(d)) return "Enter valid dates";
  return s > d ? "Start date must not be after the due date" : undefined;
}

export interface ProjectFormValues {
  name: string; start_at: string; due_at: string;
  budget_hours: string; budget_amount: string; hourly: string; cost: string;
}

export function validateProjectForm(f: ProjectFormValues): FieldErrors {
  const errors: FieldErrors = {};
  if (!f.name.trim()) errors.name = "Project name is required";
  if (f.name.trim().length > 240) errors.name = "Project name is too long";
  const order = dateOrderError(f.start_at, f.due_at);
  if (order) errors.due_at = order;
  for (const [key, label] of [
    ["budget_hours", "Budget hours"], ["budget_amount", "Budget amount"],
    ["hourly", "Hourly rate"], ["cost", "Cost rate"],
  ] as const) {
    const parsed = parseAmount(f[key], label);
    if (parsed.error) errors[key] = parsed.error;
  }
  return errors;
}

export interface TaskFormValues {
  title: string; due_at: string; estimate_minutes: string;
}

export function validateTaskForm(f: TaskFormValues): FieldErrors {
  const errors: FieldErrors = {};
  if (!f.title.trim()) errors.title = "Task title is required";
  if (f.title.trim().length > 300) errors.title = "Task title is too long";
  if (f.due_at && Number.isNaN(new Date(f.due_at).getTime()))
    errors.due_at = "Enter a valid due date";
  const estimate = f.estimate_minutes.trim();
  if (estimate) {
    const value = Number(estimate);
    if (!Number.isInteger(value) || value < 0 || value > 1_000_000)
      errors.estimate_minutes = "Estimate must be whole minutes, 0 or more";
  }
  return errors;
}

/** Manual time entry minutes: whole number, 1..100000 (server cap). */
export function validateManualMinutes(raw: string): string | undefined {
  const value = Number(raw);
  if (!raw.trim() || !Number.isInteger(value) || value < 1)
    return "Enter whole minutes (1 or more)";
  if (value > 100_000) return "That is more than 100,000 minutes";
  return undefined;
}

export const CURRENCIES = ["EUR", "HUF", "USD"] as const;
export const currencySymbol = (currency: string) =>
  currency === "HUF" ? "Ft" : currency === "USD" ? "$" : "€";
