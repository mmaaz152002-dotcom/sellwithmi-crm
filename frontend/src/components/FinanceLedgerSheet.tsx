import { memo, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Lock, Plus, Save, Trash2, Undo2 } from "lucide-react";
import { api, type Membership } from "../lib/api";
import { signedMoney } from "../lib/money";
import type { FinanceCategory, LedgerItem } from "./FinanceLedger";

/* ------------------------------------------------------------------ */
/* Sheet mode: a true Excel-style grid for manual typing/editing.      */
/* No autosave: every change is local until Save posts ONE bulk batch  */
/* to POST /api/v1/finance/ledger/bulk. Automatic/sample rows are      */
/* greyed and locked except Category + Source/Account.                 */
/* ------------------------------------------------------------------ */

type FieldKey = "date" | "business" | "entry_type" | "category"
  | "description" | "counterparty" | "account" | "amount" | "currency"
  | "status" | "recurring_interval";
type Values = Record<FieldKey, string>;
type RowErrors = Partial<Record<FieldKey, string>>;
type Option = { value: string; label: string; hint?: string; create?: boolean };

const COLUMNS: { key: FieldKey; label: string; width: number;
  align?: "right"; dropdown?: boolean }[] = [
  { key: "date", label: "Date", width: 118 },
  { key: "business", label: "Business", width: 152, dropdown: true },
  { key: "entry_type", label: "Type", width: 104, dropdown: true },
  { key: "category", label: "Category", width: 176, dropdown: true },
  { key: "description", label: "Description", width: 228 },
  { key: "counterparty", label: "Counterparty / Vendor", width: 176, dropdown: true },
  { key: "account", label: "Source / Account", width: 156, dropdown: true },
  { key: "amount", label: "Amount", width: 144, align: "right" },
  { key: "currency", label: "Currency", width: 88, dropdown: true },
  { key: "status", label: "Status", width: 104, dropdown: true },
  { key: "recurring_interval", label: "Recurring", width: 112, dropdown: true },
];
const COL = Object.fromEntries(COLUMNS.map((c, i) => [c.key, i])) as
  Record<FieldKey, number>;
const CURRENCIES = ["HUF", "EUR", "USD"];
const BLANK_ROWS = 10;
const LOAD_LIMIT = 500;

type SheetRow = {
  clientId: string;
  isNew: boolean;
  touched: boolean;
  deleted: boolean;
  locked: boolean;
  origin: string;
  recordType: "payment" | "expense" | null;
  recordId: string | null;
  method: string | null;
  /** Category name the user explicitly approved via "Create category". */
  customCategory: string | null;
  values: Values;
  original: Values | null;
};

type LedgerResponse = {
  items: LedgerItem[]; total: number;
  filters?: { categories: string[]; accounts: string[]; currencies: string[] };
};
type BulkResult = {
  created?: { client_id: string; item: LedgerItem }[];
  updated?: { client_id: string; item: LedgerItem }[];
  deleted?: ({ client_id: string } | string)[];
  counts?: { created?: number; updated?: number; deleted?: number };
};

const norm = (s: string) => s.trim().toLowerCase();
const today = () => new Date().toISOString().slice(0, 10);
const cloneRows = (rows: SheetRow[]): SheetRow[] =>
  JSON.parse(JSON.stringify(rows)) as SheetRow[];

/* ---------------- amount parsing / formatting ---------------- */
/**
 * Parse a typed/pasted amount into absolute minor units + sign.
 * Accepts 97650 · 97 650 · 97,650 Ft · 97 650,50 · 1.234,56 EUR ·
 * -97 650 · (12 000) · €1,234.56. Returns null when unparseable.
 */
export function parseSheetAmount(
  text: string,
): { minor: number; negative: boolean } | null {
  let s = text.trim();
  if (!s) return null;
  let negative = false;
  if (/^\(.*\)$/.test(s)) { negative = true; s = s.slice(1, -1).trim(); }
  if (/^[-−–]/.test(s)) { negative = true; s = s.slice(1).trim(); }
  if (/[-−–]$/.test(s)) { negative = true; s = s.slice(0, -1).trim(); }
  if (/^\+/.test(s)) s = s.slice(1).trim();
  s = s.replace(/ft|huf|eur|usd|€|\$/gi, "")
    .replace(/[\s  ']/g, "");
  if (!/^\d[\d.,]*$/.test(s)) return null;

  let intPart = s;
  let fracPart = "";
  const hasComma = s.includes(",");
  const hasDot = s.includes(".");
  if (hasComma && hasDot) {
    const dec = s.lastIndexOf(",") > s.lastIndexOf(".") ? "," : ".";
    const thou = dec === "," ? "." : ",";
    const cleaned = s.split(thou).join("");
    const idx = cleaned.lastIndexOf(dec);
    intPart = cleaned.slice(0, idx);
    fracPart = cleaned.slice(idx + 1);
  } else if (hasComma) {
    if (/^\d{1,3}(,\d{3})+$/.test(s)) intPart = s.split(",").join("");
    else {
      const idx = s.lastIndexOf(",");
      intPart = s.slice(0, idx).split(",").join("");
      fracPart = s.slice(idx + 1);
    }
  } else if (hasDot) {
    if (/^\d{1,3}(\.\d{3})+$/.test(s)) intPart = s.split(".").join("");
    else {
      const idx = s.lastIndexOf(".");
      intPart = s.slice(0, idx).split(".").join("");
      fracPart = s.slice(idx + 1);
    }
  }
  if (!/^\d+$/.test(intPart) || (fracPart && !/^\d+$/.test(fracPart))) return null;
  let minor = Number(intPart) * 100
    + Number((fracPart + "00").slice(0, 2) || "0");
  if (fracPart.length > 2 && Number(fracPart[2]) >= 5) minor += 1;
  if (!Number.isSafeInteger(minor)) return null;
  return { minor, negative };
}

const formatAmount = (minorAbs: number, entryType: string, currency: string) =>
  signedMoney(entryType === "Expense" ? -minorAbs : minorAbs,
    CURRENCIES.includes(currency) ? currency : "HUF");

/** Plain editable number shown while the amount cell is focused. */
const plainAmount = (row: SheetRow): string => {
  const parsed = parseSheetAmount(row.values.amount);
  if (!parsed || parsed.minor === 0) return row.values.amount;
  const signed = (row.values.entry_type === "Expense" || parsed.negative)
    ? -parsed.minor : parsed.minor;
  return String(signed / 100);
};

/* ---------------- date parsing ---------------- */
/** Accept ISO, 2027.01.05, 05.01.2027, 05/01/2027, Excel serials. */
export function parseSheetDate(text: string): string | null {
  const s = text.trim().replace(/\.$/, "");
  if (!s) return null;
  let y = 0; let m = 0; let d = 0;
  let match = /^(\d{4})[-./](\d{1,2})[-./](\d{1,2})$/.exec(s);
  if (match) { y = +match[1]; m = +match[2]; d = +match[3]; }
  else {
    match = /^(\d{1,2})[-./](\d{1,2})[-./](\d{4})$/.exec(s);
    if (match) { d = +match[1]; m = +match[2]; y = +match[3]; }
    else if (/^\d{5}(\.\d+)?$/.test(s)) {
      const serial = Math.floor(Number(s));
      if (serial < 20000 || serial > 80000) return null;
      const dt = new Date(Date.UTC(1899, 11, 30) + serial * 86400000);
      return dt.toISOString().slice(0, 10);
    } else return null;
  }
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1
    || dt.getUTCDate() !== d) return null;
  return dt.toISOString().slice(0, 10);
}

/* ---------------- controlled value resolvers ---------------- */
const TYPE_OPTIONS: Option[] = [
  { value: "Income", label: "Income" }, { value: "Expense", label: "Expense" }];
const STATUS_OPTIONS: Option[] = [
  { value: "Paid", label: "Paid" }, { value: "Pending", label: "Pending" },
  { value: "Overdue", label: "Overdue" }];
const RECURRING_OPTIONS: Option[] = [
  { value: "One-time", label: "One-time" },
  { value: "Monthly", label: "Monthly" },
  { value: "Yearly", label: "Yearly" }];
const CURRENCY_OPTIONS: Option[] = CURRENCIES.map(c => ({
  value: c, label: c === "HUF" ? "HUF (Ft)" : c }));

function resolveFromOptions(text: string, options: Option[]): string | null {
  const t = norm(text);
  if (!t) return null;
  const exact = options.find(o => norm(o.value) === t || norm(o.label) === t);
  if (exact) return exact.value;
  const prefix = options.filter(o =>
    norm(o.value).startsWith(t) || norm(o.label).startsWith(t));
  return prefix.length === 1 ? prefix[0].value : null;
}
const resolveType = (text: string): string | null => {
  const t = norm(text);
  if (["+", "in", "bevétel", "bevetel"].includes(t)) return "Income";
  if (["-", "out", "kiadás", "kiadas"].includes(t)) return "Expense";
  return resolveFromOptions(text, TYPE_OPTIONS);
};
const resolveStatus = (text: string): string | null => {
  const t = norm(text);
  if (["fizetett", "complete", "completed", "done", "yes", "igen"].includes(t))
    return "Paid";
  if (["függő", "fuggo", "waiting", "unpaid", "no", "nem"].includes(t))
    return "Pending";
  if (["lejárt", "lejart", "late"].includes(t)) return "Overdue";
  return resolveFromOptions(text, STATUS_OPTIONS);
};
const resolveRecurring = (text: string): string | null => {
  const t = norm(text);
  if (["", "none", "once", "one time", "egyszeri", "-"].includes(t))
    return "One-time";
  if (["month", "havonta", "havi"].includes(t)) return "Monthly";
  if (["year", "annual", "annually", "évente", "evente", "éves"].includes(t))
    return "Yearly";
  return resolveFromOptions(text, RECURRING_OPTIONS);
};
const resolveCurrency = (text: string): string | null => {
  const t = norm(text);
  if (["ft", "forint", "huf"].includes(t)) return "HUF";
  if (["€", "eur", "euro"].includes(t)) return "EUR";
  if (["$", "usd", "dollar"].includes(t)) return "USD";
  return resolveFromOptions(text, CURRENCY_OPTIONS);
};
const recurringToApi = (v: string) =>
  v === "Monthly" ? "monthly" : v === "Yearly" ? "yearly" : "none";
const recurringFromApi = (v?: string | null) =>
  v === "monthly" ? "Monthly" : v === "yearly" ? "Yearly" : "One-time";
const statusFromApi = (v: string) =>
  v === "paid" || v === "succeeded" ? "Paid"
  : v === "pending" ? "Pending" : v === "overdue" ? "Overdue"
  : v === "refunded" ? "Refunded" : v === "failed" ? "Failed" : v;

/* ---------------- TSV paste parsing (Excel clipboard) ---------------- */
function parseTsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  const src = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (quoted) {
      if (ch === '"') {
        if (src[i + 1] === '"') { cell += '"'; i++; }
        else quoted = false;
      } else cell += ch;
    } else if (ch === '"' && cell === "") quoted = true;
    else if (ch === "\t") { row.push(cell); cell = ""; }
    else if (ch === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; }
    else cell += ch;
  }
  row.push(cell);
  rows.push(row);
  while (rows.length && rows[rows.length - 1].every(c => c === "")) rows.pop();
  return rows;
}

