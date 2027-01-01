import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlignCenter, AlignLeft, AlignRight, Bold, ChevronDown, ChevronUp, Code,
  Copy, GripVertical, Italic, Link2, List, ListOrdered, Lock, Monitor,
  Moon, Plus, Redo2, Save, Smartphone, Strikethrough, Trash2, Underline,
  Undo2, Upload, X,
} from "lucide-react";
import { api } from "../lib/api";
import { errText, useAvailableIdentities } from "../lib/email";
import {
  EMAIL_FONTS, LIFECYCLES, buildUtmUrl, cloneDesign, darkPreviewHtml,
  defaultStyle, ensureFooter, makeBlock, makeSection, moveItem, parseDesign,
  reId, subjectWarnings, variableToken,
  type BlockStyle, type BlockType, type DesignItem, type EmailBlock,
  type EmailDesign, type EmailSection,
} from "../lib/emailDesign";

/* Shared email block editor (campaigns / sequences / templates / automation
   custom email; lite mode for inbox footer + signature). The design JSON is
   the source of truth; the backend compiles it to table HTML + plain text
   (debounced) and re-compiles on save, so preview == sent mail. Rich text
   is a contentEditable surface — output is allowlist-sanitized server-side
   on compile/save, and preview HTML only renders in a sandboxed iframe. */

export type EditorValue = {
  design: EmailDesign; designJson: string;
  bodyHtml: string; bodyText: string; preheader: string;
};
type CompileResult = {
  design: EmailDesign; design_json: string; html: string; text: string;
  preheader: string; html_size_kb: number;
  warnings: { level: string; code: string; message: string }[];
  links: { url: string; status: string }[];
};
type BrandKit = {
  logo_url: string | null; logo_alt: string | null; primary_color: string;
  secondary_color: string; background_color: string; text_color: string;
  link_color: string; font_family: string; button_background: string;
  button_color: string; button_radius: number; can_edit: boolean;
};
type Media = { id: string; filename: string; url: string; alt_text: string;
  width: number | null; height: number | null; size_bytes: number };
type SavedBlock = { id: string; name: string; block: DesignItem; can_delete: boolean };
type Starter = { key: string; name: string; subject: string; design: EmailDesign };

const VARIABLES = ["first_name", "last_name", "full_name", "email", "company",
  "business_name", "sender_name", "sender_email", "city", "country",
  "job_title", "lifecycle_stage"];
const PALETTE: { type: BlockType | "section1" | "section2" | "section3"; label: string }[] = [
  { type: "section1", label: "Section · 1 col" },
  { type: "section2", label: "Section · 2 col" },
  { type: "section3", label: "Section · 3 col" },
  { type: "heading", label: "Heading" }, { type: "text", label: "Text" },
  { type: "image", label: "Image" }, { type: "button", label: "Button" },
  { type: "divider", label: "Divider" }, { type: "spacer", label: "Spacer" },
  { type: "social", label: "Social links" }, { type: "product", label: "Product / deal card" },
  { type: "html", label: "HTML block" },
];

const label = "block text-xs font-semibold text-[#555] mb-1";
const smallBtn = "px-2 py-1 rounded-lg border border-[#E5E7EB] bg-white text-xs font-semibold hover:bg-[#F7FAF8] disabled:opacity-50";
const iconBtn = "p-1.5 rounded-lg hover:bg-[#F0F2F1] disabled:opacity-40";

function Modal({ title, onClose, children }: { title: string; onClose: () => void;
  children: React.ReactNode }) {
  return <div className="fixed inset-0 z-40 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-2xl max-h-[90dvh] overflow-y-auto p-5">
      <div className="flex items-center justify-between mb-3">
        <h3 className="font-semibold">{title}</h3>
        <button type="button" onClick={onClose} aria-label="Close"
          className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={18} /></button>
      </div>{children}
    </div></div>;
}

