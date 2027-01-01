import { useEffect, useId, useRef, useState } from "react";
import { Check, ChevronDown, Loader2, Plus, X } from "lucide-react";

/**
 * Searchable comboboxes for the contact form with inline creation, so a new
 * tag/list/company can be created and selected without leaving the modal.
 * Panels render in-flow (not floating) so the modal's own scroll area never
 * clips them. Enter inside a picker never submits the surrounding form.
 */

export type PickerOption = { id: string; name: string; sublabel?: string };

const norm = (s: string) => s.trim().toLowerCase();
const MAX_ROWS = 50;

function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : "Something went wrong";
}

type SharedProps = {
  label: string;
  options: PickerOption[];
  loading?: boolean;
  loadError?: unknown;
  onRetry?: () => void;
};

/* ------------------------------------------------------------------ */
/* Tags / lists: searchable multi-select with chips + inline create   */
/* ------------------------------------------------------------------ */

export function MultiCreateSelect({
  label, singular, options, selectedIds, fallbackOptions = [], onChange, onCreate,
  loading, loadError, onRetry, chipVariant = "green", maxLength,
}: SharedProps & {
  singular: string; // "tag" | "list"
  selectedIds: string[];
  fallbackOptions?: PickerOption[]; // names for initially-selected ids before options load
  onChange: (ids: string[]) => void;
  onCreate: (name: string) => Promise<PickerOption>;
  chipVariant?: "green" | "charcoal";
  maxLength?: number;
}) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(-1);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const rowRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const selectedRef = useRef(selectedIds);
  selectedRef.current = selectedIds;
  const uid = useId().replace(/:/g, "");
  const listboxId = `${uid}-listbox`;

  const trimmed = query.trim();
  const exact = options.find(o => norm(o.name) === norm(trimmed));
  const filtered = options
    .filter(o => !trimmed || o.name.toLowerCase().includes(trimmed.toLowerCase()))
    .slice(0, MAX_ROWS);
  const canCreate = !!trimmed && !exact;
  const rowCount = filtered.length + (canCreate ? 1 : 0);
  const nameOf = (id: string) =>
    options.find(o => o.id === id)?.name ?? fallbackOptions.find(o => o.id === id)?.name ?? "…";

  useEffect(() => { setHighlight(-1); }, [query]);
  useEffect(() => {
    if (highlight >= 0) rowRefs.current[highlight]?.scrollIntoView({ block: "nearest" });
  }, [highlight]);

  const select = (id: string) => {
    if (!selectedRef.current.includes(id)) onChange([...selectedRef.current, id]);
  };
  const toggle = (id: string) =>
    onChange(selectedRef.current.includes(id)
      ? selectedRef.current.filter(x => x !== id) : [...selectedRef.current, id]);

  const createOrSelectExact = async () => {
    if (!trimmed || creating) return;
    if (exact) { select(exact.id); setQuery(""); setError(""); return; }
    setCreating(true); setError("");
    try {
      const created = await onCreate(trimmed);
      select(created.id);
      setQuery(q => (norm(q) === norm(trimmed) ? "" : q));
      inputRef.current?.focus();
    } catch (e) {
      setError(errorMessage(e)); // query + form data are preserved
      inputRef.current?.focus();
    } finally {
      setCreating(false);
    }
  };

  const activateRow = (index: number) => {
    if (index < filtered.length) {
      toggle(filtered[index].id);
      inputRef.current?.focus();
    } else if (canCreate) {
      void createOrSelectExact();
    }
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault(); // never submit the contact form from a picker
      if (highlight >= 0) activateRow(highlight);
      else void createOrSelectExact();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setOpen(true);
      if (rowCount === 0) return;
      const delta = e.key === "ArrowDown" ? 1 : -1;
      setHighlight(h => {
        const next = h + delta;
        return next < -1 ? rowCount - 1 : next >= rowCount ? -1 : next;
      });
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  };

  const chipClass = chipVariant === "green"
    ? "bg-[#00B14F] text-white" : "bg-[#2E2E2E] text-white";

  return (
    <div
      onBlur={e => { if (!creating && !e.currentTarget.contains(e.relatedTarget as Node)) setOpen(false); }}
    >
      <span id={`${uid}-label`} className="block text-[13px] font-medium mb-1.5">{label}</span>
      {selectedIds.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mb-2">
          {selectedIds.map(id => (
            <span key={id} className={`inline-flex items-center gap-1 pl-2.5 pr-1 py-1 rounded-full text-xs font-semibold ${chipClass}`}>
              {nameOf(id)}
              <button type="button" aria-label={`Remove ${singular} ${nameOf(id)}`}
                className="p-0.5 rounded-full hover:bg-white/25"
                onClick={() => onChange(selectedIds.filter(x => x !== id))}>
                <X size={12} />
              </button>
            </span>
          ))}
        </div>
      )}
      <div className="relative">
        <input
          ref={inputRef}
          className="input pr-9"
          role="combobox"
          aria-labelledby={`${uid}-label`}
          aria-expanded={open}
          aria-controls={listboxId}
          aria-activedescendant={highlight >= 0 ? `${uid}-row-${highlight}` : undefined}
          aria-autocomplete="list"
          autoComplete="off"
          maxLength={maxLength}
          disabled={loading}
          placeholder={loading ? `Loading ${label.toLowerCase()}…`
            : options.length ? `Search or create a ${singular}…` : `Type a name, press Enter to create a ${singular}`}
          value={query}
          onChange={e => { setQuery(e.target.value); setOpen(true); setError(""); }}
          onFocus={() => setOpen(true)}
          onKeyDown={onKeyDown}
        />
        {creating
          ? <Loader2 size={16} className="absolute right-3 top-3 animate-spin text-[#777]" aria-hidden />
          : <ChevronDown size={16} className="absolute right-3 top-3 text-[#777] pointer-events-none" aria-hidden />}
      </div>
      {open && !loading && (
        <div className="mt-1.5 border border-[#E5E7EB] rounded-xl bg-white overflow-hidden">
          <ul id={listboxId} role="listbox" aria-multiselectable="true"
            aria-labelledby={`${uid}-label`} className="max-h-52 overflow-y-auto py-1">
            {filtered.map((o, i) => {
              const isSelected = selectedIds.includes(o.id);
              return (
                <li key={o.id} role="option" id={`${uid}-row-${i}`} aria-selected={isSelected}>
                  <button type="button" tabIndex={-1}
                    ref={el => { rowRefs.current[i] = el; }}
                    onMouseEnter={() => setHighlight(i)}
                    onClick={() => activateRow(i)}
                    className={`w-full flex items-center gap-2 px-3 py-2 text-sm text-left ${
                      highlight === i ? "bg-[#E3FAF5]" : "bg-white"}`}>
                    <span className="flex-1 min-w-0 truncate">{o.name}
                      {o.sublabel && <span className="text-[#777]"> · {o.sublabel}</span>}</span>
                    {isSelected && <Check size={15} className="text-[#007A38] shrink-0" aria-hidden />}
                  </button>
                </li>
              );
            })}
            {canCreate && (
              <li role="option" id={`${uid}-row-${filtered.length}`} aria-selected={false}>
                <button type="button" tabIndex={-1}
                  ref={el => { rowRefs.current[filtered.length] = el; }}
                  disabled={creating}
                  onMouseEnter={() => setHighlight(filtered.length)}
                  onClick={() => void createOrSelectExact()}
                  className={`w-full flex items-center gap-2 px-3 py-2 text-sm text-left font-medium text-[#007A38] disabled:opacity-55 ${
                    highlight === filtered.length ? "bg-[#E3FAF5]" : "bg-white"}`}>
                  {creating ? <Loader2 size={15} className="animate-spin shrink-0" aria-hidden />
                    : <Plus size={15} className="shrink-0" aria-hidden />}
                  <span className="truncate">{creating ? `Creating ${singular}…` : `Create ${singular} “${trimmed}”`}</span>
                </button>
              </li>
            )}
            {!filtered.length && !canCreate && (
              <li className="px-3 py-2 text-sm text-[#777]">
                {options.length ? `No ${label.toLowerCase()} match.` : `No ${label.toLowerCase()} yet — type a name above to create the first one.`}
              </li>
            )}
          </ul>
        </div>
      )}
      {!!loadError && (
        <p className="text-xs text-[#B91C1C] mt-1.5" role="alert">
          Could not load {label.toLowerCase()}: {errorMessage(loadError)}{" "}
          {onRetry && <button type="button" className="font-semibold underline" onClick={onRetry}>Retry</button>}
        </p>
      )}
      {error && <p className="text-xs text-[#B91C1C] mt-1.5" role="alert">{error}</p>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Company: searchable single-select combobox + inline quick-create   */
/* ------------------------------------------------------------------ */

export function CompanyCombobox({
  label = "Company", options, selectedId, selectedName, onChange, onCreate,
  loading, loadError, onRetry,
}: Omit<SharedProps, "label"> & {
  label?: string;
  selectedId: string;
  selectedName?: string; // fallback display before options load (edit form)
  onChange: (id: string) => void;
  onCreate: (name: string, website: string) => Promise<PickerOption>;
}) {
  const [query, setQuery] = useState<string | null>(null); // null = show selected name
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(-1);
  const [website, setWebsite] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const rowRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const uid = useId().replace(/:/g, "");
  const listboxId = `${uid}-listbox`;

  const selected = options.find(o => o.id === selectedId);
  const searchText = query ?? "";
  const trimmed = searchText.trim();
  const exact = options.find(o => norm(o.name) === norm(trimmed));
  const filtered = options
    .filter(o => !trimmed
      || o.name.toLowerCase().includes(trimmed.toLowerCase())
      || (o.sublabel ?? "").toLowerCase().includes(trimmed.toLowerCase()))
    .slice(0, MAX_ROWS);
  const canCreate = !!trimmed && !exact;
  const showNone = !trimmed;
  // Rows: optional "No company" first, then filtered companies.
  const rowCount = filtered.length + (showNone ? 1 : 0);

  useEffect(() => { setHighlight(-1); }, [query]);
  useEffect(() => {
    if (highlight >= 0) rowRefs.current[highlight]?.scrollIntoView({ block: "nearest" });
  }, [highlight]);

  const close = () => { setOpen(false); setQuery(null); setWebsite(""); setError(""); };
  const choose = (id: string) => { onChange(id); close(); inputRef.current?.focus(); };

  const createOrSelectExact = async () => {
    if (!trimmed || creating) return;
    if (exact) { choose(exact.id); return; }
    setCreating(true); setError("");
    try {
      const created = await onCreate(trimmed, website.trim());
      onChange(created.id);
      close();
      inputRef.current?.focus();
    } catch (e) {
      setError(errorMessage(e)); // name, website and form data are preserved
      inputRef.current?.focus();
    } finally {
      setCreating(false);
    }
  };

  const activateRow = (index: number) => {
    if (showNone && index === 0) choose("");
    else {
      const option = filtered[index - (showNone ? 1 : 0)];
      if (option) choose(option.id);
    }
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault(); // never submit the contact form from a picker
      if (highlight >= 0) activateRow(highlight);
      else void createOrSelectExact();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setOpen(true);
      if (rowCount === 0) return;
      const delta = e.key === "ArrowDown" ? 1 : -1;
      setHighlight(h => {
        const next = h + delta;
        return next < -1 ? rowCount - 1 : next >= rowCount ? -1 : next;
      });
    } else if (e.key === "Escape") {
      close();
    }
  };

  const rowButton = (index: number, content: React.ReactNode, isSelected: boolean) => (
    <button type="button" tabIndex={-1}
      ref={el => { rowRefs.current[index] = el; }}
      onMouseEnter={() => setHighlight(index)}
      onClick={() => activateRow(index)}
      className={`w-full flex items-center gap-2 px-3 py-2 text-sm text-left ${
        highlight === index ? "bg-[#E3FAF5]" : "bg-white"}`}>
      <span className="flex-1 min-w-0 truncate">{content}</span>
      {isSelected && <Check size={15} className="text-[#007A38] shrink-0" aria-hidden />}
    </button>
  );

  return (
    <div onBlur={e => { if (!creating && !e.currentTarget.contains(e.relatedTarget as Node)) close(); }}>
      <span id={`${uid}-label`} className="block text-[13px] font-medium mb-1.5">{label}</span>
      <div className="relative">
        <input
          ref={inputRef}
          className="input pr-14"
          role="combobox"
          aria-labelledby={`${uid}-label`}
          aria-expanded={open}
          aria-controls={listboxId}
          aria-activedescendant={highlight >= 0 ? `${uid}-row-${highlight}` : undefined}
          aria-autocomplete="list"
          autoComplete="off"
          maxLength={240}
          disabled={loading}
          placeholder={loading ? "Loading companies…" : "Search or create a company…"}
          value={query ?? selected?.name ?? selectedName ?? ""}
          onChange={e => { setQuery(e.target.value); setOpen(true); setError(""); }}
          onFocus={() => setOpen(true)}
          onKeyDown={onKeyDown}
        />
        {selectedId && query === null && !loading && (
          <button type="button" aria-label="Clear company"
            className="absolute right-8 top-2.5 p-0.5 rounded-full text-[#777] hover:bg-[#F0F2F1]"
            onClick={() => { onChange(""); setQuery(""); setOpen(true); inputRef.current?.focus(); }}>
            <X size={15} />
          </button>
        )}
        {creating
          ? <Loader2 size={16} className="absolute right-3 top-3 animate-spin text-[#777]" aria-hidden />
          : <ChevronDown size={16} className="absolute right-3 top-3 text-[#777] pointer-events-none" aria-hidden />}
      </div>
      {open && !loading && (
        <div className="mt-1.5 border border-[#E5E7EB] rounded-xl bg-white overflow-hidden">
          <ul id={listboxId} role="listbox" aria-labelledby={`${uid}-label`}
            className="max-h-52 overflow-y-auto py-1">
            {showNone && (
              <li role="option" id={`${uid}-row-0`} aria-selected={!selectedId}>
                {rowButton(0, <span className="text-[#555]">No company</span>, !selectedId)}
              </li>
            )}
            {filtered.map((o, i) => {
              const index = i + (showNone ? 1 : 0);
              return (
                <li key={o.id} role="option" id={`${uid}-row-${index}`} aria-selected={o.id === selectedId}>
                  {rowButton(index,
                    <>{o.name}{o.sublabel && <span className="text-[#777]"> · {o.sublabel}</span>}</>,
                    o.id === selectedId)}
                </li>
              );
            })}
            {!filtered.length && !canCreate && (
              <li className="px-3 py-2 text-sm text-[#777]">
                {options.length ? "No companies match." : "No companies yet — type a name above to create the first one."}
              </li>
            )}
          </ul>
          {canCreate && (
            <div className="border-t border-[#E5E7EB] p-3 bg-[#E3FAF5]">
              <div className="text-[13px] font-medium mb-2 truncate">Create company “{trimmed}”</div>
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  className="input flex-1"
                  aria-label="Company website or domain (optional)"
                  placeholder="Website / domain (optional)"
                  autoComplete="off"
                  maxLength={300}
                  disabled={creating}
                  value={website}
                  onChange={e => setWebsite(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === "Enter") { e.preventDefault(); void createOrSelectExact(); }
                    if (e.key === "Escape") close();
                  }}
                />
                <button type="button" disabled={creating}
                  onClick={() => void createOrSelectExact()}
                  className="btn-primary text-sm flex items-center justify-center gap-1 shrink-0">
                  {creating ? <Loader2 size={15} className="animate-spin" aria-hidden />
                    : <Plus size={15} aria-hidden />}
                  {creating ? "Creating…" : "Create company"}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
      {!!loadError && (
        <p className="text-xs text-[#B91C1C] mt-1.5" role="alert">
          Could not load companies: {errorMessage(loadError)}{" "}
          {onRetry && <button type="button" className="font-semibold underline" onClick={onRetry}>Retry</button>}
        </p>
      )}
      {error && <p className="text-xs text-[#B91C1C] mt-1.5" role="alert">{error}</p>}
    </div>
  );
}