/* ---------------- row helpers ---------------- */
const isBlankCore = (row: SheetRow) =>
  !row.values.category.trim() && !row.values.description.trim()
  && !row.values.counterparty.trim() && !row.values.account.trim()
  && !row.values.amount.trim();
const isUntouchedBlank = (row: SheetRow) =>
  row.isNew && !row.touched && isBlankCore(row);
const valuesEqual = (a: Values, b: Values) =>
  COLUMNS.every(c => {
    if (c.key !== "amount") return a[c.key] === b[c.key];
    /* Plain number while focused vs formatted text is not a change. */
    const pa = parseSheetAmount(a.amount);
    const pb = parseSheetAmount(b.amount);
    return pa && pb
      ? pa.minor === pb.minor && pa.negative === pb.negative
      : a.amount === b.amount;
  });
const isDirtyRow = (row: SheetRow): boolean => {
  if (row.deleted) return !row.isNew;
  if (row.isNew) return row.touched;
  return !!row.original && !valuesEqual(row.values, row.original);
};
const editableCell = (row: SheetRow, col: number, singleBusiness: boolean) => {
  if (row.deleted) return false;
  const key = COLUMNS[col].key;
  if (key === "business" && singleBusiness) return false;
  /* The bulk API cannot move a record to another business or change its
     entry_type, so those cells are set on new rows only. */
  if (!row.isNew && (key === "business" || key === "entry_type")) return false;
  if (row.locked) return key === "category" || key === "account";
  return true;
};

function rowFromItem(item: LedgerItem, memberships: Membership[]): SheetRow {
  const businessName = item.business_name
    || memberships.find(m => m.business_id === item.business_id)?.business_name
    || item.business_id;
  const entryType = item.entry_type === "income" ? "Income" : "Expense";
  const values: Values = {
    date: item.date.slice(0, 10),
    business: businessName,
    entry_type: entryType,
    category: item.category || "",
    description: item.description || "",
    counterparty: item.counterparty || "",
    account: item.account || "",
    amount: formatAmount(Math.abs(item.amount_minor),
      item.amount_minor < 0 && entryType === "Income" ? "Expense" : entryType,
      item.currency),
    currency: item.currency,
    status: statusFromApi(item.status),
    recurring_interval: recurringFromApi(item.recurring_interval),
  };
  return {
    clientId: item.id,
    isNew: false, touched: false, deleted: false,
    locked: item.origin !== "manual" || !item.editable,
    origin: item.origin,
    recordType: item.record_type, recordId: item.record_id,
    method: item.method || null,
    customCategory: null,
    values, original: { ...values },
  };
}

/* ---------------- grid row (memoized: typing re-renders one row) ------ */
type DropdownState = { open: boolean; highlight: number; active: boolean };
type CellHandlers = {
  focus: (r: number, c: number) => void;
  change: (r: number, c: number, v: string) => void;
  keyDown: (r: number, c: number,
    e: React.KeyboardEvent<HTMLInputElement>) => void;
  blur: (r: number, c: number) => void;
  paste: (r: number, c: number,
    e: React.ClipboardEvent<HTMLInputElement>) => void;
  selectOption: (r: number, c: number, opt: Option) => void;
  hoverOption: (idx: number) => void;
  register: (clientId: string, c: number, el: HTMLInputElement | null) => void;
  rowAction: (r: number, action: "duplicate" | "delete" | "undo") => void;
};
const NO_OPTIONS: Option[] = [];

