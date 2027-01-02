import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";

/**
 * Shared overlay primitives — the ONLY way to render a modal, drawer,
 * confirm dialog or full-screen workspace.
 *
 * Why a portal is mandatory: the Shell wraps every page in `.page-enter`,
 * whose retained `transform` makes that wrapper the containing block for
 * `position: fixed` descendants. A `fixed inset-0` backdrop rendered
 * inside a page therefore covers only the content column (gray blocks
 * with hard edges, sidebar/header undimmed) instead of the viewport.
 * Portalling to <body> escapes every transformed/filtered ancestor.
 *
 * Guarantees: full-viewport charcoal/50 backdrop + subtle blur, z-index
 * above sidebar/header/mobile nav, body scroll lock (ref-counted for
 * stacked overlays), Escape + backdrop close (topmost overlay only),
 * focus trap + focus restore, enter animation, internal scroll with
 * sticky header/footer.
 */

let lockCount = 0;
let savedOverflow = "";
const overlayStack: symbol[] = [];

function lockScroll() {
  if (lockCount === 0) {
    savedOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
  }
  lockCount += 1;
}
function unlockScroll() {
  lockCount = Math.max(0, lockCount - 1);
  if (lockCount === 0) document.body.style.overflow = savedOverflow;
}

/** Portal for floating bars/toasts rendered inside a page (same
 *  transformed-ancestor trap as backdrops). */
export function Portal({ children }: { children: React.ReactNode }) {
  return createPortal(children, document.body);
}

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), ' +
  'input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

export type OverlayAlign = "center" | "right" | "top" | "bottom" | "full";

