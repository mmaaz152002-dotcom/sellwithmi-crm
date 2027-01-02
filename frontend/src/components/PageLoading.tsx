/* Shared loading placeholders (FRONTEND.md §8): skeletons matching the
 * final layout instead of blank screens / spinner-only / "Loading…"
 * text, so navigation never flashes white and content does not jump.
 * Pages render these only while a query has NO data yet (isLoading);
 * background refetches keep the previous content on screen. */

import type { PageSkeletonVariant } from "../lib/pageSkeleton";
export type { PageSkeletonVariant };
export { skeletonVariantForPath } from "../lib/pageSkeleton";

export function SkeletonBlock({ className = "" }: { className?: string }) {
  return <div aria-hidden className={`skeleton-block ${className}`} />;
}

function HeaderSkeleton() {
  return <div className="flex items-center justify-between gap-3">
    <div className="space-y-2">
      <SkeletonBlock className="h-7 w-52 max-w-[60vw]" />
      <SkeletonBlock className="h-4 w-72 max-w-[70vw]" />
    </div>
    <SkeletonBlock className="h-10 w-32 rounded-full shrink-0" />
  </div>;
}

export function TableSkeleton({ rows = 6, label }: {
  rows?: number; label?: string;
}) {
  return <div className="card overflow-hidden" role="status"
      aria-busy="true" aria-label={label ?? "Loading"}>
    <div className="flex items-center gap-3 border-b border-[#E5E7EB] px-4 h-10">
      <SkeletonBlock className="h-3.5 w-32" />
      <SkeletonBlock className="h-3.5 w-24 hidden sm:block" />
      <SkeletonBlock className="h-3.5 w-20 ml-auto" />
    </div>
    {Array.from({ length: rows }, (_, i) => (
      <div key={i}
        className="flex items-center gap-3 px-4 h-12 border-b border-[#E5E7EB] last:border-0">
        <SkeletonBlock className="h-8 w-8 rounded-full shrink-0" />
        <div className="space-y-1.5 min-w-0">
          <SkeletonBlock className="h-3.5 w-40 max-w-[45vw]" />
          <SkeletonBlock className="h-3 w-28 max-w-[35vw]" />
        </div>
        <SkeletonBlock className="h-6 w-20 rounded-full ml-auto hidden sm:block" />
        <SkeletonBlock className="h-3.5 w-16 hidden md:block" />
      </div>))}
  </div>;
}

/** Skeleton rows for use inside an existing <tbody>. */
export function TableSkeletonRows({ rows = 4, cols = 4, label }: {
  rows?: number; cols?: number; label?: string;
}) {
  return <>
    {Array.from({ length: rows }, (_, i) => (
      <tr key={i} aria-hidden={i > 0}
        aria-label={i === 0 ? (label ?? "Loading") : undefined}>
        {Array.from({ length: cols }, (_, c) => (
          <td key={c} className="px-4 h-12 border-b border-[#E5E7EB]">
            <SkeletonBlock className={`h-3.5 ${c === 0 ? "w-36 max-w-[40vw]" : "w-20"}`} />
          </td>))}
      </tr>))}
  </>;
}

export function CardGridSkeleton({ cards = 4, label }: {
  cards?: number; label?: string;
}) {
  return <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3"
      role="status" aria-busy="true" aria-label={label ?? "Loading"}>
    {Array.from({ length: cards }, (_, i) => (
      <div key={i} className="card p-5 space-y-3">
        <SkeletonBlock className="h-3.5 w-24" />
        <SkeletonBlock className="h-8 w-28" />
        <SkeletonBlock className="h-3.5 w-36 max-w-full" />
      </div>))}
  </div>;
}

