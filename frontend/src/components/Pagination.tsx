/** Shared server-pagination controls (Admin Logs pattern): showing
 * range, per-page select (25/50/100), prev/next. Used by Contacts,
 * Companies and Inbox thread list. */
export type PageSize = 25 | 50 | 100;
export const PAGE_SIZES: PageSize[] = [25, 50, 100];

export default function Pagination({ page, pageSize, total, onPage, onPageSize,
  label = "items", fetching = false }: {
  page: number; pageSize: PageSize; total: number;
  onPage: (page: number) => void; onPageSize: (size: PageSize) => void;
  label?: string; fetching?: boolean;
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  if (total === 0) return null;
  return <div className="flex flex-wrap items-center gap-3 px-1 py-3 text-sm">
    <span className="text-[#555] tabular-nums">
      Showing {(page - 1) * pageSize + 1}–{Math.min(page * pageSize, total)} of {total} {label}
    </span>
    <span className="flex-1" />
    <label className="flex items-center gap-2 text-[#555]">Per page
      <select className="input !w-auto !py-1" value={pageSize} aria-label={`${label} per page`}
        onChange={e => onPageSize(Number(e.target.value) as PageSize)}>
        {PAGE_SIZES.map(s => <option key={s} value={s}>{s}</option>)}
      </select></label>
    <button type="button" className="btn-ghost text-sm" disabled={page <= 1 || fetching}
      onClick={() => onPage(page - 1)}>Previous</button>
    <span className="tabular-nums">Page {page} of {totalPages}</span>
    <button type="button" className="btn-ghost text-sm" disabled={page >= totalPages || fetching}
      onClick={() => onPage(page + 1)}>Next</button>
  </div>;
}