export function Overlay({ onClose, label, align = "center", role = "dialog",
  closeOnBackdrop = true, closeOnEscape = true, zIndex = 80, panelClassName = "",
  children }: {
  onClose: () => void;
  label: string;
  align?: OverlayAlign;
  role?: "dialog" | "alertdialog";
  closeOnBackdrop?: boolean;
  closeOnEscape?: boolean;
  zIndex?: number;
  panelClassName?: string;
  children: React.ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const escapeRef = useRef(closeOnEscape);
  escapeRef.current = closeOnEscape;

  useEffect(() => {
    const id = Symbol("overlay");
    overlayStack.push(id);
    lockScroll();
    const previouslyFocused = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;
    // Focus first focusable (respecting autoFocus), else the panel itself.
    const raf = requestAnimationFrame(() => {
      if (!panel || panel.contains(document.activeElement)) return;
      const first = panel.querySelector<HTMLElement>("[autofocus]")
        ?? panel.querySelector<HTMLElement>(FOCUSABLE);
      (first ?? panel).focus();
    });
    const onKey = (e: KeyboardEvent) => {
      if (overlayStack[overlayStack.length - 1] !== id) return; // topmost only
      if (e.key === "Escape" && escapeRef.current) {
        e.preventDefault();
        e.stopPropagation();
        closeRef.current();
      } else if (e.key === "Tab" && panel) {
        const items = [...panel.querySelectorAll<HTMLElement>(FOCUSABLE)]
          .filter((el) => el.offsetParent !== null || el === document.activeElement);
        if (!items.length) { e.preventDefault(); panel.focus(); return; }
        const first = items[0];
        const last = items[items.length - 1];
        if (e.shiftKey && (document.activeElement === first
            || !panel.contains(document.activeElement))) {
          e.preventDefault(); last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault(); first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener("keydown", onKey, true);
      const i = overlayStack.indexOf(id);
      if (i >= 0) overlayStack.splice(i, 1);
      unlockScroll();
      previouslyFocused?.focus?.();
    };
  }, []);

  const alignClass = {
    center: "grid place-items-center p-3 sm:p-4 overflow-y-auto",
    right: "flex justify-end",
    top: "flex items-start justify-center p-3 sm:p-4 pt-[8vh] overflow-y-auto",
    bottom: "flex items-end",
    full: "",
  }[align];

  return createPortal(
    <div className={`overlay-backdrop fixed inset-0 ${alignClass}`}
      style={{ zIndex }}
      onMouseDown={(e) => {
        if (closeOnBackdrop && e.target === e.currentTarget) onClose();
      }}>
      <div ref={panelRef} role={role} aria-modal="true" aria-label={label}
        tabIndex={-1}
        className={`overlay-panel outline-none ${panelClassName}`}>
        {children}
      </div>
    </div>,
    document.body);
}

const SIZE_CLASS = {
  sm: "max-w-md", base: "max-w-lg", md: "max-w-2xl", lg: "max-w-3xl",
  xl: "max-w-5xl", "2xl": "max-w-6xl",
} as const;

export function Modal({ title, onClose, children, wide, size, footer,
  closeOnBackdrop = true }: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
  /** Legacy: wide = lg. Prefer size. */
  wide?: boolean;
  size?: keyof typeof SIZE_CLASS;
  footer?: React.ReactNode;
  closeOnBackdrop?: boolean;
}) {
  const width = SIZE_CLASS[size ?? (wide ? "lg" : "md")];
  return (
    <Overlay onClose={onClose} label={title} closeOnBackdrop={closeOnBackdrop}
      panelClassName={`bg-white rounded-[20px] w-full ${width} max-h-[92dvh] flex flex-col shadow-[0_12px_32px_rgba(15,23,42,.18)]`}>
      <div className="flex items-center justify-between gap-3 px-5 sm:px-6 pt-5 pb-3 shrink-0">
        <h2 className="text-lg font-semibold min-w-0">{title}</h2>
        <button type="button" onClick={onClose} aria-label="Close"
          className="shrink-0 p-1.5 hover:bg-[#F0F2F1] rounded-full">
          <X size={20} /></button>
      </div>
      <div className="px-5 sm:px-6 pb-5 sm:pb-6 overflow-y-auto overflow-x-hidden min-h-0 min-w-0">
        {children}
      </div>
      {footer && (
        <div className="px-5 sm:px-6 py-3 border-t border-[#E5E7EB] shrink-0">
          {footer}
        </div>)}
    </Overlay>);
}

/** Right-side drawer for record detail/edit. Children render their own
 *  header/body; the panel is a full-height flex column. */
export function Drawer({ label, onClose, children, panelClassName = "" }: {
  label: string;
  onClose: () => void;
  children: React.ReactNode;
  panelClassName?: string;
}) {
  return (
    <Overlay onClose={onClose} label={label} align="right"
      panelClassName={`overlay-panel-right bg-white h-full w-full sm:w-[560px] max-w-full flex flex-col shadow-[0_12px_32px_rgba(15,23,42,.18)] ${panelClassName}`}>
      {children}
    </Overlay>);
}

/** Full-screen workspace (email editor, automation builder). Still a
 *  portal so it truly covers sidebar/header; no backdrop dim. */
export function FullScreenOverlay({ label, onClose, children,
  panelClassName = "bg-white" }: {
  label: string;
  onClose: () => void;
  children: React.ReactNode;
  panelClassName?: string;
}) {
  return (
    <Overlay onClose={onClose} label={label} align="full" zIndex={70}
      closeOnBackdrop={false} closeOnEscape={false}
      panelClassName={`h-full w-full flex flex-col ${panelClassName}`}>
      {children}
    </Overlay>);
}

export function ConfirmDialog({ title, body, confirmLabel, pending,
  danger = true, onCancel, onConfirm }: {
  title: string;
  body: React.ReactNode;
  confirmLabel: string;
  pending?: boolean;
  danger?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <Overlay onClose={onCancel} label={title} role="alertdialog" zIndex={90}
      panelClassName="bg-white rounded-[20px] w-full max-w-md max-h-[92dvh] overflow-y-auto p-6 shadow-[0_12px_32px_rgba(15,23,42,.18)]">
      <h2 className="text-lg font-semibold">{title}</h2>
      <div className="text-sm text-[#555] mt-2">{body}</div>
      <div className="flex justify-end gap-2 mt-5">
        <button className="btn-ghost" onClick={onCancel} autoFocus>Cancel</button>
        <button disabled={pending} onClick={onConfirm}
          className={danger
            ? "btn-primary !bg-[#DC2626] hover:!bg-[#B91C1C]"
            : "btn-primary"}>
          {pending ? "Working…" : confirmLabel}</button>
      </div>
    </Overlay>);
}