const SheetGridRow = memo(function SheetGridRow({ row, index, focusCol,
  options, dropdown, errors, singleBusiness, handlers }: {
  row: SheetRow; index: number; focusCol: number; options: Option[];
  dropdown: DropdownState | null; errors: RowErrors | undefined;
  singleBusiness: boolean; handlers: CellHandlers;
}) {
  const dirty = isDirtyRow(row);
  const rowBg = row.deleted ? "bg-[#FEF2F2]"
    : row.locked ? "bg-[#F0F2F1]" : "bg-white";
  const originTag = row.origin === "sample_seed" ? "Sample"
    : row.locked ? "Auto" : "";
  return <tr className={`${rowBg} ${row.deleted ? "opacity-70" : ""}`}
    aria-label={`Row ${index + 1}${row.locked ? " (automatic, locked)" : ""}`}>
    <td className="sticky left-0 z-[5] bg-inherit border-r border-b border-[#E5E7EB]
      px-1 py-0 text-center align-middle">
      <span className="flex items-center justify-center gap-1 text-[11px]
        tabular-nums text-[#777]" title={dirty ? "Unsaved changes" : undefined}>
        {dirty && !row.deleted
          && <span className="w-1.5 h-1.5 rounded-full bg-[#D97706]" aria-hidden />}
        {index + 1}
      </span>
      {originTag && <span className="block text-[10px] font-semibold
        uppercase tracking-wide text-[#777]">{originTag}</span>}
    </td>
    {COLUMNS.map((colDef, c) => {
      const key = colDef.key;
      const editable = editableCell(row, c, singleBusiness);
      const error = errors?.[key];
      const showList = focusCol === c && dropdown?.open && editable
        && options.length > 0;
      return <td key={key}
        className={`relative border-r border-b border-[#E5E7EB] p-0 align-middle
          ${key === "date" ? "sticky left-[44px] z-[5] bg-inherit" : ""}
          ${error ? "bg-[#FEF2F2]" : ""}
          ${row.locked && editable && !error ? "bg-white" : ""}`}>
        <input
          ref={el => handlers.register(row.clientId, c, el)}
          aria-label={`${colDef.label}, row ${index + 1}`}
          aria-invalid={!!error}
          aria-haspopup={colDef.dropdown && editable ? "listbox" : undefined}
          aria-expanded={colDef.dropdown && editable ? !!showList : undefined}
          title={error || (row.locked && !editable
            ? "Automatic row — only Category and Source / Account can be edited"
            : undefined)}
          className={`w-full h-9 px-2 text-[13px] bg-transparent outline-none
            ${colDef.align === "right" ? "text-right tabular-nums font-medium" : ""}
            ${key === "amount" && row.values.entry_type === "Expense"
              ? "text-[#B91C1C]" : ""}
            ${key === "amount" && row.values.entry_type === "Income"
              ? "text-[#007A38]" : ""}
            ${!editable ? "text-[#777] cursor-not-allowed" : ""}
            ${row.deleted ? "line-through" : ""}
            ${error ? "text-[#B91C1C]" : ""}
            focus:shadow-[inset_0_0_0_2px_#00B14F]`}
          value={row.values[key]}
          readOnly={!editable}
          autoComplete="off"
          spellCheck={false}
          inputMode={key === "amount" ? "decimal" : undefined}
          placeholder={row.isNew && !row.touched
            ? (key === "category" ? "Category…" : key === "amount" ? "0" : "")
            : ""}
          onFocus={() => handlers.focus(index, c)}
          onChange={e => handlers.change(index, c, e.target.value)}
          onKeyDown={e => handlers.keyDown(index, c, e)}
          onBlur={() => handlers.blur(index, c)}
          onPaste={e => handlers.paste(index, c, e)}
        />
        {showList && <ul role="listbox" aria-label={`${colDef.label} options`}
          className={`absolute top-full z-30 mt-0.5 min-w-[190px] max-h-56
            overflow-y-auto rounded-xl border border-[#E5E7EB] bg-white py-1
            shadow-[0_4px_12px_rgba(15,23,42,.12)]
            ${c >= 8 ? "right-0" : "left-0"}`}>
          {options.map((opt, i) =>
            <li key={`${opt.value}-${i}`} role="option"
              aria-selected={dropdown.highlight === i}>
              <button type="button" tabIndex={-1}
                className={`w-full text-left px-3 py-1.5 text-[13px]
                  ${dropdown.highlight === i ? "bg-[#E3FAF5]" : ""}
                  ${opt.create ? "font-semibold text-[#007A38]" : ""}`}
                onMouseDown={e => { e.preventDefault();
                  handlers.selectOption(index, c, opt); }}
                onMouseEnter={() => handlers.hoverOption(i)}>
                {opt.label}
                {opt.hint && <span className="text-[#777]"> · {opt.hint}</span>}
              </button>
            </li>)}
        </ul>}
      </td>;
    })}
    <td className="border-b border-[#E5E7EB] px-1 py-0 align-middle">
      <div className="flex items-center justify-center gap-0.5">
        {row.locked
          ? <span className="p-1.5 text-[#777]"
              title="Automatic/sample row — no delete or duplicate">
              <Lock size={14} /></span>
          : row.deleted
          ? <button type="button" tabIndex={-1} title="Undo delete"
              aria-label={`Undo delete row ${index + 1}`}
              className="p-1.5 rounded-lg hover:bg-[#E3FAF5] text-[#007A38]"
              onClick={() => handlers.rowAction(index, "undo")}>
              <Undo2 size={15} /></button>
          : <>
              <button type="button" tabIndex={-1}
                title="Duplicate row (Ctrl+Shift+D)"
                aria-label={`Duplicate row ${index + 1}`}
                disabled={row.isNew && !row.touched}
                className="p-1.5 rounded-lg hover:bg-[#F0F2F1] text-[#555]
                  disabled:opacity-30"
                onClick={() => handlers.rowAction(index, "duplicate")}>
                <Copy size={15} /></button>
              <button type="button" tabIndex={-1}
                title={row.isNew ? "Remove row" : "Delete row (applied on Save)"}
                aria-label={`Delete row ${index + 1}`}
                disabled={row.isNew && !row.touched}
                className="p-1.5 rounded-lg hover:bg-[#FEE2E2] text-[#B91C1C]
                  disabled:opacity-30"
                onClick={() => handlers.rowAction(index, "delete")}>
                <Trash2 size={15} /></button>
            </>}
      </div>
    </td>
  </tr>;
});

/* ---------------- main sheet component ---------------- */
export default function FinanceLedgerSheet({ businessId, memberships,
  onClose, onDirtyChange }: {
  businessId: string; memberships: Membership[];
  onClose: () => void; onDirtyChange: (dirty: boolean) => void;
}) {
  const qc = useQueryClient();
  const isAll = businessId === "all";
  const singleBusiness = !isAll;
  const scopedMemberships = useMemo(() => {
    if (isAll) return memberships;
    const found = memberships.filter(m => m.business_id === businessId);
    return found.length ? found : [{
      business_id: businessId, business_name: businessId,
      business_slug: "", role: "", color: "", currency: "HUF",
    }];
  }, [isAll, memberships, businessId]);
  const defaultMembership = scopedMemberships[0];
  const defaultCurrency = defaultMembership
    && CURRENCIES.includes(defaultMembership.currency)
    ? defaultMembership.currency : "HUF";

  const ledgerQuery = useQuery({
    queryKey: ["ledger-sheet", businessId],
    queryFn: () => api.get<LedgerResponse>(isAll
      ? `/api/v1/finance/ledger?limit=${LOAD_LIMIT}`
      : `/api/v1/businesses/${businessId}/finance/ledger?limit=${LOAD_LIMIT}`),
    refetchOnWindowFocus: false,
  });
  const categoriesQuery = useQuery({
    queryKey: ["finance", "categories", businessId],
    queryFn: async () => {
      const path = isAll ? "/api/v1/finance/categories"
        : `/api/v1/businesses/${businessId}/finance/categories`;
      const data = await api.get<FinanceCategory[] | { items: FinanceCategory[] }>(path);
      return Array.isArray(data) ? data : data.items || [];
    },
  });
  const categories = useMemo(
    () => categoriesQuery.data || [], [categoriesQuery.data]);

  const [rows, setRows] = useState<SheetRow[]>([]);
  const [focus, setFocus] = useState<{ row: number; col: number } | null>(null);
  const [dropdown, setDropdown] = useState<DropdownState>(
    { open: false, highlight: -1, active: false });
  const [errors, setErrors] = useState<Record<string, RowErrors>>({});
  const [notice, setNotice] = useState("");
  const [saveError, setSaveError] = useState("");
  const [saving, setSaving] = useState(false);

  const rowsRef = useRef<SheetRow[]>([]);
  const focusRef = useRef<{ row: number; col: number } | null>(null);
  const dropdownRef = useRef(dropdown);
  dropdownRef.current = dropdown;
  const snapshotRef = useRef<SheetRow[]>([]);
  const initializedForRef = useRef<string>("");
  const inputRefs = useRef(new Map<string, HTMLInputElement>());
  const selectOnFocusRef = useRef(false);
  const focusSnapshotRef = useRef<{
    row: number; col: number; values: Values;
    customCategory: string | null; touched: boolean;
  } | null>(null);
  const idCounterRef = useRef(0);
  const savingRef = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const onDirtyChangeRef = useRef(onDirtyChange);
  onDirtyChangeRef.current = onDirtyChange;

  const blankRow = (): SheetRow => ({
    clientId: `new-${++idCounterRef.current}-${
      Math.random().toString(36).slice(2, 8)}`,
    isNew: true, touched: false, deleted: false, locked: false,
    origin: "manual", recordType: null, recordId: null, method: null,
    customCategory: null, original: null,
    values: {
      date: today(),
      business: defaultMembership?.business_name || "",
      entry_type: "Expense", category: "", description: "",
      counterparty: "", account: "", amount: "",
      currency: defaultCurrency, status: "Paid",
      recurring_interval: "One-time",
    },
  });

  /** Always keep BLANK_ROWS untouched blank rows at the bottom. */
  const ensureBlanks = (list: SheetRow[]): SheetRow[] => {
    let trailing = 0;
    for (let i = list.length - 1; i >= 0 && isUntouchedBlank(list[i]); i--)
      trailing++;
    if (trailing >= BLANK_ROWS) return list;
    return [...list,
      ...Array.from({ length: BLANK_ROWS - trailing }, () => blankRow())];
  };
  const updateRows = (next: SheetRow[], ensure = true): SheetRow[] => {
    const final = ensure ? ensureBlanks(next) : next;
    rowsRef.current = final;
    setRows(final);
    return final;
  };

  /* Load once per business scope; never overwrite local edits on refetch. */
  useEffect(() => {
    const data = ledgerQuery.data;
    if (!data || initializedForRef.current === businessId) return;
    initializedForRef.current = businessId;
    const loaded = ensureBlanks(
      data.items.map(item => rowFromItem(item, scopedMemberships)));
    snapshotRef.current = cloneRows(loaded);
    rowsRef.current = loaded;
    setRows(loaded);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ledgerQuery.data, businessId]);

  const dirtyCount = useMemo(() => rows.filter(isDirtyRow).length, [rows]);
  const dirty = dirtyCount > 0;
  useEffect(() => { onDirtyChangeRef.current(dirty); }, [dirty]);
  useEffect(() => () => onDirtyChangeRef.current(false), []);

  /* Unsaved-changes guards: browser close/reload + in-app nav links. */
  useEffect(() => {
    if (!dirty) return;
    const beforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    const clickGuard = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      const anchor = target?.closest?.("a[href]") as HTMLAnchorElement | null;
      if (!anchor) return;
      const href = anchor.getAttribute("href") || "";
      if (!href || href.startsWith("#")) return;
      if (!confirm("You have unsaved sheet changes. Leave and discard them?")) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    const businessSwitchGuard = (e: Event) => {
      const target = e.target as HTMLSelectElement | null;
      if (!target || target.tagName !== "SELECT") return;
      if (!(target.getAttribute("aria-label") || "")
        .startsWith("Business switcher")) return;
      if (!confirm("You have unsaved sheet changes. "
        + "Switch business and discard them?")) {
        e.preventDefault();
        e.stopPropagation();
        target.value = businessId;
      }
    };
    window.addEventListener("beforeunload", beforeUnload);
    document.addEventListener("click", clickGuard, true);
    document.addEventListener("change", businessSwitchGuard, true);
    return () => {
      window.removeEventListener("beforeunload", beforeUnload);
      document.removeEventListener("click", clickGuard, true);
      document.removeEventListener("change", businessSwitchGuard, true);
    };
  }, [dirty, businessId]);

  /* Drop the sheet query on unmount so re-entering Sheet mode always
     loads fresh rows instead of initializing from a stale cache. */
  useEffect(() => () => {
    qc.removeQueries({ queryKey: ["ledger-sheet", businessId] });
  }, [qc, businessId]);

  /* Keep untouched blank rows pointed at the default business/currency
     (e.g. if memberships arrive after the grid first renders). */
  const defaultBusinessName = defaultMembership?.business_name || "";
  useEffect(() => {
    if (!defaultBusinessName || !rowsRef.current.length) return;
    const needsSync = rowsRef.current.some(row => isUntouchedBlank(row)
      && (row.values.business !== defaultBusinessName
        || row.values.currency !== defaultCurrency));
    if (!needsSync) return;
    updateRows(rowsRef.current.map(row => isUntouchedBlank(row)
      ? { ...row, values: { ...row.values,
          business: defaultBusinessName, currency: defaultCurrency } }
      : row), false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [defaultBusinessName, defaultCurrency]);

  /* ---------------- lookups / options ---------------- */
  const membershipFor = (businessName: string) =>
    scopedMemberships.find(m =>
      norm(m.business_name) === norm(businessName)
      || norm(m.business_slug) === norm(businessName)
      || m.business_id === businessName.trim()) || null;
  const resolveBusiness = (text: string): string | null => {
    const exact = membershipFor(text);
    if (exact) return exact.business_name;
    const prefix = scopedMemberships.filter(m =>
      norm(m.business_name).startsWith(norm(text)) && norm(text));
    return prefix.length === 1 ? prefix[0].business_name : null;
  };
  const managedCategories = (row: SheetRow): FinanceCategory[] => {
    const membership = membershipFor(row.values.business);
    const kind = norm(row.values.entry_type);
    return categories
      .filter(c => (!membership || c.business_id === membership.business_id)
        && (kind !== "income" && kind !== "expense"
          || c.kind === kind || c.kind === "both"))
      .sort((a, b) => (a.sort_order || 0) - (b.sort_order || 0)
        || a.name.localeCompare(b.name));
  };
  const categoryIsControlled = (row: SheetRow): boolean => {
    const value = row.values.category.trim();
    if (!value) return false;
    if (!categoriesQuery.isSuccess) return true;
    if (managedCategories(row).some(c => norm(c.name) === norm(value)))
      return true;
    if (row.customCategory && norm(row.customCategory) === norm(value))
      return true;
    if (row.original && norm(row.original.category) === norm(value))
      return true;
    return false;
  };

  const typeahead = useMemo(() => {
    const accounts = new Set<string>(ledgerQuery.data?.filters?.accounts || []);
    const counterparties = new Set<string>();
    for (const row of rows) {
      if (row.values.account.trim()) accounts.add(row.values.account.trim());
      if (row.values.counterparty.trim())
        counterparties.add(row.values.counterparty.trim());
    }
    return {
      accounts: [...accounts].sort(),
      counterparties: [...counterparties].sort(),
    };
  }, [rows, ledgerQuery.data]);

  const optionsFor = (row: SheetRow, col: number): Option[] => {
    const key = COLUMNS[col].key;
    switch (key) {
      case "business":
        return scopedMemberships.map(m =>
          ({ value: m.business_name, label: m.business_name }));
      case "entry_type": return TYPE_OPTIONS;
      case "status": return STATUS_OPTIONS;
      case "recurring_interval": return RECURRING_OPTIONS;
      case "currency": return CURRENCY_OPTIONS;
      case "category": {
        const managed = managedCategories(row);
        const opts: Option[] = managed.map(c =>
          ({ value: c.name, label: c.name }));
        const current = row.values.category.trim();
        if (current && !managed.some(c => norm(c.name) === norm(current))
          && row.original && norm(row.original.category) === norm(current))
          opts.unshift({ value: current, label: current, hint: "existing" });
        return opts;
      }
      case "account":
        return typeahead.accounts.map(a => ({ value: a, label: a }));
      case "counterparty":
        return typeahead.counterparties.map(a => ({ value: a, label: a }));
      default: return NO_OPTIONS;
    }
  };

  /** Filtered dropdown list for the focused cell (type-to-filter). */
  const filteredOptions = (row: SheetRow, col: number): Option[] => {
    const key = COLUMNS[col].key;
    if (!COLUMNS[col].dropdown) return NO_OPTIONS;
    const all = optionsFor(row, col);
    const text = row.values[key].trim();
    const exact = all.some(o => norm(o.value) === norm(text));
    const freeText = key === "account" || key === "counterparty";
    let list = !text || (exact && !freeText) ? all
      : all.filter(o => norm(o.label).includes(norm(text))
          || norm(o.value).includes(norm(text)));
    if (key === "category" && text && !exact && categoriesQuery.isSuccess
      && !(row.customCategory && norm(row.customCategory) === norm(text))
      && !(row.original && norm(row.original.category) === norm(text))) {
      list = [...list, {
        value: text, label: `Create category “${text}”`, create: true,
        hint: "new managed category",
      }];
    }
    return list.slice(0, 12);
  };

  /* ---------------- cell commit (normalize on blur / navigate) -------- */
  const commitCell = (row: SheetRow, col: number): SheetRow => {
    const key = COLUMNS[col].key;
    const values = { ...row.values };
    let customCategory = row.customCategory;
    switch (key) {
      case "date": {
        const parsed = parseSheetDate(values.date);
        if (parsed) values.date = parsed;
        break;
      }
      case "business": {
        const resolved = resolveBusiness(values.business);
        if (resolved) {
          values.business = resolved;
          const membership = membershipFor(resolved);
          if (row.isNew && !values.amount.trim() && membership
            && CURRENCIES.includes(membership.currency))
            values.currency = membership.currency;
        }
        break;
      }
      case "entry_type": {
        const resolved = resolveType(values.entry_type);
        if (resolved) values.entry_type = resolved;
        if (values.entry_type === "Income" && values.status === "Overdue")
          values.status = "Pending";
        break;
      }
      case "category": {
        const text = values.category.trim();
        values.category = text;
        if (customCategory && norm(customCategory) === norm(text)) break;
        const managed = managedCategories(row)
          .find(c => norm(c.name) === norm(text));
        if (managed) { values.category = managed.name; customCategory = null; }
        else {
          const prefix = managedCategories(row)
            .filter(c => norm(c.name).startsWith(norm(text)) && text);
          if (prefix.length === 1) {
            values.category = prefix[0].name;
            customCategory = null;
          }
        }
        break;
      }
      case "amount": {
        const parsed = parseSheetAmount(values.amount);
        if (parsed && parsed.minor > 0) {
          /* A negative amount always means Expense; a positive amount
             keeps the chosen Type (default Expense on blank rows). On a
             saved Income row the type cannot change, so a negative amount
             stays visible and is flagged instead of silently flipping. */
          if (parsed.negative && row.isNew) values.entry_type = "Expense";
          else if (!parsed.negative && !resolveType(values.entry_type))
            values.entry_type = "Income";
          if (values.entry_type === "Income" && values.status === "Overdue")
            values.status = "Pending";
          values.amount = parsed.negative && !row.isNew
            && values.entry_type === "Income"
            ? signedMoney(-parsed.minor, values.currency)
            : formatAmount(parsed.minor, values.entry_type, values.currency);
        }
        break;
      }
      case "currency": {
        const resolved = resolveCurrency(values.currency);
        if (resolved) {
          values.currency = resolved;
          const parsed = parseSheetAmount(values.amount);
          if (parsed && parsed.minor > 0)
            values.amount = formatAmount(parsed.minor, values.entry_type,
              resolved);
        }
        break;
      }
      case "status": {
        const resolved = resolveStatus(values.status);
        if (resolved) values.status = resolved;
        if (values.entry_type === "Income" && values.status === "Overdue")
          values.status = "Pending";
        break;
      }
      case "recurring_interval": {
        const resolved = resolveRecurring(values.recurring_interval);
        if (resolved) values.recurring_interval = resolved;
        break;
      }
      default:
        values[key] = values[key].trim();
    }
    if (valuesEqual(values, row.values)
      && customCategory === row.customCategory) return row;
    return { ...row, values, customCategory };
  };

  /** Immediate per-cell error shown when a typed value cannot resolve. */
  const cellError = (row: SheetRow, col: number): string | null => {
    const key = COLUMNS[col].key;
    const text = row.values[key].trim();
    if (!text) return null;
    switch (key) {
      case "date":
        return parseSheetDate(text) ? null
          : "Enter a valid date, e.g. 2027-01-05.";
      case "business":
        return resolveBusiness(text) ? null
          : "Choose a business from the list.";
      case "entry_type":
        return resolveType(text) ? null : "Choose Income or Expense.";
      case "category":
        return categoryIsControlled(row) ? null
          : "Choose a category, or pick “Create category” in the list.";
      case "amount": {
        const parsed = parseSheetAmount(text);
        if (!parsed || parsed.minor <= 0)
          return "Enter an amount greater than zero, e.g. 97 650 or -97 650.";
        if (parsed.negative && !row.isNew
          && row.values.entry_type === "Income")
          return "This saved row is Income and its type cannot change. "
            + "Delete it and add an Expense row instead.";
        return null;
      }
      case "currency":
        return resolveCurrency(text) ? null : "Choose HUF, EUR or USD.";
      case "status":
        return resolveStatus(text)
          || ["Refunded", "Failed"].includes(text) ? null
          : "Choose Paid, Pending or Overdue.";
      case "recurring_interval":
        return resolveRecurring(text) ? null
          : "Choose One-time, Monthly or Yearly.";
      default: return null;
    }
  };

  const setFieldError = (clientId: string, key: FieldKey,
    message: string | null) => {
    setErrors(prev => {
      const rowErrors = { ...(prev[clientId] || {}) };
      if (message) rowErrors[key] = message;
      else delete rowErrors[key];
      const next = { ...prev };
      if (Object.keys(rowErrors).length) next[clientId] = rowErrors;
      else delete next[clientId];
      return next;
    });
  };

  const applyCommit = (r: number, c: number): SheetRow[] => {
    const list = rowsRef.current;
    const row = list[r];
    if (!row || !editableCell(row, c, singleBusiness)) return list;
    const committed = commitCell(row, c);
    const next = committed === row ? list
      : updateRows(list.map((item, i) => i === r ? committed : item));
    setFieldError(committed.clientId, COLUMNS[c].key,
      cellError(committed, c));
    return next;
  };

  /* ---------------- full validation before save ---------------- */
  const validateRows = (list: SheetRow[]): Record<string, RowErrors> => {
    const result: Record<string, RowErrors> = {};
    for (const row of list) {
      if (!isDirtyRow(row) || row.deleted) continue;
      const rowErrors: RowErrors = {};
      if (row.locked) {
        if (!row.values.category.trim())
          rowErrors.category = "Category is required.";
        else if (!categoryIsControlled(row))
          rowErrors.category =
            "Choose a category, or pick “Create category” in the list.";
      } else {
        if (!parseSheetDate(row.values.date))
          rowErrors.date = "Enter a valid date, e.g. 2027-01-05.";
        if (!resolveBusiness(row.values.business))
          rowErrors.business = "Choose a business from the list.";
        if (!resolveType(row.values.entry_type))
          rowErrors.entry_type = "Choose Income or Expense.";
        if (!row.values.category.trim())
          rowErrors.category = "Category is required.";
        else if (!categoryIsControlled(row))
          rowErrors.category =
            "Choose a category, or pick “Create category” in the list.";
        const amount = parseSheetAmount(row.values.amount);
        if (!amount || amount.minor <= 0)
          rowErrors.amount =
            "Enter an amount greater than zero, e.g. 97 650 or -97 650.";
        else if (amount.negative && !row.isNew
          && row.values.entry_type === "Income")
          rowErrors.amount = "This saved row is Income and its type "
            + "cannot change. Delete it and add an Expense row instead.";
        if (!resolveCurrency(row.values.currency))
          rowErrors.currency = "Choose HUF, EUR or USD.";
        if (!resolveStatus(row.values.status))
          rowErrors.status = "Choose Paid, Pending or Overdue.";
        if (!resolveRecurring(row.values.recurring_interval))
          rowErrors.recurring_interval =
            "Choose One-time, Monthly or Yearly.";
      }
      if (Object.keys(rowErrors).length) result[row.clientId] = rowErrors;
    }
    return result;
  };

  /* ---------------- focus / navigation ---------------- */
  const focusCell = (r: number, c: number, select = true) => {
    const list = rowsRef.current;
    if (r < 0 || r >= list.length) return;
    focusRef.current = { row: r, col: c };
    setFocus({ row: r, col: c });
    selectOnFocusRef.current = select;
    requestAnimationFrame(() => {
      const el = inputRefs.current.get(`${list[r].clientId}:${c}`);
      if (el) {
        el.focus();
        el.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    });
  };

  /** Next editable cell in Tab order (locked cells are skipped). */
  const tabTarget = (r: number, c: number, dir: 1 | -1):
    { row: number; col: number } | null => {
    const list = rowsRef.current;
    let row = r;
    let col = c;
    for (let guard = 0; guard < list.length * COLUMNS.length + 2; guard++) {
      col += dir;
      if (col >= COLUMNS.length) { col = 0; row++; }
      if (col < 0) { col = COLUMNS.length - 1; row--; }
      if (row < 0) return null;
      if (row >= list.length) {
        if (dir < 0) return null;
        updateRows([...rowsRef.current,
          ...Array.from({ length: BLANK_ROWS }, () => blankRow())], false);
        return tabTarget(r, c, dir);
      }
      if (editableCell(rowsRef.current[row], col, singleBusiness))
        return { row, col };
    }
    return null;
  };

  /** Enter / ArrowUp / ArrowDown: same column, skipping rows where this
      column is locked or deleted. */
  const verticalTarget = (r: number, c: number, dir: 1 | -1,
    skipLocked: boolean): { row: number; col: number } | null => {
    let row = r + dir;
    while (row >= 0) {
      if (row >= rowsRef.current.length) {
        if (dir < 0) return null;
        updateRows([...rowsRef.current,
          ...Array.from({ length: BLANK_ROWS }, () => blankRow())], false);
      }
      const candidate = rowsRef.current[row];
      if (!candidate.deleted
        && (!skipLocked || editableCell(candidate, c, singleBusiness)))
        return { row, col: c };
      row += dir;
    }
    return null;
  };

  const moveAfterCommit = (r: number, c: number,
    target: { row: number; col: number } | null) => {
    applyCommit(r, c);
    if (target) focusCell(target.row, target.col);
  };

  /* ---------------- cell event handlers ---------------- */
  const openDropdownFor = (row: SheetRow, col: number) => {
    if (COLUMNS[col].dropdown && editableCell(row, col, singleBusiness))
      setDropdown({ open: true, highlight: -1, active: false });
    else setDropdown({ open: false, highlight: -1, active: false });
  };

  const handleFocus = (r: number, c: number) => {
    const row = rowsRef.current[r];
    if (!row) return;
    const keyboardFocus = selectOnFocusRef.current;
    focusRef.current = { row: r, col: c };
    setFocus({ row: r, col: c });
    focusSnapshotRef.current = {
      row: r, col: c, values: { ...row.values },
      customCategory: row.customCategory, touched: row.touched,
    };
    /* Mouse click opens the list; Tab/Enter navigation does not, so
       arrow keys keep navigating the grid until the user types
       (type-to-filter) or presses Alt+ArrowDown. */
    if (keyboardFocus)
      setDropdown({ open: false, highlight: -1, active: false });
    else openDropdownFor(row, c);
    /* Amount cells edit as a plain signed number, format on blur. */
    if (COLUMNS[c].key === "amount" && editableCell(row, c, singleBusiness)) {
      const plain = plainAmount(row);
      if (plain !== row.values.amount)
        updateRows(rowsRef.current.map((item, i) => i === r
          ? { ...item, values: { ...item.values, amount: plain } } : item));
    }
    if (selectOnFocusRef.current) {
      selectOnFocusRef.current = false;
      const el = inputRefs.current.get(`${row.clientId}:${c}`);
      requestAnimationFrame(() => el?.select());
    }
  };

  const handleChange = (r: number, c: number, value: string) => {
    const key = COLUMNS[c].key;
    updateRows(rowsRef.current.map((item, i) => i === r
      ? { ...item, touched: item.isNew ? true : item.touched,
          values: { ...item.values, [key]: value } }
      : item));
    setFieldError(rowsRef.current[r].clientId, key, null);
    if (COLUMNS[c].dropdown)
      setDropdown({ open: true, highlight: -1, active: true });
    setNotice("");
    setSaveError("");
  };

  const handleBlur = (r: number, c: number) => {
    applyCommit(r, c);
    setDropdown({ open: false, highlight: -1, active: false });
  };

  const applyOption = (r: number, c: number, opt: Option) => {
    const key = COLUMNS[c].key;
    updateRows(rowsRef.current.map((item, i) => {
      if (i !== r) return item;
      return {
        ...item,
        touched: item.isNew ? true : item.touched,
        customCategory: key === "category"
          ? (opt.create ? opt.value : null) : item.customCategory,
        values: { ...item.values, [key]: opt.value },
      };
    }));
    applyCommit(r, c);
  };

  const handleSelectOption = (r: number, c: number, opt: Option) => {
    applyOption(r, c, opt);
    setDropdown({ open: false, highlight: -1, active: false });
    focusCell(r, c, false);
  };

  const fillDown = (r: number, c: number) => {
    if (r === 0) return;
    const list = rowsRef.current;
    const above = list[r - 1];
    const row = list[r];
    if (!above || !row || !editableCell(row, c, singleBusiness)) return;
    const key = COLUMNS[c].key;
    updateRows(list.map((item, i) => {
      if (i !== r) return item;
      const values = { ...item.values, [key]: above.values[key] };
      /* Filling an amount also carries its sign/type on new rows. */
      if (key === "amount" && item.isNew)
        values.entry_type = above.values.entry_type;
      return {
        ...item, values,
        touched: item.isNew ? true : item.touched,
        customCategory: key === "category"
          ? above.customCategory : item.customCategory,
      };
    }));
    applyCommit(r, c);
    setNotice(`Filled ${COLUMNS[c].label} down from the row above.`);
  };

  const duplicateRow = (r: number) => {
    const row = rowsRef.current[r];
    if (!row || row.locked || row.deleted) return;
    if (row.isNew && !row.touched) return;
    applyCommit(r, focusRef.current?.col ?? COL.category);
    const source = rowsRef.current[r];
    const copy: SheetRow = {
      ...source,
      clientId: `new-${++idCounterRef.current}-${
        Math.random().toString(36).slice(2, 8)}`,
      isNew: true, touched: true, deleted: false,
      recordType: null, recordId: null, original: null,
      values: { ...source.values },
    };
    const list = [...rowsRef.current];
    list.splice(r + 1, 0, copy);
    updateRows(list);
    setNotice("Row duplicated below — edit it, then Save.");
    focusCell(r + 1, focusRef.current?.col ?? COL.category);
  };

  const handleRowAction = (r: number,
    action: "duplicate" | "delete" | "undo") => {
    const row = rowsRef.current[r];
    if (!row) return;
    if (action === "duplicate") { duplicateRow(r); return; }
    if (action === "undo") {
      updateRows(rowsRef.current.map((item, i) =>
        i === r ? { ...item, deleted: false } : item));
      focusCell(r, COL.category);
      return;
    }
    /* delete */
    if (row.locked) return;
    if (row.isNew) {
      updateRows(rowsRef.current.filter((_, i) => i !== r));
      setErrors(prev => {
        const next = { ...prev };
        delete next[row.clientId];
        return next;
      });
      setNotice("Unsaved row removed.");
      focusCell(Math.min(r, rowsRef.current.length - 1), COL.category);
    } else {
      updateRows(rowsRef.current.map((item, i) =>
        i === r ? { ...item, deleted: true } : item));
      setNotice("Row marked for deletion — applied when you Save. "
        + "Use Undo to keep it.");
      const target = verticalTarget(r, COL.category, 1, true)
        || verticalTarget(r, COL.category, -1, true);
      if (target) focusCell(target.row, target.col);
    }
  };

  const handleKeyDown = (r: number, c: number,
    e: React.KeyboardEvent<HTMLInputElement>) => {
    const row = rowsRef.current[r];
    if (!row) return;
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.key.toLowerCase() === "d") {
      e.preventDefault();
      if (e.shiftKey) duplicateRow(r);
      else fillDown(r, c);
      return;
    }
    if (mod) return; /* Ctrl+S etc. handled globally; copy/paste native */
    const options = filteredOptions(row, c);
    const dd = dropdownRef.current;

    if (e.key === "Tab") {
      e.preventDefault();
      if (dd.open && dd.highlight >= 0 && options[dd.highlight])
        applyOption(r, c, options[dd.highlight]);
      moveAfterCommit(r, c, tabTarget(r, c, e.shiftKey ? -1 : 1));
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (dd.open && dd.active && dd.highlight >= 0 && options[dd.highlight])
        applyOption(r, c, options[dd.highlight]);
      moveAfterCommit(r, c,
        verticalTarget(r, c, e.shiftKey ? -1 : 1, true));
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      const snap = focusSnapshotRef.current;
      if (snap && snap.row === r && snap.col === c) {
        updateRows(rowsRef.current.map((item, i) => i === r
          ? { ...item, values: { ...snap.values },
              customCategory: snap.customCategory, touched: snap.touched }
          : item));
        setFieldError(row.clientId, COLUMNS[c].key, null);
      }
      setDropdown({ open: false, highlight: -1, active: false });
      requestAnimationFrame(() => e.currentTarget.select());
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const dir = e.key === "ArrowDown" ? 1 : -1;
      if (e.altKey && COLUMNS[c].dropdown
        && editableCell(row, c, singleBusiness)) {
        e.preventDefault();
        setDropdown({ open: true, highlight: 0, active: true });
        return;
      }
      if (dd.open && dd.active && options.length) {
        e.preventDefault();
        setDropdown(prev => ({
          ...prev,
          highlight: Math.max(0, Math.min(options.length - 1,
            prev.highlight + dir)),
        }));
        return;
      }
      e.preventDefault();
      moveAfterCommit(r, c, verticalTarget(r, c, dir as 1 | -1, false));
      return;
    }
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const el = e.currentTarget;
      const start = el.selectionStart ?? 0;
      const end = el.selectionEnd ?? 0;
      const allSelected = start === 0 && end === el.value.length
        && el.value.length > 0;
      const atEdge = e.key === "ArrowLeft" ? start === 0 && end === 0
        : start === el.value.length && end === el.value.length;
      if (allSelected || atEdge) {
        const targetCol = c + (e.key === "ArrowLeft" ? -1 : 1);
        if (targetCol >= 0 && targetCol < COLUMNS.length) {
          e.preventDefault();
          moveAfterCommit(r, c, { row: r, col: targetCol });
        }
      }
    }
  };

  /* ---------------- paste from Excel (TSV) ---------------- */
  const normalizePasted = (row: SheetRow, col: number,
    raw: string): SheetRow => {
    const key = COLUMNS[col].key;
    const text = raw.trim();
    const values = { ...row.values };
    let customCategory = row.customCategory;
    switch (key) {
      case "date": values.date = parseSheetDate(text) || text; break;
      case "business":
        if (!singleBusiness && row.isNew) {
          values.business = resolveBusiness(text) || text;
          const membership = membershipFor(values.business);
          if (!values.amount.trim() && membership
            && CURRENCIES.includes(membership.currency))
            values.currency = membership.currency;
        }
        break;
      case "entry_type":
        if (row.isNew) values.entry_type = resolveType(text) || text;
        break;
      case "category": {
        values.category = text;
        const managed = managedCategories({ ...row, values })
          .find(cat => norm(cat.name) === norm(text));
        if (managed) { values.category = managed.name; customCategory = null; }
        else if (text) customCategory = text; /* pasted = explicit */
        break;
      }
      case "amount": {
        const parsed = parseSheetAmount(text);
        if (parsed && parsed.minor > 0) {
          if (parsed.negative && row.isNew) values.entry_type = "Expense";
          if (parsed.negative && !row.isNew
            && values.entry_type === "Income")
            values.amount = signedMoney(-parsed.minor, values.currency);
          else
            values.amount = formatAmount(parsed.minor, values.entry_type,
              values.currency);
        } else values.amount = text;
        break;
      }
      case "currency": {
        values.currency = resolveCurrency(text) || text;
        const parsed = parseSheetAmount(values.amount);
        if (parsed && parsed.minor > 0 && CURRENCIES.includes(values.currency))
          values.amount = parsed.negative && !row.isNew
            && values.entry_type === "Income"
            ? signedMoney(-parsed.minor, values.currency)
            : formatAmount(parsed.minor, values.entry_type, values.currency);
        break;
      }
      case "status": {
        values.status = resolveStatus(text) || text;
        if (values.entry_type === "Income" && values.status === "Overdue")
          values.status = "Pending";
        break;
      }
      case "recurring_interval":
        values.recurring_interval = resolveRecurring(text) || text;
        break;
      default: values[key] = text;
    }
    return { ...row, values, customCategory,
      touched: row.isNew ? true : row.touched };
  };

  const handlePaste = (r: number, c: number,
    e: React.ClipboardEvent<HTMLInputElement>) => {
    const text = e.clipboardData.getData("text/plain");
    if (!text || (!text.includes("\t") && !text.includes("\n"))) return;
    e.preventDefault();
    const grid = parseTsv(text);
    if (!grid.length) return;
    let list = [...rowsRef.current];
    const needed = r + grid.length;
    while (list.length < needed) list.push(blankRow());
    let written = 0;
    grid.forEach((cells, dr) => {
      const targetRow = r + dr;
      cells.forEach((cellText, dc) => {
        const targetCol = c + dc;
        if (targetCol >= COLUMNS.length) return;
        const row = list[targetRow];
        if (!editableCell(row, targetCol, singleBusiness)) return;
        list[targetRow] = normalizePasted(row, targetCol, cellText);
        written++;
      });
    });
    list = updateRows(list);
    /* Re-check pasted cells for immediate errors. */
    grid.forEach((cells, dr) => {
      cells.forEach((_, dc) => {
        const targetCol = c + dc;
        if (targetCol >= COLUMNS.length) return;
        const row = list[r + dr];
        if (row) setFieldError(row.clientId, COLUMNS[targetCol].key,
          cellError(row, targetCol));
      });
    });
    setNotice(`Pasted ${grid.length} row${grid.length === 1 ? "" : "s"} `
      + `(${written} cells). Review, then Save.`);
    focusCell(r, c);
  };

  /* ---------------- save (one atomic bulk batch) ---------------- */
  const buildPayload = (list: SheetRow[]) => {
    const creates: Record<string, unknown>[] = [];
    const updates: Record<string, unknown>[] = [];
    const deletes: Record<string, unknown>[] = [];
    for (const row of list) {
      if (!isDirtyRow(row)) continue;
      const membership = membershipFor(row.values.business);
      const businessIdValue = membership?.business_id || "";
      if (row.deleted) {
        deletes.push({ client_id: row.clientId, business_id: businessIdValue,
          record_type: row.recordType, record_id: row.recordId });
        continue;
      }
      if (row.locked) {
        /* Automatic/sample: annotation fields only. */
        updates.push({ client_id: row.clientId,
          business_id: businessIdValue, record_type: row.recordType,
          record_id: row.recordId,
          category: row.values.category.trim(),
          account: row.values.account.trim() || null });
        continue;
      }
      const amount = parseSheetAmount(row.values.amount);
      const status = row.values.entry_type === "Income"
        && row.values.status === "Overdue" ? "pending"
        : norm(row.values.status);
      const fields: Record<string, unknown> = {
        business_id: businessIdValue,
        entry_type: norm(row.values.entry_type),
        date: parseSheetDate(row.values.date) || row.values.date,
        category: row.values.category.trim(),
        description: row.values.description.trim() || null,
        counterparty: row.values.counterparty.trim() || null,
        account: row.values.account.trim() || null,
        amount_minor: amount?.minor || 0,
        currency: row.values.currency,
        status,
        recurring_interval: recurringToApi(row.values.recurring_interval),
        ...(row.method ? { method: row.method } : {}),
      };
      if (row.isNew) creates.push({ client_id: row.clientId, ...fields });
      else updates.push({ client_id: row.clientId,
        record_type: row.recordType, record_id: row.recordId, ...fields });
    }
    return { creates, updates, deletes };
  };

  const mapBackendErrors = (error: unknown): boolean => {
    const data = (error as { data?: unknown })?.data;
    const record = (v: unknown): Record<string, unknown> | null =>
      v && typeof v === "object" && !Array.isArray(v)
        ? v as Record<string, unknown> : null;
    const root = record(data);
    const detail = record(root?.detail) || root;
    const rawErrors = detail?.errors;
    if (!Array.isArray(rawErrors) || !rawErrors.length) return false;
    const fieldMap: Record<string, FieldKey> = {
      date: "date", business_id: "business", entry_type: "entry_type",
      category: "category", description: "description",
      counterparty: "counterparty", account: "account",
      amount_minor: "amount", amount: "amount", currency: "currency",
      status: "status", recurring_interval: "recurring_interval",
    };
    const mapped: Record<string, RowErrors> = {};
    let firstFocus: { row: number; col: number } | null = null;
    for (const raw of rawErrors) {
      const item = record(raw);
      if (!item) continue;
      const clientId = typeof item.client_id === "string"
        ? item.client_id : "";
      const field = typeof item.field === "string"
        ? fieldMap[item.field] : undefined;
      const message = typeof item.message === "string"
        ? item.message : "This row could not be saved.";
      if (!clientId || !field) continue;
      mapped[clientId] = { ...(mapped[clientId] || {}), [field]: message };
      if (!firstFocus) {
        const rowIdx = rowsRef.current
          .findIndex(row => row.clientId === clientId);
        if (rowIdx >= 0) firstFocus = { row: rowIdx, col: COL[field] };
      }
    }
    if (!Object.keys(mapped).length) return false;
    setErrors(prev => ({ ...prev, ...mapped }));
    if (firstFocus) focusCell(firstFocus.row, firstFocus.col);
    return true;
  };

  const save = async (closeAfter: boolean, fromButton: boolean) => {
    if (savingRef.current) return;
    const currentFocus = focusRef.current;
    if (currentFocus) applyCommit(currentFocus.row, currentFocus.col);
    setDropdown({ open: false, highlight: -1, active: false });
    const list = rowsRef.current;
    const validation = validateRows(list);
    setErrors(validation);
    const errorCount = Object.values(validation)
      .reduce((n, rowErrors) => n + Object.keys(rowErrors).length, 0);
    if (errorCount) {
      setSaveError(`Cannot save yet: ${errorCount} cell${
        errorCount === 1 ? "" : "s"} need attention (highlighted below).`);
      const firstClientId = Object.keys(validation)[0];
      const firstField = Object.keys(validation[firstClientId])[0] as FieldKey;
      const rowIdx = list.findIndex(row => row.clientId === firstClientId);
      if (rowIdx >= 0) focusCell(rowIdx, COL[firstField]);
      return;
    }
    const payload = buildPayload(list);
    const opCount = payload.creates.length + payload.updates.length
      + payload.deletes.length;
    if (!opCount) {
      if (closeAfter) onCloseRef.current();
      else setNotice("Nothing to save — the sheet matches the ledger.");
      return;
    }
    savingRef.current = true;
    setSaving(true);
    setSaveError("");
    try {
      const result = await api.post<BulkResult>(
        "/api/v1/finance/ledger/bulk", payload);
      const itemByClient = new Map<string, LedgerItem>();
      for (const entry of [...(result.created || []),
        ...(result.updated || [])])
        if (entry?.client_id && entry.item)
          itemByClient.set(entry.client_id, entry.item);
      const deletedIds = new Set<string>(
        (result.deleted || []).map(d =>
          typeof d === "string" ? d : d.client_id));
      /* If the server confirmed the delete count but not the ids,
         trust the count for the rows we sent. */
      if (!deletedIds.size && payload.deletes.length
        && result.counts?.deleted === payload.deletes.length)
        for (const d of payload.deletes)
          deletedIds.add(String(d.client_id));

      const next = list
        .filter(row => !deletedIds.has(row.clientId))
        .map(row => {
          const item = itemByClient.get(row.clientId);
          if (!item) return row;
          /* Server ids mapped in place: same position, same clientId,
             no grid jump or reorder. */
          return { ...rowFromItem(item, scopedMemberships),
            clientId: row.clientId };
        });
      const finalRows = updateRows(next);
      snapshotRef.current = cloneRows(finalRows);
      setErrors({});
      const created = result.counts?.created ?? result.created?.length ?? 0;
      const updated = result.counts?.updated ?? result.updated?.length ?? 0;
      const deleted = result.counts?.deleted ?? deletedIds.size;
      setNotice(`Saved: ${created} created, ${updated} updated, `
        + `${deleted} deleted.`);
      qc.invalidateQueries({ queryKey: ["finance"] });
      qc.invalidateQueries({ queryKey: ["analytics"] });
      qc.invalidateQueries({ queryKey: ["ledger-sheet", businessId] });
      if (closeAfter) { onCloseRef.current(); return; }
      if (fromButton && currentFocus) {
        const rowIdx = Math.min(currentFocus.row, finalRows.length - 1);
        if (rowIdx >= 0) focusCell(rowIdx, currentFocus.col, false);
      }
    } catch (error) {
      const mapped = mapBackendErrors(error);
      setSaveError((error instanceof Error ? error.message
        : "Saving failed. Nothing was changed.")
        + (mapped ? " Problem cells are highlighted." : ""));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };

  const discard = () => {
    if (!dirty) return;
    if (!confirm(`Discard ${dirtyCount} unsaved change${
      dirtyCount === 1 ? "" : "s"} and reload the sheet as last saved?`))
      return;
    const restored = cloneRows(snapshotRef.current);
    updateRows(restored, false);
    setErrors({});
    setSaveError("");
    setNotice("Unsaved changes discarded.");
  };

  /* Ctrl+S = Save, Ctrl+Shift+S = Save & Close (never the browser's). */
  const saveRef = useRef(save);
  saveRef.current = save;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void saveRef.current(e.shiftKey, false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const implRef = useRef({
    focus: handleFocus, change: handleChange, keyDown: handleKeyDown,
    blur: handleBlur, paste: handlePaste,
    selectOption: handleSelectOption, rowAction: handleRowAction,
  });
  const handlers = useMemo<CellHandlers>(() => {
    const impl = () => implRef.current;
    return {
      focus: (r, c) => impl().focus(r, c),
      change: (r, c, v) => impl().change(r, c, v),
      keyDown: (r, c, e) => impl().keyDown(r, c, e),
      blur: (r, c) => impl().blur(r, c),
      paste: (r, c, e) => impl().paste(r, c, e),
      selectOption: (r, c, opt) => impl().selectOption(r, c, opt),
      hoverOption: idx => setDropdown(prev =>
        ({ ...prev, highlight: idx, active: true })),
      register: (clientId, c, el) => {
        const key = `${clientId}:${c}`;
        if (el) inputRefs.current.set(key, el);
        else inputRefs.current.delete(key);
      },
      rowAction: (r, action) => impl().rowAction(r, action),
    };
  }, []);
  implRef.current = {
    focus: handleFocus, change: handleChange, keyDown: handleKeyDown,
    blur: handleBlur, paste: handlePaste,
    selectOption: handleSelectOption, rowAction: handleRowAction,
  };

  /* ---------------- derived display data ---------------- */
  const sheetTotals = useMemo(() => {
    const totals = new Map<string, number>();
    for (const row of rows) {
      if (row.deleted || isUntouchedBlank(row)) continue;
      const parsed = parseSheetAmount(row.values.amount);
      if (!parsed || parsed.minor === 0) continue;
      const currency = resolveCurrency(row.values.currency)
        || row.values.currency;
      if (!CURRENCIES.includes(currency)) continue;
      const signed = row.values.entry_type === "Income" && !parsed.negative
        ? parsed.minor : -parsed.minor;
      totals.set(currency, (totals.get(currency) || 0) + signed);
    }
    return [...totals.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [rows]);

  const errorList = useMemo(() => {
    const list: { clientId: string; row: number; field: FieldKey;
      message: string }[] = [];
    rows.forEach((row, index) => {
      const rowErrors = errors[row.clientId];
      if (!rowErrors) return;
      for (const [field, message] of Object.entries(rowErrors))
        if (message) list.push({ clientId: row.clientId, row: index,
          field: field as FieldKey, message });
    });
    return list;
  }, [rows, errors]);

  const total = ledgerQuery.data?.total;
  const loadedCount = ledgerQuery.data?.items.length || 0;
  const focusedRow = focus ? rows[focus.row] : undefined;
  const focusedOptions = focusedRow && focus
    ? filteredOptions(focusedRow, focus.col) : NO_OPTIONS;

  const goToNewRow = () => {
    const idx = rowsRef.current.findIndex(isUntouchedBlank);
    if (idx >= 0) focusCell(idx, COL.category);
  };
  const addRows = () => {
    const before = rowsRef.current.length;
    updateRows([...rowsRef.current,
      ...Array.from({ length: BLANK_ROWS }, () => blankRow())], false);
    focusCell(before, COL.category);
  };

  if (!memberships.length && !singleBusiness)
    return <div className="card p-8 text-center text-sm text-[#777]">
      No business is available for your account yet, so there is no ledger
      to edit.</div>;

  return <section className="space-y-3" aria-label="Ledger sheet mode">
    {/* toolbar */}
    <div className="card p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="font-semibold">Sheet mode</h2>
        <span className={`inline-flex items-center gap-1.5 text-[13px]
          font-medium ${dirty ? "text-[#92400E]" : "text-[#007A38]"}`}
          role="status">
          <span className={`w-2 h-2 rounded-full ${
            dirty ? "bg-[#D97706]" : "bg-[#00B14F]"}`} aria-hidden />
          {dirty ? `${dirtyCount} unsaved change${dirtyCount === 1 ? "" : "s"}`
            : "All changes saved"}
        </span>
        {sheetTotals.length > 0 && <span className="text-[13px] text-[#555]
          tabular-nums">
          Sheet net (loaded rows): {sheetTotals.map(([currency, minor]) =>
            `${currency} ${signedMoney(minor, currency)}`).join(" · ")}
        </span>}
        <div className="flex-1" />
        <button type="button" className="btn-ghost text-sm !py-2"
          onClick={goToNewRow}>New entry row</button>
        <button type="button" className="btn-ghost text-sm !py-2
          flex items-center gap-1" onClick={addRows}>
          <Plus size={15} /> Add rows</button>
        <button type="button" className="btn-ghost text-sm !py-2"
          disabled={!dirty || saving} onClick={discard}>Discard</button>
        <button type="button" className="btn-ghost text-sm !py-2
          flex items-center gap-1.5" disabled={!dirty || saving}
          onClick={() => void save(false, true)}>
          <Save size={15} /> {saving ? "Saving…" : "Save"}</button>
        <button type="button" className="btn-primary text-sm !py-2
          flex items-center gap-1.5" disabled={saving}
          onClick={() => void save(true, true)}>
          <Save size={15} /> {saving ? "Saving…" : "Save & Close"}</button>
      </div>
      <p className="text-xs text-[#777] mt-2 leading-relaxed">
        Type like in Excel — nothing is saved until you press Save.
        Tab / Shift+Tab move cell to cell · Enter moves down · Arrow keys
        navigate · Type in a dropdown cell to filter it (Alt+↓ opens the
        list) · Esc undoes the cell · Ctrl+D fills down from the row
        above · Ctrl+Shift+D duplicates the row · Ctrl+S saves ·
        Ctrl+Shift+S saves &amp; closes · Paste copied Excel cells (TSV)
        to fill right/down. A negative amount means Expense; dates accept
        2027-01-05 or 05.01.2027. Grey automatic/sample rows are locked
        except Category and Source / Account. Type and Business can only
        be set on new rows.
      </p>
    </div>

    {total !== undefined && total > LOAD_LIMIT && <div
      className="card p-3 text-sm bg-[#FEF3C7] text-[#92400E]" role="status">
      Showing the newest {loadedCount} of {total} entries in Sheet mode.
      Older entries stay in Professional view (use its filters there);
      saving here only changes the rows shown in this grid.
    </div>}
    {categoriesQuery.error && <div className="card p-3 text-sm
      bg-[#FEF3C7] text-[#92400E]" role="status">
      Categories could not be loaded, so the category list may be empty.
      Existing categories still save; new names are checked by the server.
    </div>}
    {notice && <div className="card p-3 text-sm bg-[#E3FAF5] text-[#007A38]"
      role="status">{notice}</div>}
    {saveError && <div className="card p-3 text-sm bg-[#FEF2F2]
      text-[#B91C1C]" role="alert">{saveError}</div>}
    {errorList.length > 0 && <div className="card p-3 text-sm
      bg-[#FEF2F2]" role="alert">
      <p className="font-semibold text-[#B91C1C] mb-1">
        Fix these cells before saving:</p>
      <ul className="space-y-0.5">
        {errorList.slice(0, 20).map(item =>
          <li key={`${item.clientId}-${item.field}`}>
            <button type="button" className="text-left text-[#B91C1C]
              underline decoration-dotted"
              onClick={() => focusCell(item.row, COL[item.field])}>
              Row {item.row + 1}, {COLUMNS[COL[item.field]].label}:{" "}
              {item.message}
            </button>
          </li>)}
        {errorList.length > 20
          && <li className="text-[#B91C1C]">
            …and {errorList.length - 20} more.</li>}
      </ul>
    </div>}

    {/* grid */}
    <div className="card overflow-auto max-h-[72dvh]" aria-label="Ledger grid">
      {ledgerQuery.isLoading && !rows.length
        ? <div className="p-8 space-y-2" aria-label="Loading sheet">
            {[0, 1, 2, 3, 4, 5].map(i =>
              <div key={i} className="h-9 rounded-lg bg-[#F0F2F1]
                animate-pulse" />)}
          </div>
        : ledgerQuery.error && !rows.length
        ? <div className="p-8 text-center text-sm">
            <p className="text-[#B91C1C] mb-3">
              {ledgerQuery.error instanceof Error
                ? ledgerQuery.error.message
                : "The ledger could not be loaded."}</p>
            <button type="button" className="btn-ghost text-sm"
              onClick={() => { initializedForRef.current = "";
                void ledgerQuery.refetch(); }}>Retry</button>
          </div>
        : <div className="pb-28">
          <table className="border-collapse text-[13px]"
            style={{ minWidth: 44 + COLUMNS.reduce((n, c) => n + c.width, 0)
              + 76 }}>
            <colgroup>
              <col style={{ width: 44 }} />
              {COLUMNS.map(c => <col key={c.key} style={{ width: c.width }} />)}
              <col style={{ width: 76 }} />
            </colgroup>
            <thead>
              <tr>
                <th className="sticky top-0 left-0 z-20 bg-[#F7F7F7]
                  border-r border-b border-[#E5E7EB] px-1 py-2 text-[11px]
                  font-semibold text-[#777]">#</th>
                {COLUMNS.map(c =>
                  <th key={c.key}
                    className={`sticky top-0 z-10 bg-[#F7F7F7] border-r
                      border-b border-[#E5E7EB] px-2 py-2 text-xs
                      font-semibold text-[#555] whitespace-nowrap
                      ${c.align === "right" ? "text-right" : "text-left"}
                      ${c.key === "date"
                        ? "left-[44px] z-20" : ""}`}>
                    {c.label}
                  </th>)}
                <th className="sticky top-0 z-10 bg-[#F7F7F7] border-b
                  border-[#E5E7EB] px-1 py-2 text-xs font-semibold
                  text-[#555]">
                  <span className="sr-only">Row actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) =>
                <SheetGridRow key={row.clientId} row={row} index={index}
                  focusCol={focus?.row === index ? focus.col : -1}
                  options={focus?.row === index ? focusedOptions : NO_OPTIONS}
                  dropdown={focus?.row === index ? dropdown : null}
                  errors={errors[row.clientId]}
                  singleBusiness={singleBusiness}
                  handlers={handlers} />)}
            </tbody>
          </table>
        </div>}
    </div>
    <p className="text-xs text-[#777]">
      {loadedCount} existing entr{loadedCount === 1 ? "y" : "ies"} loaded
      {isAll ? " across all businesses you can access"
        : ` for ${defaultMembership?.business_name || "this business"}`},
      plus blank rows at the bottom for new entries. Deleted rows are
      crossed out and only removed when you Save.
    </p>
  </section>;
}