export function EmailBlockEditor({ businessId, initialDesignJson, initialHtml,
  lite = false, subject, onSubjectChange, onChange, entityType, entityId,
  draftKey, onAutosave, purpose = "campaign" }: {
  businessId: string;
  initialDesignJson?: string | null;
  initialHtml?: string;
  lite?: boolean;
  subject?: string;
  onSubjectChange?: (subject: string) => void;
  onChange: (value: EditorValue) => void;
  entityType?: string; entityId?: string | null;
  draftKey?: string;
  onAutosave?: (value: EditorValue) => Promise<void> | void;
  purpose?: "campaign" | "reply" | "general";
}) {
  const qc = useQueryClient();
  const [design, setDesignState] = useState<EmailDesign>(() => {
    if (draftKey) {
      try {
        const saved = localStorage.getItem(`email-draft:${draftKey}`);
        if (saved && !initialDesignJson) return parseDesign(saved, "", lite);
      } catch { /* ignore */ }
    }
    return ensureFooter(parseDesign(initialDesignJson, initialHtml ?? "", lite));
  });
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<"edit" | "preview" | "checks" | "raw">("edit");
  const [previewMode, setPreviewMode] = useState<"desktop" | "mobile" | "dark">("desktop");
  const [compiled, setCompiled] = useState<CompileResult | null>(null);
  const [compileError, setCompileError] = useState("");
  const [autosaveState, setAutosaveState] = useState("");
  const [modal, setModal] = useState<null | "media" | "brand" | "saved" | "starters" | "versions" | "import">(null);
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const history = useRef<{ past: string[]; future: string[] }>({ past: [], future: [] });
  const [, forceHistory] = useState(0);
  const lastValue = useRef<EditorValue | null>(null);
  const richRef = useRef<HTMLDivElement | null>(null);

  const brand = useQuery({
    queryKey: ["email-brand-kit", businessId],
    queryFn: () => api.get<BrandKit>(`/api/v1/businesses/${businessId}/email/brand-kit`),
    enabled: Boolean(businessId), retry: false,
  });

  const setDesign = useCallback((next: EmailDesign, record = true) => {
    setDesignState(prev => {
      if (record) {
        history.current.past = [...history.current.past.slice(-49), JSON.stringify(prev)];
        history.current.future = [];
        forceHistory(n => n + 1);
      }
      return ensureFooter(next);
    });
  }, []);
  const undo = () => {
    const prev = history.current.past.pop();
    if (!prev) return;
    history.current.future.push(JSON.stringify(design));
    setDesignState(parseDesign(prev, "", lite));
    forceHistory(n => n + 1);
  };
  const redo = () => {
    const next = history.current.future.pop();
    if (!next) return;
    history.current.past.push(JSON.stringify(design));
    setDesignState(parseDesign(next, "", lite));
    forceHistory(n => n + 1);
  };

  /* Debounced server compile -> parent value + preview/checks. */
  useEffect(() => {
    const timer = setTimeout(async () => {
      try {
        const result = await api.post<CompileResult>(
          `/api/v1/businesses/${businessId}/email/design/compile`,
          { design, subject: subject ?? "", lite });
        setCompiled(result); setCompileError("");
        const value: EditorValue = { design: result.design,
          designJson: result.design_json, bodyHtml: result.html,
          bodyText: result.text, preheader: result.preheader };
        lastValue.current = value;
        onChange(value);
        if (draftKey) {
          try { localStorage.setItem(`email-draft:${draftKey}`, result.design_json); }
          catch { /* ignore */ }
        }
      } catch (e) {
        setCompileError(errText(e, "Could not compile this design"));
      }
    }, 450);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [design, businessId, lite]);

  /* Autosave draft (existing entities only; parent decides persistence). */
  useEffect(() => {
    if (!onAutosave || !compiled) return;
    const timer = setTimeout(async () => {
      if (!lastValue.current) return;
      setAutosaveState("Autosaving…");
      try {
        await onAutosave(lastValue.current);
        setAutosaveState(`Autosaved ${new Date().toLocaleTimeString()}`);
      } catch { setAutosaveState("Autosave failed — use Save"); }
    }, 3500);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [compiled]);

  const updateItem = (id: string, next: DesignItem) =>
    setDesign({ ...design, blocks: design.blocks.map(b => b.id === id ? next : b) });
  const updateBlock = (block: EmailBlock) => {
    const blocks = design.blocks.map(item => {
      if (item.id === block.id) return block;
      if (item.type === "section")
        return { ...item, cols: item.cols.map(col =>
          col.map(b => b.id === block.id ? block : b)) };
      return item;
    });
    setDesign({ ...design, blocks });
  };
  const findBlock = (id: string | null): EmailBlock | null => {
    if (!id) return null;
    for (const item of design.blocks) {
      if (item.id === id && item.type !== "section") return item;
      if (item.type === "section") {
        const found = item.cols.flat().find(b => b.id === id);
        if (found) return found;
      }
    }
    return null;
  };
  const findItem = (id: string | null): DesignItem | null =>
    design.blocks.find(b => b.id === id) ?? null;
  const selectedBlock = findBlock(selected);
  const selectedItem = findItem(selected);

  const addFromPalette = (type: typeof PALETTE[number]["type"]) => {
    const item: DesignItem = type.startsWith("section")
      ? makeSection(Number(type.slice(-1)))
      : makeBlock(type as BlockType, brand.data);
    const footerIndex = design.blocks.findIndex(b => b.type === "footer");
    const blocks = [...design.blocks];
    blocks.splice(footerIndex >= 0 ? footerIndex : blocks.length, 0, item);
    setDesign({ ...design, blocks });
    setSelected(item.type === "section" ? item.cols[0][0]?.id ?? item.id : item.id);
  };

  const insertVariable = (token: string) => {
    const el = richRef.current;
    if (el && document.activeElement === el) {
      document.execCommand("insertText", false, token);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    } else if (onSubjectChange && subject !== undefined) {
      onSubjectChange(subject + token);
    }
  };

  const warnings = compiled?.warnings ?? [];
  const subjectWarn = subject !== undefined ? subjectWarnings(subject) : [];

  return <div className="@container border border-[#E5E7EB] rounded-2xl bg-white overflow-hidden"
    aria-label={lite ? "Email editor (lite)" : "Email block editor"}>
    {/* Toolbar */}
    <div className="flex flex-wrap items-center gap-1.5 px-3 py-2 bg-[#F7F7F7] border-b border-[#E5E7EB]">
      <div className="flex gap-1" role="tablist" aria-label="Editor view">
        {(["edit", "preview", "checks"] as const).map(t =>
          <button key={t} type="button" role="tab" aria-selected={tab === t}
            onClick={() => setTab(t)}
            className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${tab === t ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
            {t}{t === "checks" && warnings.length ? ` (${warnings.length})` : ""}</button>)}
        <button type="button" aria-pressed={design.mode === "raw"}
          onClick={() => setDesign({ ...design,
            mode: design.mode === "raw" ? "blocks" : "raw" })}
          className={`px-2.5 py-1 rounded-full text-xs font-semibold inline-flex items-center gap-1 ${design.mode === "raw" ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
          <Code size={12} />Raw HTML</button>
      </div>
      <span className="flex-1" />
      <button type="button" className={iconBtn} aria-label="Undo" onClick={undo}
        disabled={!history.current.past.length}><Undo2 size={15} /></button>
      <button type="button" className={iconBtn} aria-label="Redo" onClick={redo}
        disabled={!history.current.future.length}><Redo2 size={15} /></button>
      {!lite && <>
        <button type="button" className={smallBtn} onClick={() => setModal("starters")}>Starters</button>
        <button type="button" className={smallBtn} onClick={() => setModal("brand")}>Brand kit</button>
        <button type="button" className={smallBtn} onClick={() => setModal("saved")}>Saved blocks</button>
        <button type="button" className={smallBtn} onClick={() => setModal("import")}>Import HTML</button>
      </>}
      <button type="button" className={smallBtn} onClick={() => setModal("media")}>Media</button>
      {entityType && entityId &&
        <button type="button" className={smallBtn} onClick={() => setModal("versions")}>History</button>}
      {autosaveState && <span className="text-xs text-[#777]" role="status">{autosaveState}</span>}
    </div>

    {subject !== undefined && onSubjectChange && <div className="px-3 pt-3">
      <span className={label}>Subject</span>
      <input className="input" value={subject} maxLength={500}
        onChange={e => onSubjectChange(e.target.value)}
        placeholder="Assalamu alaikum {{first_name|there}}" aria-label="Subject" />
      <div className="flex flex-wrap gap-x-3 mt-1">
        <span className="text-xs text-[#777]">{subject.length}/60 characters</span>
        {subjectWarn.map(w => <span key={w} className="text-xs text-[#92400E]">{w}</span>)}
      </div>
    </div>}

    <VariablePicker onInsert={insertVariable} />

    {compileError && <p className="mx-3 mt-2 text-sm text-[#B91C1C]" role="alert">
      {compileError}</p>}

    {tab === "preview" && <PreviewPane compiled={compiled} mode={previewMode}
      setMode={setPreviewMode} businessId={businessId} subject={subject ?? ""}
      purpose={purpose} lite={lite} />}
    {tab === "checks" && <ChecksPane compiled={compiled} />}

    {tab === "edit" && (design.mode === "raw"
      ? <div className="p-3">
          <span className={label}>Raw HTML (sanitized on compile/save; variables still work)</span>
          <textarea className="input !h-64 py-2 font-mono text-[13px]"
            value={design.raw_html} aria-label="Raw HTML"
            onChange={e => setDesign({ ...design, raw_html: e.target.value }, false)}
            onBlur={() => setDesign({ ...design })} />
          <p className="text-xs text-[#777] mt-1">Switch Raw HTML off to return to blocks —
            raw content is kept separately and does not overwrite your blocks.</p>
        </div>
      : <div className="grid @min-[760px]:grid-cols-[minmax(0,1fr)_300px]">
          <div className="p-3 space-y-2 min-w-0"
            style={{ background: design.settings.background }}>
            <div className="mx-auto space-y-2" style={{
              maxWidth: design.settings.content_width,
              background: design.settings.content_background,
              borderRadius: 16, padding: 8 }}>
              {design.blocks.map((item, index) =>
                <CanvasItem key={item.id} item={item} design={design}
                  selected={selected} onSelect={setSelected}
                  onUpdateItem={next => updateItem(item.id, next)}
                  onUpdateBlock={updateBlock}
                  richRef={richRef}
                  dragProps={{
                    draggable: item.type !== "footer",
                    onDragStart: () => setDragIndex(index),
                    onDragOver: (e: React.DragEvent) => e.preventDefault(),
                    onDrop: () => {
                      if (dragIndex !== null && item.type !== "footer")
                        setDesign({ ...design,
                          blocks: moveItem(design.blocks, dragIndex, index) });
                      setDragIndex(null);
                    },
                  }}
                  controls={<ItemControls item={item} index={index}
                    total={design.blocks.length}
                    onMove={dir => setDesign({ ...design,
                      blocks: moveItem(design.blocks, index, index + dir) })}
                    onDuplicate={() => {
                      const copy = reId(item);
                      const blocks = [...design.blocks];
                      blocks.splice(index + 1, 0, copy);
                      setDesign({ ...design, blocks });
                    }}
                    onDelete={() => setDesign({ ...design,
                      blocks: design.blocks.filter(b => b.id !== item.id) })}
                    onSave={async () => {
                      const name = prompt("Name this saved block");
                      if (!name) return;
                      await api.post(`/api/v1/businesses/${businessId}/email/saved-blocks`,
                        { name, block: item });
                      qc.invalidateQueries({ queryKey: ["email-saved-blocks", businessId] });
                    }} />} />)}
            </div>
            <div className="flex flex-wrap gap-1.5 justify-center pt-1"
              aria-label="Add block">
              {PALETTE.filter(p => !lite || !p.type.startsWith("section")
                  || p.type === "section1").map(p =>
                <button key={p.type} type="button" className={smallBtn}
                  onClick={() => addFromPalette(p.type)}>
                  <Plus size={12} className="inline" /> {p.label}</button>)}
            </div>
          </div>
          <aside className="border-t @min-[760px]:border-t-0 @min-[760px]:border-l border-[#E5E7EB] p-3 space-y-4 @min-[760px]:max-h-[720px] @min-[760px]:overflow-y-auto min-w-0"
            aria-label="Block settings">
            <SettingsPanel design={design} setDesign={setDesign} lite={lite} />
            {selectedItem && selectedItem.type === "section" &&
              <SectionSettings section={selectedItem} brand={brand.data}
                onChange={next => updateItem(selectedItem.id, next)}
                onSelectBlock={setSelected} />}
            {selectedBlock &&
              <BlockSettings key={selectedBlock.id} block={selectedBlock}
                businessId={businessId} brand={brand.data}
                onChange={updateBlock}
                onOpenMedia={() => setModal("media")} />}
            {!selectedBlock && !selectedItem &&
              <p className="text-sm text-[#777]">Select a block to edit its
                content, style and display condition.</p>}
          </aside>
        </div>)}

    {modal === "media" && <MediaModal businessId={businessId}
      onClose={() => setModal(null)}
      onPick={media => {
        if (selectedBlock?.type === "image") {
          updateBlock({ ...selectedBlock, props: { ...selectedBlock.props,
            src: media.url, alt: media.alt_text, media_id: media.id } });
        } else {
          const block = makeBlock("image", brand.data);
          block.props = { src: media.url, alt: media.alt_text, href: "",
            width: 0, media_id: media.id };
          const footerIndex = design.blocks.findIndex(b => b.type === "footer");
          const blocks = [...design.blocks];
          blocks.splice(footerIndex >= 0 ? footerIndex : blocks.length, 0, block);
          setDesign({ ...design, blocks });
          setSelected(block.id);
        }
        setModal(null);
      }} />}
    {modal === "brand" && brand.data && <BrandModal businessId={businessId}
      brand={brand.data} onClose={() => setModal(null)}
      onApply={kit => {
        setDesign({ ...design, settings: { ...design.settings,
          background: kit.background_color, text_color: kit.text_color,
          link_color: kit.link_color, font_family: kit.font_family } });
        setModal(null);
      }}
      onInsertLogo={kit => {
        if (!kit.logo_url) return;
        const block = makeBlock("image", kit);
        block.props = { src: kit.logo_url, alt: kit.logo_alt || "Logo",
          href: "", width: 180, media_id: "" };
        block.style = defaultStyle({ align: "center", padding: 16 });
        setDesign({ ...design, blocks: [block, ...design.blocks] });
        setModal(null);
      }} />}
    {modal === "saved" && <SavedBlocksModal businessId={businessId}
      onClose={() => setModal(null)}
      onInsert={item => {
        const copy = reId(item);
        const footerIndex = design.blocks.findIndex(b => b.type === "footer");
        const blocks = [...design.blocks];
        blocks.splice(footerIndex >= 0 ? footerIndex : blocks.length, 0, copy);
        setDesign({ ...design, blocks });
        setModal(null);
      }} />}
    {modal === "starters" && <StartersModal businessId={businessId}
      onClose={() => setModal(null)}
      onApply={starter => {
        if (!confirm(`Replace the current design with "${starter.name}"?`)) return;
        setDesign(parseDesign(JSON.stringify(starter.design), "", lite));
        if (onSubjectChange && starter.subject) onSubjectChange(starter.subject);
        setModal(null);
      }} />}
    {modal === "import" && <ImportModal onClose={() => setModal(null)}
      onImport={htmlValue => {
        const block = makeBlock("html", brand.data);
        block.props = { html: htmlValue };
        block.style = defaultStyle({ padding: 0 });
        const footerIndex = design.blocks.findIndex(b => b.type === "footer");
        const blocks = [...design.blocks];
        blocks.splice(footerIndex >= 0 ? footerIndex : blocks.length, 0, block);
        setDesign({ ...design, blocks });
        setSelected(block.id);
        setModal(null);
      }} />}
    {modal === "versions" && entityType && entityId &&
      <VersionsModal businessId={businessId} entityType={entityType}
        entityId={entityId} onClose={() => setModal(null)}
        onRestore={(restored, restoredSubject) => {
          setDesign(restored);
          if (onSubjectChange && restoredSubject) onSubjectChange(restoredSubject);
          setModal(null);
        }} />}
  </div>;
}

function VariablePicker({ onInsert }: { onInsert: (token: string) => void }) {
  const [fallback, setFallback] = useState("");
  const [open, setOpen] = useState(false);
  return <div className="px-3 pt-2">
    <button type="button" className={smallBtn} aria-expanded={open}
      onClick={() => setOpen(!open)}>Insert variable…</button>
    {open && <div className="flex flex-wrap items-center gap-1.5 mt-2">
      {VARIABLES.map(v => <button key={v} type="button"
        className="px-2 py-1 rounded-full bg-[#E3FAF5] text-[#007A38] text-xs font-semibold"
        onClick={() => onInsert(variableToken(v, fallback))}>{`{{${v}}}`}</button>)}
      <input className="input !w-40 !h-8" placeholder="Fallback (e.g. there)"
        value={fallback} onChange={e => setFallback(e.target.value)}
        aria-label="Variable fallback" />
      <span className="text-xs text-[#777]">Click into text first, or it goes to the subject.
        Fallback is used when the contact has no value.</span>
    </div>}
  </div>;
}

function ItemControls({ item, index, total, onMove, onDuplicate, onDelete, onSave }: {
  item: DesignItem; index: number; total: number;
  onMove: (dir: number) => void; onDuplicate: () => void;
  onDelete: () => void; onSave: () => void;
}) {
  const locked = item.type === "footer";
  return <div className="flex items-center gap-0.5" onClick={e => e.stopPropagation()}>
    <span className="text-[#999] cursor-grab" aria-hidden><GripVertical size={14} /></span>
    <span className="text-[11px] font-semibold text-[#777] capitalize mr-1">
      {item.type === "section" ? `Section ${item.columns} col` : item.type}
      {locked && <Lock size={11} className="inline ml-1" />}</span>
    <button type="button" className={iconBtn} aria-label="Move up" disabled={index === 0}
      onClick={() => onMove(-1)}><ChevronUp size={14} /></button>
    <button type="button" className={iconBtn} aria-label="Move down"
      disabled={index >= total - 1 || locked}
      onClick={() => onMove(1)}><ChevronDown size={14} /></button>
    {!locked && <>
      <button type="button" className={iconBtn} aria-label="Duplicate"
        onClick={onDuplicate}><Copy size={14} /></button>
      <button type="button" className={iconBtn} aria-label="Save as reusable block"
        onClick={onSave}><Save size={14} /></button>
      <button type="button" className={`${iconBtn} text-[#B91C1C]`} aria-label="Delete"
        onClick={onDelete}><Trash2 size={14} /></button>
    </>}
    {locked && <span className="text-[11px] text-[#999]">locked — unsubscribe footer</span>}
  </div>;
}

function CanvasItem({ item, design, selected, onSelect, onUpdateItem,
  onUpdateBlock, controls, dragProps, richRef }: {
  item: DesignItem; design: EmailDesign; selected: string | null;
  onSelect: (id: string) => void; onUpdateItem: (item: DesignItem) => void;
  onUpdateBlock: (block: EmailBlock) => void; controls: React.ReactNode;
  dragProps: Record<string, unknown>;
  richRef: React.MutableRefObject<HTMLDivElement | null>;
}) {
  const isSelected = selected === item.id
    || (item.type === "section" && item.cols.flat().some(b => b.id === selected));
  return <div {...dragProps}
    className={`rounded-xl border ${isSelected ? "border-[#00B14F]" : "border-transparent hover:border-[#E5E7EB]"}`}
    onClick={() => onSelect(item.id)}>
    <div className="flex justify-between px-1 pt-1">{controls}
      {item.condition && <span className="text-[11px] text-[#92400E]">
        only if {item.condition.negate ? "not " : ""}{item.condition.kind}: {item.condition.value}</span>}
    </div>
    {item.type === "section"
      ? <div className="grid gap-2" style={{
          gridTemplateColumns: `repeat(${item.columns}, minmax(0,1fr))`,
          padding: item.style.padding, background: item.style.background || undefined,
          borderRadius: item.style.radius,
          border: item.style.border_width
            ? `${item.style.border_width}px solid ${item.style.border_color}` : undefined }}>
          {item.cols.map((col, ci) =>
            <div key={ci} className="space-y-2 min-w-0">
              {col.map(block =>
                <CanvasBlock key={block.id} block={block} design={design}
                  selected={selected === block.id} onSelect={onSelect}
                  onUpdate={onUpdateBlock} richRef={richRef} />)}
              {col.length === 0 && <p className="text-xs text-[#999] p-2">Empty column</p>}
            </div>)}
        </div>
      : <CanvasBlock block={item} design={design} selected={selected === item.id}
          onSelect={onSelect} onUpdate={onUpdateBlock} richRef={richRef} />}
  </div>;
}

function CanvasBlock({ block, design, selected, onSelect, onUpdate, richRef }: {
  block: EmailBlock; design: EmailDesign; selected: boolean;
  onSelect: (id: string) => void; onUpdate: (block: EmailBlock) => void;
  richRef: React.MutableRefObject<HTMLDivElement | null>;
}) {
  const p = block.props;
  const st = block.style;
  const wrap: React.CSSProperties = {
    padding: st.padding, textAlign: st.align,
    background: st.background || undefined, borderRadius: st.radius,
    border: st.border_width ? `${st.border_width}px solid ${st.border_color}` : undefined,
    fontFamily: EMAIL_FONTS[design.settings.font_family],
    color: design.settings.text_color,
  };
  const stop = (e: React.MouseEvent) => { e.stopPropagation(); onSelect(block.id); };
  let content: React.ReactNode = null;
  if (block.type === "heading") {
    const level = Number(p.level) || 1;
    const size = Number(p.font_size) || [28, 22, 18][level - 1];
    content = <div style={{ fontSize: size, fontWeight: 700, lineHeight: 1.25,
      color: String(p.color || design.settings.text_color) }}>
      {String(p.text || "Heading")}</div>;
  } else if (block.type === "text") {
    content = selected
      ? <RichText key={block.id} html={String(p.html || "")} richRef={richRef}
          onChange={htmlValue => onUpdate({ ...block, props: { ...p, html: htmlValue } })} />
      : <div className="text-[15px] leading-relaxed [&_a]:underline"
          style={{ color: design.settings.text_color }}
          dangerouslySetInnerHTML={{ __html: String(p.html || "") }} />;
  } else if (block.type === "image") {
    content = p.src
      ? <img src={String(p.src)} alt={String(p.alt || "")}
          style={{ maxWidth: Number(p.width) || "100%", width: "100%",
            borderRadius: st.radius, display: "inline-block" }} />
      : <div className="border border-dashed border-[#CCC] rounded-xl p-6 text-sm text-[#777]">
          Image — pick from the media library or paste a URL in settings (alt text required)</div>;
  } else if (block.type === "button") {
    content = <span style={{ display: "inline-block", padding: "12px 26px",
      background: String(p.background || "#007A38"), color: String(p.color || "#fff"),
      borderRadius: Number(p.radius) || 8, fontWeight: 700,
      fontSize: Number(p.font_size) || 16 }}>{String(p.label || "Button")}</span>;
  } else if (block.type === "divider") {
    content = <hr style={{ border: 0,
      borderTop: `${Number(p.thickness) || 1}px solid ${String(p.color || "#E5E7EB")}` }} />;
  } else if (block.type === "spacer") {
    content = <div style={{ height: Number(p.height) || 24 }}
      className="bg-[#F7F7F7] rounded text-[10px] text-[#999] grid place-items-center">
      {Number(p.height) || 24}px</div>;
  } else if (block.type === "social") {
    const links = (p.links as { network: string; url: string }[]) || [];
    content = <div className="space-x-3">{links.map((l, i) =>
      <span key={i} className="font-semibold text-sm"
        style={{ color: String(p.color || "#2E2E2E") }}>{l.network}</span>)}</div>;
  } else if (block.type === "product") {
    content = <div>
      {Boolean(p.image_url) && <img src={String(p.image_url)}
        alt={String(p.image_alt || p.title || "")}
        className="w-full rounded-xl" />}
      <div className="font-bold text-lg mt-2">{String(p.title || "Product title")}</div>
      <p className="text-sm">{String(p.description || "")}</p>
      <p className="font-bold" style={{ color: design.settings.link_color }}>
        {String(p.price || "")}</p>
      {Boolean(p.button_label) && <span className="inline-block mt-2 px-5 py-2.5 rounded-lg bg-[#007A38] text-white font-bold text-sm">
        {String(p.button_label)}</span>}
    </div>;
  } else if (block.type === "html") {
    content = <div className="[&_a]:underline"
      dangerouslySetInnerHTML={{ __html: String(p.html || "") }} />;
  } else if (block.type === "footer") {
    content = <p className="text-xs text-[#777]">
      {String(p.text || "You are receiving this email because you subscribed or contacted us.")}
      {p.address ? <><br />{String(p.address)}</> : null}
      <br />Unsubscribe link is added automatically when sending.</p>;
  }
  return <div onClick={stop} style={wrap}
    className={`rounded-lg ${selected ? "outline outline-2 outline-[#00B14F]" : ""}`}
    aria-label={`${block.type} block`}>
    {block.condition && <p className="text-[11px] text-[#92400E] mb-1">
      Conditional: {block.condition.negate ? "not " : ""}{block.condition.kind} = {block.condition.value}</p>}
    {content}
  </div>;
}

/* Rich text: contentEditable + execCommand toolbar (no heavy dependency).
   Output HTML is sanitized server-side on compile/save. */
function RichText({ html: initial, onChange, richRef }: {
  html: string; onChange: (html: string) => void;
  richRef: React.MutableRefObject<HTMLDivElement | null>;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [linkUrl, setLinkUrl] = useState("");
  const [showLink, setShowLink] = useState(false);
  useEffect(() => {
    if (ref.current && ref.current.innerHTML !== initial)
      ref.current.innerHTML = initial;
    richRef.current = ref.current;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const exec = (command: string, value?: string) => {
    ref.current?.focus();
    document.execCommand(command, false, value);
    if (ref.current) onChange(ref.current.innerHTML);
  };
  const btn = "p-1.5 rounded hover:bg-[#F0F2F1]";
  return <div onClick={e => e.stopPropagation()}>
    <div className="flex flex-wrap items-center gap-0.5 border border-[#E5E7EB] rounded-t-xl bg-[#F7F7F7] px-1 py-0.5"
      role="toolbar" aria-label="Text formatting">
      <select className="text-xs border border-[#E5E7EB] rounded-lg h-7 bg-white"
        aria-label="Font" defaultValue=""
        onChange={e => { if (e.target.value) exec("fontName", EMAIL_FONTS[e.target.value]); }}>
        <option value="">Font</option>
        {Object.keys(EMAIL_FONTS).map(f =>
          <option key={f} value={f}>{f[0].toUpperCase() + f.slice(1)}</option>)}
      </select>
      <select className="text-xs border border-[#E5E7EB] rounded-lg h-7 bg-white"
        aria-label="Size" defaultValue=""
        onChange={e => { if (e.target.value) exec("fontSize", e.target.value); }}>
        <option value="">Size</option>
        {[["2", "13px"], ["3", "16px"], ["4", "18px"], ["5", "24px"], ["6", "32px"]]
          .map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
      <select className="text-xs border border-[#E5E7EB] rounded-lg h-7 bg-white"
        aria-label="Block type" defaultValue=""
        onChange={e => { if (e.target.value) exec("formatBlock", e.target.value); }}>
        <option value="">Style</option>
        <option value="h1">Heading 1</option><option value="h2">Heading 2</option>
        <option value="h3">Heading 3</option><option value="p">Paragraph</option>
        <option value="blockquote">Quote</option>
      </select>
      <button type="button" className={btn} aria-label="Bold" onClick={() => exec("bold")}><Bold size={14} /></button>
      <button type="button" className={btn} aria-label="Italic" onClick={() => exec("italic")}><Italic size={14} /></button>
      <button type="button" className={btn} aria-label="Underline" onClick={() => exec("underline")}><Underline size={14} /></button>
      <button type="button" className={btn} aria-label="Strikethrough" onClick={() => exec("strikeThrough")}><Strikethrough size={14} /></button>
      <label className="text-xs flex items-center gap-0.5" title="Text color">
        A<input type="color" className="w-6 h-6" aria-label="Text color"
          onChange={e => exec("foreColor", e.target.value)} /></label>
      <label className="text-xs flex items-center gap-0.5" title="Highlight">
        ▦<input type="color" className="w-6 h-6" aria-label="Highlight color"
          onChange={e => exec("hiliteColor", e.target.value)} /></label>
      <button type="button" className={btn} aria-label="Bullet list" onClick={() => exec("insertUnorderedList")}><List size={14} /></button>
      <button type="button" className={btn} aria-label="Numbered list" onClick={() => exec("insertOrderedList")}><ListOrdered size={14} /></button>
      <button type="button" className={btn} aria-label="Align left" onClick={() => exec("justifyLeft")}><AlignLeft size={14} /></button>
      <button type="button" className={btn} aria-label="Align center" onClick={() => exec("justifyCenter")}><AlignCenter size={14} /></button>
      <button type="button" className={btn} aria-label="Align right" onClick={() => exec("justifyRight")}><AlignRight size={14} /></button>
      <select className="text-xs border border-[#E5E7EB] rounded-lg h-7 bg-white"
        aria-label="Line height" defaultValue=""
        onChange={e => {
          if (!e.target.value || !ref.current) return;
          const sel = window.getSelection();
          let node = sel?.anchorNode as Node | null;
          while (node && node !== ref.current
              && !(node instanceof HTMLElement && /^(P|DIV|H1|H2|H3|LI|BLOCKQUOTE)$/.test(node.tagName)))
            node = node.parentNode;
          if (node instanceof HTMLElement) node.style.lineHeight = e.target.value;
          onChange(ref.current.innerHTML);
        }}>
        <option value="">Line height</option>
        {["1.2", "1.4", "1.55", "1.8", "2"].map(v =>
          <option key={v} value={v}>{v}</option>)}
      </select>
      <button type="button" className={btn} aria-label="Add link"
        onClick={() => setShowLink(!showLink)}><Link2 size={14} /></button>
      <button type="button" className={`${btn} text-xs font-semibold`}
        onClick={() => exec("removeFormat")}>Clear</button>
      <button type="button" className={btn} aria-label="Undo text edit"
        onClick={() => exec("undo")}><Undo2 size={14} /></button>
      <button type="button" className={btn} aria-label="Redo text edit"
        onClick={() => exec("redo")}><Redo2 size={14} /></button>
    </div>
    {showLink && <UtmLinkForm initial={linkUrl}
      onApply={url => { setLinkUrl(url); exec("createLink", url); setShowLink(false); }} />}
    <div ref={ref} contentEditable suppressContentEditableWarning
      className="border border-t-0 border-[#E5E7EB] rounded-b-xl p-3 min-h-[72px] text-[15px] leading-relaxed outline-none focus:border-[#00B14F] [&_a]:underline"
      aria-label="Rich text"
      onInput={() => { if (ref.current) onChange(ref.current.innerHTML); }}
      onPaste={e => {
        e.preventDefault();
        const text = e.clipboardData.getData("text/plain");
        document.execCommand("insertText", false, text);
      }} />
  </div>;
}

function UtmLinkForm({ initial, onApply }: { initial: string;
  onApply: (url: string) => void }) {
  const [url, setUrl] = useState(initial);
  const [utm, setUtm] = useState({ source: "", medium: "email", campaign: "" });
  const built = useMemo(() => buildUtmUrl(url, utm), [url, utm]);
  return <div className="border border-[#E5E7EB] border-t-0 bg-[#F7FAF8] p-2 space-y-2">
    <input className="input !h-9" placeholder="https://example.com/page" value={url}
      onChange={e => setUrl(e.target.value)} aria-label="Link URL" />
    <div className="grid grid-cols-3 gap-2">
      {(["source", "medium", "campaign"] as const).map(key =>
        <input key={key} className="input !h-9" placeholder={`utm_${key}`}
          value={utm[key]} aria-label={`utm_${key}`}
          onChange={e => setUtm({ ...utm, [key]: e.target.value })} />)}
    </div>
    <p className="text-xs text-[#555] break-all">{built || "Enter a URL"}</p>
    <button type="button" className={smallBtn} disabled={!built}
      onClick={() => onApply(built)}>Apply link</button>
  </div>;
}

/* ---------------- settings panels ---------------- */
function ColorField({ labelText, value, onChange }: { labelText: string;
  value: string; onChange: (v: string) => void }) {
  return <div><span className={label}>{labelText}</span>
    <div className="flex items-center gap-1.5">
      <input type="color" className="w-9 h-9 rounded cursor-pointer"
        value={/^#[0-9a-f]{6}$/i.test(value) ? value : "#ffffff"}
        aria-label={labelText} onChange={e => onChange(e.target.value)} />
      <input className="input !h-9" value={value} placeholder="#RRGGBB or empty"
        aria-label={`${labelText} hex`} onChange={e => onChange(e.target.value)} />
    </div></div>;
}

function StyleFields({ style, onChange }: { style: BlockStyle;
  onChange: (style: BlockStyle) => void }) {
  const set = (patch: Partial<BlockStyle>) => onChange({ ...style, ...patch });
  return <div className="space-y-2">
    <p className="text-xs font-bold uppercase tracking-wide text-[#777]">Style</p>
    <ColorField labelText="Background" value={style.background}
      onChange={v => set({ background: v })} />
    <div className="grid grid-cols-2 gap-2">
      <ColorField labelText="Border color" value={style.border_color}
        onChange={v => set({ border_color: v })} />
      <div><span className={label}>Border width (px)</span>
        <input type="number" min={0} max={12} className="input !h-9"
          value={style.border_width}
          onChange={e => set({ border_width: Number(e.target.value) })} /></div>
      <div><span className={label}>Corner radius (px)</span>
        <input type="number" min={0} max={60} className="input !h-9"
          value={style.radius}
          onChange={e => set({ radius: Number(e.target.value) })} /></div>
      <div><span className={label}>Padding (px)</span>
        <input type="number" min={0} max={80} className="input !h-9"
          value={style.padding}
          onChange={e => set({ padding: Number(e.target.value) })} /></div>
      <div><span className={label}>Width (px, 0 = auto)</span>
        <input type="number" min={0} max={1200} className="input !h-9"
          value={style.width}
          onChange={e => set({ width: Number(e.target.value) })} /></div>
      <div><span className={label}>Alignment</span>
        <div className="flex gap-1" role="group" aria-label="Alignment">
          {(["left", "center", "right"] as const).map(a =>
            <button key={a} type="button" aria-pressed={style.align === a}
              onClick={() => set({ align: a })}
              className={`px-2 py-1.5 rounded-lg text-xs font-semibold capitalize ${style.align === a ? "bg-[#2E2E2E] text-white" : "border border-[#E5E7EB] bg-white"}`}>
              {a}</button>)}
        </div></div>
    </div>
  </div>;
}

function ConditionFields({ condition, onChange, businessId }: {
  condition: EmailBlock["condition"];
  onChange: (c: EmailBlock["condition"]) => void; businessId?: string }) {
  const tags = useQuery({
    queryKey: ["tags", businessId],
    queryFn: () => api.get<{ id: string; name: string }[]>(
      `/api/v1/businesses/${businessId}/tags`),
    enabled: Boolean(businessId) && condition?.kind === "tag", retry: false,
  });
  return <div className="space-y-2">
    <p className="text-xs font-bold uppercase tracking-wide text-[#777]">
      Show only if…</p>
    <select className="input !h-9" aria-label="Condition kind"
      value={condition?.kind ?? ""}
      onChange={e => onChange(e.target.value
        ? { kind: e.target.value as "tag" | "lifecycle",
            value: condition?.value ?? "", negate: condition?.negate ?? false }
        : null)}>
      <option value="">Always show</option>
      <option value="tag">Contact has tag</option>
      <option value="lifecycle">Lifecycle stage is</option>
    </select>
    {condition?.kind === "tag" && <>
      <input className="input !h-9" placeholder="Tag name" value={condition.value}
        list="condition-tags" aria-label="Tag name"
        onChange={e => onChange({ ...condition, value: e.target.value })} />
      <datalist id="condition-tags">
        {(tags.data ?? []).map(t => <option key={t.id} value={t.name} />)}
      </datalist>
    </>}
    {condition?.kind === "lifecycle" &&
      <select className="input !h-9" value={condition.value}
        aria-label="Lifecycle stage"
        onChange={e => onChange({ ...condition, value: e.target.value })}>
        <option value="">Choose stage…</option>
        {LIFECYCLES.map(l => <option key={l} value={l}>{l}</option>)}
      </select>}
    {condition && <label className="flex items-center gap-2 text-sm">
      <input type="checkbox" checked={condition.negate}
        onChange={e => onChange({ ...condition, negate: e.target.checked })} />
      Invert (show when it does NOT match)</label>}
    <p className="text-xs text-[#777]">Evaluated per recipient at send time.</p>
  </div>;
}

function SettingsPanel({ design, setDesign, lite }: { design: EmailDesign;
  setDesign: (d: EmailDesign) => void; lite: boolean }) {
  const s = design.settings;
  const set = (patch: Partial<EmailDesign["settings"]>) =>
    setDesign({ ...design, settings: { ...s, ...patch } });
  return <div className="space-y-2">
    <p className="text-xs font-bold uppercase tracking-wide text-[#777]">Email settings</p>
    {!lite && <div><span className={label}>Preheader (inbox preview text)</span>
      <input className="input !h-9" value={s.preheader} maxLength={200}
        placeholder="Shown after the subject in the inbox"
        onChange={e => set({ preheader: e.target.value })} />
      <span className="text-xs text-[#777]">{s.preheader.length}/100 recommended</span></div>}
    <div className="grid grid-cols-2 gap-2">
      <ColorField labelText="Page background" value={s.background}
        onChange={v => set({ background: v })} />
      <ColorField labelText="Content background" value={s.content_background}
        onChange={v => set({ content_background: v })} />
      <ColorField labelText="Text color" value={s.text_color}
        onChange={v => set({ text_color: v })} />
      <ColorField labelText="Link color" value={s.link_color}
        onChange={v => set({ link_color: v })} />
    </div>
    <div className="grid grid-cols-2 gap-2">
      <div><span className={label}>Content width (px)</span>
        <input type="number" min={320} max={800} step={20} className="input !h-9"
          value={s.content_width}
          onChange={e => set({ content_width: Number(e.target.value) })} /></div>
      <div><span className={label}>Font (email-safe)</span>
        <select className="input !h-9" value={s.font_family}
          onChange={e => set({ font_family: e.target.value })}>
          {Object.keys(EMAIL_FONTS).map(f =>
            <option key={f} value={f}>{f[0].toUpperCase() + f.slice(1)}</option>)}
        </select></div>
    </div>
  </div>;
}

function SectionSettings({ section, brand, onChange, onSelectBlock }: {
  section: EmailSection; brand?: BrandKit;
  onChange: (s: EmailSection) => void; onSelectBlock: (id: string) => void }) {
  const [addType, setAddType] = useState<BlockType>("text");
  const setColumns = (n: number) => {
    const cols = [...section.cols];
    while (cols.length < n) cols.push([makeBlock("text", brand)]);
    onChange({ ...section, columns: n, cols: cols.slice(0, n) });
  };
  return <div className="space-y-3 border-t border-[#E5E7EB] pt-3">
    <p className="text-xs font-bold uppercase tracking-wide text-[#777]">Section</p>
    <div><span className={label}>Columns</span>
      <div className="flex gap-1" role="group" aria-label="Columns">
        {[1, 2, 3].map(n => <button key={n} type="button"
          aria-pressed={section.columns === n} onClick={() => setColumns(n)}
          className={`px-3 py-1.5 rounded-lg text-xs font-semibold ${section.columns === n ? "bg-[#2E2E2E] text-white" : "border border-[#E5E7EB] bg-white"}`}>
          {n}</button>)}
      </div>
      <p className="text-xs text-[#777] mt-1">Columns stack on mobile.</p></div>
    {section.cols.map((col, ci) =>
      <div key={ci} className="space-y-1">
        <p className="text-xs font-semibold text-[#555]">Column {ci + 1}</p>
        {col.map((block, bi) =>
          <div key={block.id} className="flex items-center gap-1">
            <button type="button" className={`${smallBtn} flex-1 text-left capitalize`}
              onClick={() => onSelectBlock(block.id)}>{block.type}</button>
            <button type="button" className={iconBtn} aria-label="Move block up"
              disabled={bi === 0}
              onClick={() => onChange({ ...section, cols: section.cols.map((c, i) =>
                i === ci ? moveItem(c, bi, bi - 1) : c) })}><ChevronUp size={13} /></button>
            <button type="button" className={iconBtn} aria-label="Move block down"
              disabled={bi >= col.length - 1}
              onClick={() => onChange({ ...section, cols: section.cols.map((c, i) =>
                i === ci ? moveItem(c, bi, bi + 1) : c) })}><ChevronDown size={13} /></button>
            <button type="button" className={iconBtn} aria-label="Duplicate block"
              onClick={() => onChange({ ...section, cols: section.cols.map((c, i) =>
                i === ci ? [...c.slice(0, bi + 1), reId(block), ...c.slice(bi + 1)] : c) })}>
              <Copy size={13} /></button>
            <button type="button" className={`${iconBtn} text-[#B91C1C]`}
              aria-label="Delete block" disabled={block.type === "footer"}
              onClick={() => onChange({ ...section, cols: section.cols.map((c, i) =>
                i === ci ? c.filter(b => b.id !== block.id) : c) })}><Trash2 size={13} /></button>
          </div>)}
        <div className="flex gap-1">
          <select className="input !h-8 flex-1" value={addType} aria-label="Block type to add"
            onChange={e => setAddType(e.target.value as BlockType)}>
            {(["heading", "text", "image", "button", "divider", "spacer",
               "social", "product", "html"] as BlockType[]).map(t =>
              <option key={t} value={t}>{t}</option>)}
          </select>
          <button type="button" className={smallBtn}
            onClick={() => {
              const block = makeBlock(addType, brand);
              onChange({ ...section, cols: section.cols.map((c, i) =>
                i === ci ? [...c, block] : c) });
              onSelectBlock(block.id);
            }}><Plus size={12} className="inline" /> Add</button>
        </div>
      </div>)}
    <StyleFields style={section.style}
      onChange={style => onChange({ ...section, style })} />
    <ConditionFields condition={section.condition}
      onChange={condition => onChange({ ...section, condition })} />
  </div>;
}

function BlockSettings({ block, businessId, brand, onChange, onOpenMedia }: {
  block: EmailBlock; businessId: string; brand?: BrandKit;
  onChange: (b: EmailBlock) => void; onOpenMedia: () => void;
}) {
  const p = block.props;
  const setProp = (key: string, value: unknown) =>
    onChange({ ...block, props: { ...p, [key]: value } });
  const products = useQuery({
    queryKey: ["products", businessId],
    queryFn: () => api.get<{ id: string; name: string; description?: string;
      price_minor: number; currency: string }[]>(
      `/api/v1/businesses/${businessId}/products`),
    enabled: block.type === "product", retry: false,
  });
  const [showUtm, setShowUtm] = useState(false);
  const linkField = (key: string, labelText: string) =>
    <div><span className={label}>{labelText}</span>
      <input className="input !h-9" value={String(p[key] ?? "")}
        placeholder="https://…" onChange={e => setProp(key, e.target.value)} />
      <button type="button" className={`${smallBtn} mt-1`}
        onClick={() => setShowUtm(!showUtm)}>UTM builder</button>
      {showUtm && <UtmLinkForm initial={String(p[key] ?? "")}
        onApply={url => { setProp(key, url); setShowUtm(false); }} />}
    </div>;
  return <div className="space-y-3 border-t border-[#E5E7EB] pt-3">
    <p className="text-xs font-bold uppercase tracking-wide text-[#777]">
      {block.type} block{block.locked ? " (locked)" : ""}</p>
    {block.type === "heading" && <>
      <div><span className={label}>Text</span>
        <input className="input !h-9" value={String(p.text ?? "")}
          onChange={e => setProp("text", e.target.value)} /></div>
      <div className="grid grid-cols-2 gap-2">
        <div><span className={label}>Level</span>
          <select className="input !h-9" value={Number(p.level) || 1}
            onChange={e => setProp("level", Number(e.target.value))}>
            <option value={1}>H1</option><option value={2}>H2</option>
            <option value={3}>H3</option></select></div>
        <div><span className={label}>Size (px, 0 = auto)</span>
          <input type="number" min={0} max={72} className="input !h-9"
            value={Number(p.font_size) || 0}
            onChange={e => setProp("font_size", Number(e.target.value))} /></div>
      </div>
      <ColorField labelText="Heading color" value={String(p.color ?? "")}
        onChange={v => setProp("color", v)} />
    </>}
    {block.type === "text" &&
      <p className="text-sm text-[#555]">Edit the text directly on the canvas —
        the toolbar has fonts, sizes, color, lists, alignment and links.</p>}
    {block.type === "image" && <>
      <button type="button" className={smallBtn} onClick={onOpenMedia}>
        Choose from media library / upload</button>
      <div><span className={label}>…or image URL</span>
        <input className="input !h-9" value={String(p.src ?? "")}
          placeholder="https://…/image.png"
          onChange={e => setProp("src", e.target.value)} /></div>
      <div><span className={label}>Alt text (required)</span>
        <input className="input !h-9" value={String(p.alt ?? "")} required
          placeholder="Describe the image"
          onChange={e => setProp("alt", e.target.value)} />
        {Boolean(p.src) && !String(p.alt ?? "").trim() &&
          <p className="text-xs text-[#B91C1C] mt-1">Alt text is required before saving.</p>}
      </div>
      <div><span className={label}>Width (px, 0 = full)</span>
        <input type="number" min={0} max={1200} className="input !h-9"
          value={Number(p.width) || 0}
          onChange={e => setProp("width", Number(e.target.value))} /></div>
      {linkField("href", "Link when clicked (optional)")}
    </>}
    {block.type === "button" && <>
      <div><span className={label}>Label</span>
        <input className="input !h-9" value={String(p.label ?? "")}
          onChange={e => setProp("label", e.target.value)} /></div>
      {linkField("href", "Link")}
      <div className="grid grid-cols-2 gap-2">
        <ColorField labelText="Button background" value={String(p.background ?? "")}
          onChange={v => setProp("background", v)} />
        <ColorField labelText="Button text" value={String(p.color ?? "")}
          onChange={v => setProp("color", v)} />
        <div><span className={label}>Radius (px)</span>
          <input type="number" min={0} max={40} className="input !h-9"
            value={Number(p.radius) || 0}
            onChange={e => setProp("radius", Number(e.target.value))} /></div>
        <div><span className={label}>Font size (px)</span>
          <input type="number" min={10} max={32} className="input !h-9"
            value={Number(p.font_size) || 16}
            onChange={e => setProp("font_size", Number(e.target.value))} /></div>
      </div>
      {brand && <button type="button" className={smallBtn}
        onClick={() => onChange({ ...block, props: { ...p,
          background: brand.button_background, color: brand.button_color,
          radius: brand.button_radius } })}>Apply brand button</button>}
    </>}
    {block.type === "divider" && <>
      <ColorField labelText="Line color" value={String(p.color ?? "")}
        onChange={v => setProp("color", v)} />
      <div><span className={label}>Thickness (px)</span>
        <input type="number" min={1} max={8} className="input !h-9"
          value={Number(p.thickness) || 1}
          onChange={e => setProp("thickness", Number(e.target.value))} /></div>
    </>}
    {block.type === "spacer" &&
      <div><span className={label}>Height (px)</span>
        <input type="number" min={2} max={200} className="input !h-9"
          value={Number(p.height) || 24}
          onChange={e => setProp("height", Number(e.target.value))} /></div>}
    {block.type === "social" && <>
      {((p.links as { network: string; url: string }[]) || []).map((link, i) =>
        <div key={i} className="flex gap-1">
          <input className="input !h-9 !w-28" value={link.network} aria-label="Network"
            onChange={e => setProp("links", (p.links as typeof link[]).map((l, j) =>
              j === i ? { ...l, network: e.target.value } : l))} />
          <input className="input !h-9 flex-1" value={link.url} aria-label="Profile URL"
            placeholder="https://…"
            onChange={e => setProp("links", (p.links as typeof link[]).map((l, j) =>
              j === i ? { ...l, url: e.target.value } : l))} />
          <button type="button" className={`${iconBtn} text-[#B91C1C]`}
            aria-label="Remove link"
            onClick={() => setProp("links",
              (p.links as typeof link[]).filter((_, j) => j !== i))}>
            <Trash2 size={14} /></button>
        </div>)}
      <button type="button" className={smallBtn}
        onClick={() => setProp("links",
          [...((p.links as unknown[]) || []), { network: "Link", url: "https://" }])}>
        <Plus size={12} className="inline" /> Add link</button>
      <ColorField labelText="Link color" value={String(p.color ?? "")}
        onChange={v => setProp("color", v)} />
    </>}
    {block.type === "product" && <>
      {(products.data?.length ?? 0) > 0 &&
        <div><span className={label}>Pick a product</span>
          <select className="input !h-9" value={String(p.product_id ?? "")}
            onChange={e => {
              const product = products.data?.find(x => x.id === e.target.value);
              if (product) onChange({ ...block, props: { ...p,
                product_id: product.id, title: product.name,
                description: product.description ?? "",
                price: `${(product.price_minor / 100).toFixed(2)} ${product.currency}` } });
            }}>
            <option value="">Manual entry…</option>
            {products.data?.map(x =>
              <option key={x.id} value={x.id}>{x.name}</option>)}
          </select></div>}
      <div><span className={label}>Title</span>
        <input className="input !h-9" value={String(p.title ?? "")}
          onChange={e => setProp("title", e.target.value)} /></div>
      <div><span className={label}>Description</span>
        <textarea className="input !h-16 py-2" value={String(p.description ?? "")}
          onChange={e => setProp("description", e.target.value)} /></div>
      <div><span className={label}>Price</span>
        <input className="input !h-9" value={String(p.price ?? "")}
          placeholder="€29/month" onChange={e => setProp("price", e.target.value)} /></div>
      <div><span className={label}>Image URL</span>
        <input className="input !h-9" value={String(p.image_url ?? "")}
          placeholder="https://…"
          onChange={e => setProp("image_url", e.target.value)} /></div>
      <div><span className={label}>Image alt text</span>
        <input className="input !h-9" value={String(p.image_alt ?? "")}
          onChange={e => setProp("image_alt", e.target.value)} /></div>
      <div><span className={label}>Button label</span>
        <input className="input !h-9" value={String(p.button_label ?? "")}
          onChange={e => setProp("button_label", e.target.value)} /></div>
      {linkField("href", "Link")}
    </>}
    {block.type === "html" &&
      <div><span className={label}>HTML (sanitized)</span>
        <textarea className="input !h-32 py-2 font-mono text-[13px]"
          value={String(p.html ?? "")}
          onChange={e => setProp("html", e.target.value)} /></div>}
    {block.type === "footer" && <>
      <div><span className={label}>Footer text</span>
        <textarea className="input !h-16 py-2" value={String(p.text ?? "")}
          placeholder="You are receiving this email because…"
          onChange={e => setProp("text", e.target.value)} /></div>
      <div><span className={label}>Postal address</span>
        <input className="input !h-9" value={String(p.address ?? "")}
          onChange={e => setProp("address", e.target.value)} /></div>
      <p className="text-xs text-[#777]">This block is locked: the signed
        unsubscribe link is appended after it when sending, exactly once.</p>
    </>}
    <StyleFields style={block.style}
      onChange={style => onChange({ ...block, style })} />
    <ConditionFields condition={block.condition} businessId={businessId}
      onChange={condition => onChange({ ...block, condition })} />
  </div>;
}

/* ---------------- preview / checks ---------------- */
function PreviewPane({ compiled, mode, setMode, businessId, subject, purpose, lite }: {
  compiled: CompileResult | null;
  mode: "desktop" | "mobile" | "dark";
  setMode: (m: "desktop" | "mobile" | "dark") => void;
  businessId: string; subject: string;
  purpose: "campaign" | "reply" | "general"; lite: boolean;
}) {
  const available = useAvailableIdentities(businessId,
    purpose === "reply" ? "inbox" : "campaign");
  const [testTo, setTestTo] = useState("");
  const [msg, setMsg] = useState("");
  const testSend = useMutation({
    mutationFn: () => {
      const senders = (available.data?.items ?? []).filter(i => i.sending_account_id);
      const sender = senders.find(i => i.is_default) ?? senders[0];
      if (!sender?.sending_account_id)
        throw new Error("No sending identity assigned for this business");
      return api.post(`/api/v1/businesses/${businessId}/email/test-send`, {
        sending_account_id: sender.sending_account_id, to_email: testTo,
        subject: subject || "(test)", body_html: compiled?.html ?? "",
        body_text: compiled?.text ?? "" });
    },
    onSuccess: () => setMsg(`Test sent to ${testTo}`),
    onError: e => setMsg(errText(e, "Test send failed")),
  });
  const htmlValue = compiled
    ? (mode === "dark" ? darkPreviewHtml(compiled.html) : compiled.html) : "";
  return <div className="p-3 space-y-3">
    <div className="flex flex-wrap items-center gap-2">
      <div className="flex gap-1" role="group" aria-label="Preview mode">
        {([["desktop", Monitor], ["mobile", Smartphone], ["dark", Moon]] as const)
          .map(([m, Icon]) =>
            <button key={m} type="button" aria-pressed={mode === m}
              onClick={() => setMode(m)}
              className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize inline-flex items-center gap-1 ${mode === m ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
              <Icon size={13} />{m}</button>)}
      </div>
      <span className="flex-1" />
      {!lite && <>
        <input className="input !w-52 !h-9" placeholder="Test recipient email"
          value={testTo} onChange={e => setTestTo(e.target.value)}
          aria-label="Test recipient email" />
        <button type="button" className={smallBtn}
          disabled={!testTo || testSend.isPending || !compiled}
          onClick={() => testSend.mutate()}>
          {testSend.isPending ? "Sending…" : "Send test"}</button>
      </>}
    </div>
    {msg && <p className="text-sm" role="status">{msg}</p>}
    {compiled?.preheader &&
      <p className="text-xs text-[#777]">Preheader: {compiled.preheader}</p>}
    <div className={`mx-auto border border-[#E5E7EB] rounded-xl overflow-hidden transition-all ${mode === "mobile" ? "max-w-[375px]" : "max-w-full"}`}>
      {compiled
        ? <iframe title="Email preview" sandbox="" srcDoc={htmlValue}
            className="w-full h-[520px] bg-white" />
        : <p className="p-6 text-sm text-[#777]">Compiling preview…</p>}
    </div>
    {compiled && <details>
      <summary className="text-sm font-semibold cursor-pointer">
        Plain-text version</summary>
      <pre className="whitespace-pre-wrap text-sm bg-[#F7F7F7] rounded-xl p-3 mt-2 font-sans">
        {compiled.text}</pre>
    </details>}
  </div>;
}

function ChecksPane({ compiled }: { compiled: CompileResult | null }) {
  if (!compiled) return <p className="p-4 text-sm text-[#777]">Compiling…</p>;
  return <div className="p-3 space-y-3">
    <p className="text-sm">HTML size: <strong>{compiled.html_size_kb} KB</strong>
      {compiled.html_size_kb > 100
        ? " — Gmail clips over ~102 KB" : " — within Gmail's ~102 KB limit"}</p>
    {compiled.warnings.length === 0
      ? <p className="text-sm text-[#007A38]">No warnings — subject, links,
          alt text, contrast and headings look good.</p>
      : <ul className="space-y-1.5">{compiled.warnings.map((w, i) =>
          <li key={i} className={`text-sm rounded-xl px-3 py-2 ${w.level === "error"
            ? "bg-[#FEE2E2] text-[#B91C1C]" : w.level === "info"
            ? "bg-[#F7F7F7] text-[#555]" : "bg-[#FEF3C7] text-[#92400E]"}`}>
            {w.message}</li>)}</ul>}
    <div>
      <p className="text-xs font-bold uppercase tracking-wide text-[#777] mb-1">
        Link checker (syntax/placeholder — links are not fetched)</p>
      {compiled.links.length === 0
        ? <p className="text-sm text-[#777]">No links in this email.</p>
        : <ul className="space-y-1">{compiled.links.map((link, i) =>
            <li key={i} className="text-sm flex gap-2">
              <span className={`px-2 py-0.5 rounded-full text-xs font-semibold ${link.status === "ok"
                ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#FEF3C7] text-[#92400E]"}`}>
                {link.status}</span>
              <span className="break-all">{link.url || "(empty)"}</span></li>)}</ul>}
    </div>
  </div>;
}

/* ---------------- modals ---------------- */
function MediaModal({ businessId, onClose, onPick }: { businessId: string;
  onClose: () => void; onPick: (media: Media) => void }) {
  const qc = useQueryClient();
  const media = useQuery({
    queryKey: ["email-media", businessId],
    queryFn: () => api.get<Media[]>(`/api/v1/businesses/${businessId}/email/media`),
    retry: false,
  });
  const [alt, setAlt] = useState("");
  const [err, setErr] = useState("");
  const upload = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      form.append("alt_text", alt.trim());
      return api.upload<Media>(`/api/v1/businesses/${businessId}/email/media`, form);
    },
    onSuccess: row => {
      qc.invalidateQueries({ queryKey: ["email-media", businessId] });
      onPick(row);
    },
    onError: e => setErr(errText(e, "Upload failed")),
  });
  const del = useMutation({
    mutationFn: (id: string) =>
      api.del(`/api/v1/businesses/${businessId}/email/media/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["email-media", businessId] }),
    onError: e => setErr(errText(e, "Delete failed")),
  });
  return <Modal title="Media library" onClose={onClose}>
    <div className="space-y-3">
      <div><span className={label}>Alt text for the upload (required)</span>
        <input className="input" value={alt} onChange={e => setAlt(e.target.value)}
          placeholder="Describe the image for screen readers / image-off clients" /></div>
      <label className={`btn-primary text-sm inline-flex items-center gap-2 cursor-pointer ${!alt.trim() ? "opacity-50 pointer-events-none" : ""}`}>
        <Upload size={15} /> Upload image (PNG/JPEG/WebP/GIF, max 5 MB, auto-resized)
        <input type="file" accept="image/png,image/jpeg,image/webp,image/gif"
          className="hidden" disabled={!alt.trim() || upload.isPending}
          onChange={e => { const f = e.target.files?.[0]; if (f) upload.mutate(f); }} />
      </label>
      {upload.isPending && <p className="text-sm text-[#777]">Uploading…</p>}
      {err && <p className="text-sm text-[#B91C1C]" role="alert">{err}</p>}
      {media.isLoading
        ? <div className="grid grid-cols-3 gap-2">{[1, 2, 3].map(i =>
            <div key={i} className="h-24 rounded-xl bg-[#F0F2F1] animate-pulse" />)}</div>
        : media.isError
          ? <p className="text-sm text-[#B91C1C]">Could not load media. {errText(media.error, "")}</p>
          : (media.data?.length ?? 0) === 0
            ? <p className="text-sm text-[#555]">No images yet for this business.
                Uploads are compressed, resized to max 1600px and served from a
                public token URL so email clients can load them.</p>
            : <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {media.data?.map(row =>
                  <div key={row.id} className="border border-[#E5E7EB] rounded-xl p-2 space-y-1">
                    <img src={row.url} alt={row.alt_text}
                      className="w-full h-24 object-cover rounded-lg" />
                    <p className="text-xs text-[#555] truncate" title={row.filename}>
                      {row.filename}</p>
                    <p className="text-xs text-[#777]">
                      {row.width}×{row.height} · {Math.round(row.size_bytes / 1024)} KB</p>
                    <div className="flex gap-1">
                      <button type="button" className={`${smallBtn} flex-1`}
                        onClick={() => onPick(row)}>Insert</button>
                      <button type="button" className={`${iconBtn} text-[#B91C1C]`}
                        aria-label={`Delete ${row.filename}`}
                        onClick={() => { if (confirm("Delete this image? Emails already sent will lose it.")) del.mutate(row.id); }}>
                        <Trash2 size={14} /></button>
                    </div>
                  </div>)}
              </div>}
    </div>
  </Modal>;
}

function BrandModal({ businessId, brand, onClose, onApply, onInsertLogo }: {
  businessId: string; brand: BrandKit; onClose: () => void;
  onApply: (kit: BrandKit) => void; onInsertLogo: (kit: BrandKit) => void;
}) {
  const qc = useQueryClient();
  const [kit, setKit] = useState<BrandKit>(brand);
  const [msg, setMsg] = useState("");
  const save = useMutation({
    mutationFn: () => api.put<BrandKit>(
      `/api/v1/businesses/${businessId}/email/brand-kit`, kit),
    onSuccess: data => {
      setKit(data); setMsg("Brand kit saved for this business.");
      qc.invalidateQueries({ queryKey: ["email-brand-kit", businessId] });
    },
    onError: e => setMsg(errText(e, "Save failed")),
  });
  const set = (patch: Partial<BrandKit>) => setKit({ ...kit, ...patch });
  return <Modal title="Brand kit" onClose={onClose}>
    <div className="space-y-3">
      <p className="text-sm text-[#555]">Logo, colors, font and button defaults
        for this business. Applying sets the design background/text/link/font;
        new buttons use the brand button style.</p>
      <fieldset disabled={!brand.can_edit} className="space-y-3">
        <div><span className={label}>Logo URL</span>
          <input className="input" value={kit.logo_url ?? ""}
            placeholder="https://…/logo.png"
            onChange={e => set({ logo_url: e.target.value })} /></div>
        <div><span className={label}>Logo alt text</span>
          <input className="input" value={kit.logo_alt ?? ""}
            onChange={e => set({ logo_alt: e.target.value })} /></div>
        <div className="grid grid-cols-2 gap-2">
          <ColorField labelText="Primary" value={kit.primary_color}
            onChange={v => set({ primary_color: v })} />
          <ColorField labelText="Secondary" value={kit.secondary_color}
            onChange={v => set({ secondary_color: v })} />
          <ColorField labelText="Background" value={kit.background_color}
            onChange={v => set({ background_color: v })} />
          <ColorField labelText="Text" value={kit.text_color}
            onChange={v => set({ text_color: v })} />
          <ColorField labelText="Link" value={kit.link_color}
            onChange={v => set({ link_color: v })} />
          <div><span className={label}>Font</span>
            <select className="input !h-9" value={kit.font_family}
              onChange={e => set({ font_family: e.target.value })}>
              {Object.keys(EMAIL_FONTS).map(f =>
                <option key={f} value={f}>{f[0].toUpperCase() + f.slice(1)}</option>)}
            </select></div>
          <ColorField labelText="Button background" value={kit.button_background}
            onChange={v => set({ button_background: v })} />
          <ColorField labelText="Button text" value={kit.button_color}
            onChange={v => set({ button_color: v })} />
          <div><span className={label}>Button radius (px)</span>
            <input type="number" min={0} max={40} className="input !h-9"
              value={kit.button_radius}
              onChange={e => set({ button_radius: Number(e.target.value) })} /></div>
        </div>
      </fieldset>
      {!brand.can_edit && <p className="text-sm text-[#555]">Only an
        Owner/Admin/Manager can change the brand kit; you can still apply it.</p>}
      {msg && <p className="text-sm" role="status">{msg}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        {kit.logo_url && <button type="button" className={smallBtn}
          onClick={() => onInsertLogo(kit)}>Insert logo at top</button>}
        <button type="button" className={smallBtn} onClick={() => onApply(kit)}>
          Apply to this design</button>
        {brand.can_edit && <button type="button" className="btn-primary text-sm"
          disabled={save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : "Save brand kit"}</button>}
      </div>
    </div>
  </Modal>;
}

function SavedBlocksModal({ businessId, onClose, onInsert }: {
  businessId: string; onClose: () => void;
  onInsert: (item: DesignItem) => void;
}) {
  const qc = useQueryClient();
  const rows = useQuery({
    queryKey: ["email-saved-blocks", businessId],
    queryFn: () => api.get<SavedBlock[]>(
      `/api/v1/businesses/${businessId}/email/saved-blocks`),
    retry: false,
  });
  const del = useMutation({
    mutationFn: (id: string) =>
      api.del(`/api/v1/businesses/${businessId}/email/saved-blocks/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["email-saved-blocks", businessId] }),
  });
  return <Modal title="Saved blocks" onClose={onClose}>
    {rows.isLoading
      ? <div className="space-y-2">{[1, 2].map(i =>
          <div key={i} className="h-12 rounded-xl bg-[#F0F2F1] animate-pulse" />)}</div>
      : rows.isError
        ? <p className="text-sm text-[#B91C1C]">Could not load saved blocks. {errText(rows.error, "")}</p>
        : (rows.data?.length ?? 0) === 0
          ? <p className="text-sm text-[#555]">No saved blocks yet. Use the save
              icon on any section/block in the canvas to reuse it later.</p>
          : <div className="space-y-2">{rows.data?.map(row =>
              <div key={row.id} className="flex items-center gap-2 border border-[#E5E7EB] rounded-xl px-3 py-2">
                <span className="flex-1 font-semibold text-sm">{row.name}
                  <span className="text-[#777] font-normal"> · {row.block.type}</span></span>
                <button type="button" className={smallBtn}
                  onClick={() => onInsert(row.block)}>Insert</button>
                {row.can_delete && <button type="button"
                  className={`${iconBtn} text-[#B91C1C]`} aria-label={`Delete ${row.name}`}
                  onClick={() => del.mutate(row.id)}><Trash2 size={14} /></button>}
              </div>)}</div>}
  </Modal>;
}

function StartersModal({ businessId, onClose, onApply }: { businessId: string;
  onClose: () => void; onApply: (starter: Starter) => void }) {
  const rows = useQuery({
    queryKey: ["email-starters", businessId],
    queryFn: () => api.get<Starter[]>(
      `/api/v1/businesses/${businessId}/email/design/starters`),
    retry: false,
  });
  return <Modal title="Starter templates" onClose={onClose}>
    {rows.isLoading
      ? <div className="grid grid-cols-2 gap-2">{[1, 2, 3, 4].map(i =>
          <div key={i} className="h-24 rounded-xl bg-[#F0F2F1] animate-pulse" />)}</div>
      : rows.isError
        ? <p className="text-sm text-[#B91C1C]">Could not load starters. {errText(rows.error, "")}</p>
        : <div className="grid grid-cols-2 gap-2">{rows.data?.map(starter =>
            <button key={starter.key} type="button" onClick={() => onApply(starter)}
              className="text-left border border-[#E5E7EB] rounded-2xl p-4 hover:bg-[#F7FAF8]">
              <span className="block font-semibold">{starter.name}</span>
              <span className="block text-sm text-[#555] mt-1">{starter.subject}</span>
            </button>)}</div>}
  </Modal>;
}

function ImportModal({ onClose, onImport }: { onClose: () => void;
  onImport: (html: string) => void }) {
  const [htmlValue, setHtmlValue] = useState("");
  return <Modal title="Import raw HTML" onClose={onClose}>
    <div className="space-y-3">
      <p className="text-sm text-[#555]">Paste existing email HTML — it becomes
        an HTML block you can move/duplicate. Scripts, forms and unsafe styles
        are stripped on compile.</p>
      <textarea className="input !h-48 py-2 font-mono text-[13px]" value={htmlValue}
        onChange={e => setHtmlValue(e.target.value)} aria-label="HTML to import"
        placeholder="<table>…</table>" />
      <div className="flex justify-end gap-2">
        <button type="button" className={smallBtn} onClick={onClose}>Cancel</button>
        <button type="button" className="btn-primary text-sm"
          disabled={!htmlValue.trim()} onClick={() => onImport(htmlValue)}>
          Import as HTML block</button>
      </div>
    </div>
  </Modal>;
}

function VersionsModal({ businessId, entityType, entityId, onClose, onRestore }: {
  businessId: string; entityType: string; entityId: string;
  onClose: () => void;
  onRestore: (design: EmailDesign, subject: string) => void;
}) {
  const rows = useQuery({
    queryKey: ["email-design-versions", businessId, entityType, entityId],
    queryFn: () => api.get<{ id: string; subject: string; created_at: string }[]>(
      `/api/v1/businesses/${businessId}/email/design-versions?entity_type=${entityType}&entity_id=${entityId}`),
    retry: false,
  });
  const [err, setErr] = useState("");
  const restore = useMutation({
    mutationFn: (id: string) => api.post<{ design: EmailDesign | null;
      design_json: string | null; subject: string }>(
      `/api/v1/businesses/${businessId}/email/design-versions/${id}/restore`),
    onSuccess: data => {
      if (data.design) onRestore(parseDesign(JSON.stringify(data.design)), data.subject);
      else if (data.design_json) onRestore(parseDesign(data.design_json), data.subject);
      else setErr("This version has no design to restore");
    },
    onError: e => setErr(errText(e, "Restore failed")),
  });
  return <Modal title="Version history" onClose={onClose}>
    <p className="text-sm text-[#555] mb-3">Last 20 saved versions. Restoring
      loads the design into the editor — press Save to keep it.</p>
    {err && <p className="text-sm text-[#B91C1C]" role="alert">{err}</p>}
    {rows.isLoading
      ? <div className="space-y-2">{[1, 2].map(i =>
          <div key={i} className="h-12 rounded-xl bg-[#F0F2F1] animate-pulse" />)}</div>
      : rows.isError
        ? <p className="text-sm text-[#B91C1C]">Could not load history. {errText(rows.error, "")}</p>
        : (rows.data?.length ?? 0) === 0
          ? <p className="text-sm text-[#555]">No saved versions yet — versions
              are recorded each time you save.</p>
          : <div className="space-y-2">{rows.data?.map(row =>
              <div key={row.id} className="flex items-center gap-2 border border-[#E5E7EB] rounded-xl px-3 py-2">
                <span className="flex-1 text-sm">
                  <span className="font-semibold">{row.subject || "(no subject)"}</span>
                  <span className="text-[#777]"> · {new Date(row.created_at).toLocaleString()}</span>
                </span>
                <button type="button" className={smallBtn} disabled={restore.isPending}
                  onClick={() => restore.mutate(row.id)}>Restore</button>
              </div>)}</div>}
  </Modal>;
}