export function BoardSkeleton({ label }: { label?: string }) {
  return <div className="flex gap-3 overflow-hidden" role="status"
      aria-busy="true" aria-label={label ?? "Loading board"}>
    {[0, 1, 2, 3].map((col) => (
      <div key={col} className="w-[280px] shrink-0 space-y-3">
        <div className="flex items-center justify-between px-1">
          <SkeletonBlock className="h-4 w-24" />
          <SkeletonBlock className="h-5 w-8 rounded-full" />
        </div>
        {[0, 1, 2].map((row) => (
          <div key={row} className="card p-4 space-y-2.5">
            <SkeletonBlock className="h-4 w-3/4" />
            <SkeletonBlock className="h-3.5 w-1/2" />
            <div className="flex gap-2 pt-1">
              <SkeletonBlock className="h-6 w-20 rounded-full" />
              <SkeletonBlock className="h-6 w-16 rounded-full" />
            </div>
          </div>))}
      </div>))}
  </div>;
}

/** Full-page placeholder used for lazy-route Suspense fallbacks and
 * page-level first loads. The Shell stays mounted around it. */
export function PageSkeleton({ variant = "dashboard", label = "Loading" }: {
  variant?: PageSkeletonVariant; label?: string;
}) {
  return <div className="space-y-4" role="status" aria-busy="true"
      aria-label={label}>
    <span className="sr-only">{label}…</span>
    <HeaderSkeleton />
    {variant === "dashboard" && <>
      <CardGridSkeleton label={label} />
      <div className="grid lg:grid-cols-3 gap-3">
        <div className="card p-5 lg:col-span-2 space-y-3">
          <SkeletonBlock className="h-4 w-40" />
          <SkeletonBlock className="h-52 w-full" />
        </div>
        <div className="card p-5 space-y-3">
          <SkeletonBlock className="h-4 w-32" />
          {[0, 1, 2, 3].map((i) =>
            <SkeletonBlock key={i} className="h-10 w-full" />)}
        </div>
      </div>
    </>}
    {variant === "table" && <>
      <div className="flex gap-2">
        <SkeletonBlock className="h-10 flex-1 max-w-md rounded-full" />
        <SkeletonBlock className="h-10 w-28 rounded-full" />
      </div>
      <TableSkeleton label={label} />
    </>}
    {variant === "board" && <BoardSkeleton label={label} />}
    {variant === "cards" && <>
      <CardGridSkeleton cards={8} label={label} />
    </>}
    {variant === "detail" && <>
      <div className="card p-5 space-y-3">
        <div className="flex items-center gap-3">
          <SkeletonBlock className="h-12 w-12 rounded-full shrink-0" />
          <div className="space-y-2">
            <SkeletonBlock className="h-5 w-48 max-w-[50vw]" />
            <SkeletonBlock className="h-3.5 w-64 max-w-[60vw]" />
          </div>
        </div>
        <div className="flex gap-2 pt-1">
          {[0, 1, 2, 3].map((i) =>
            <SkeletonBlock key={i} className="h-8 w-24 rounded-full" />)}
        </div>
      </div>
      <TableSkeleton rows={4} label={label} />
    </>}
    {variant === "settings" && <>
      <div className="flex gap-2">
        {[0, 1, 2, 3].map((i) =>
          <SkeletonBlock key={i} className="h-9 w-28 rounded-full" />)}
      </div>
      <div className="card p-5 space-y-4 max-w-3xl">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="space-y-1.5">
            <SkeletonBlock className="h-3.5 w-32" />
            <SkeletonBlock className="h-10 w-full rounded-xl" />
          </div>))}
      </div>
    </>}
    {variant === "chat" && <>
      <div className="card p-5 space-y-4">
        <SkeletonBlock className="h-14 w-2/3 rounded-2xl" />
        <SkeletonBlock className="h-14 w-1/2 rounded-2xl ml-auto" />
        <SkeletonBlock className="h-20 w-3/4 rounded-2xl" />
        <SkeletonBlock className="h-11 w-full rounded-full" />
      </div>
    </>}
  </div>;
}

