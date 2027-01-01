import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, ChevronLeft, ChevronRight, Copy, Plus, Trash2 } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

type Event = { id: string; kind: string; business_id: string;
  business_name?: string; title: string; starts_at: string;
  ends_at?: string; url: string; status?: string };
type BookingPage = { id: string; slug: string; title: string;
  description?: string; duration_minutes: number; buffer_minutes: number;
  timezone: string; availability: { weekday: number; start: string; end: string }[];
  is_active: boolean; url: string };

const KIND_LABEL: Record<string, string> = {
  task: "Task", booking: "Meeting", deal_next_action: "Deal next action",
  deal_close: "Deal close", trial_ending: "Trial ending", renewal: "Renewal",
  campaign: "Campaign", scheduled_email: "Scheduled email",
};
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function monthRange(cursor: Date) {
  const start = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
  const end = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1);
  return { start, end };
}

export default function CalendarPage() {
  const { businessId } = useAuth();
  const [cursor, setCursor] = useState(new Date());
  const [view, setView] = useState<"month" | "list">("month");
  const { start, end } = monthRange(cursor);
  const q = useQuery({
    queryKey: ["calendar", businessId, start.toISOString()],
    queryFn: () => api.get<{ events: Event[]; count: number }>(
      `/api/v1/calendar?date_from=${encodeURIComponent(start.toISOString())}` +
      `&date_to=${encodeURIComponent(end.toISOString())}&business_id=${businessId}`),
  });
  const events = q.data?.events ?? [];
  const byDay = useMemo(() => {
    const map = new Map<string, Event[]>();
    for (const e of events) {
      const key = new Date(e.starts_at).toDateString();
      map.set(key, [...(map.get(key) ?? []), e]);
    }
    return map;
  }, [events]);
  const cells: (Date | null)[] = useMemo(() => {
    const first = new Date(start);
    const lead = (first.getDay() + 6) % 7; // Monday first
    const days = new Date(start.getFullYear(), start.getMonth() + 1, 0).getDate();
    return [...Array(lead).fill(null),
            ...Array.from({ length: days }, (_, i) =>
              new Date(start.getFullYear(), start.getMonth(), i + 1))];
  }, [start]);

  return <div className="space-y-4">
    <div className="flex flex-wrap items-center gap-3">
      <div className="flex-1">
        <h1 className="text-[26px] font-semibold flex items-center gap-2">
          <CalendarDays className="text-[#00B14F]" /> Calendar</h1>
        <p className="text-sm text-[#555]">Tasks, meetings, deal actions,
          trials, renewals and scheduled email in one place.
          {businessId === "all" ? " All businesses you can access." : ""}</p>
      </div>
      <div className="flex items-center gap-2">
        <button aria-label="Previous month" className="btn-ghost !px-2"
          onClick={() => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() - 1, 1))}>
          <ChevronLeft size={16} /></button>
        <span className="font-semibold min-w-[150px] text-center">
          {cursor.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</span>
        <button aria-label="Next month" className="btn-ghost !px-2"
          onClick={() => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1))}>
          <ChevronRight size={16} /></button>
        <button className={view === "month" ? "btn-primary text-sm" : "btn-ghost text-sm"}
          onClick={() => setView("month")}>Month</button>
        <button className={view === "list" ? "btn-primary text-sm" : "btn-ghost text-sm"}
          onClick={() => setView("list")}>List</button>
      </div>
    </div>

    {q.isLoading && <div className="grid grid-cols-7 gap-2" aria-label="Loading calendar">
      {Array.from({ length: 14 }).map((_, i) =>
        <div key={i} className="h-24 rounded-xl bg-[#F0F2F1] animate-pulse" />)}
    </div>}
    {q.error && <p className="card p-4 text-sm text-[#DC2626]" role="alert">
      Could not load calendar: {(q.error as Error).message}
      <button className="ml-2 font-semibold underline" onClick={() => q.refetch()}>Retry</button></p>}

    {!q.isLoading && view === "month" && <section className="card p-3 overflow-x-auto">
      <div className="grid grid-cols-7 gap-2 min-w-[720px]">
        {DAY_NAMES.map((d) => <p key={d}
          className="text-xs font-semibold text-[#777] text-center">{d}</p>)}
        {cells.map((day, i) => day === null
          ? <div key={`x${i}`} />
          : <div key={day.toISOString()}
              className={`min-h-[96px] rounded-xl border p-2 ${day.toDateString() === new Date().toDateString()
                ? "border-[#00B14F] bg-[#E3FAF5]/50" : "border-[#E5E7EB]"}`}>
              <p className="text-xs font-semibold">{day.getDate()}</p>
              <div className="space-y-1 mt-1">
                {(byDay.get(day.toDateString()) ?? []).slice(0, 4).map((e) =>
                  <Link key={e.id} to={e.url}
                    className="block text-[11px] leading-tight rounded-md bg-[#E3FAF5] px-1.5 py-1 truncate"
                    title={`${KIND_LABEL[e.kind] ?? e.kind}: ${e.title}`}>
                    {new Date(e.starts_at).toLocaleTimeString(undefined,
                      { hour: "2-digit", minute: "2-digit" })} {e.title}</Link>)}
                {(byDay.get(day.toDateString()) ?? []).length > 4 &&
                  <p className="text-[11px] text-[#777]">
                    +{(byDay.get(day.toDateString()) ?? []).length - 4} more</p>}
              </div>
            </div>)}
      </div>
    </section>}

    {!q.isLoading && view === "list" && <section className="card p-4">
      {events.length === 0
        ? <p className="text-sm text-[#555]">Nothing scheduled this month.
            Bookings, task due dates and renewals will appear here.</p>
        : <ul className="divide-y divide-[#E5E7EB]">
            {events.map((e) => <li key={e.id} className="py-2.5 flex flex-wrap gap-2 items-center">
              <span className="text-xs font-semibold bg-[#E3FAF5] rounded-full px-2 py-1">
                {KIND_LABEL[e.kind] ?? e.kind}</span>
              <Link to={e.url} className="text-sm font-medium flex-1">{e.title}</Link>
              <span className="text-xs text-[#777]">
                {new Date(e.starts_at).toLocaleString()}
                {e.business_name ? ` · ${e.business_name}` : ""}</span>
            </li>)}
          </ul>}
    </section>}

    <BookingPagesManager />
  </div>;
}

function BookingPagesManager() {
  const { businessId } = useAuth();
  const qc = useQueryClient();
  const [msg, setMsg] = useState("");
  const [form, setForm] = useState({ title: "", slug: "", duration: 30,
    buffer: 0, start: "09:00", end: "17:00",
    days: [0, 1, 2, 3, 4] as number[] });
  const all = businessId === "all";
  const pages = useQuery({
    queryKey: ["booking-pages", businessId], enabled: !all,
    queryFn: () => api.get<BookingPage[]>(`/api/v1/businesses/${businessId}/booking-pages`),
    retry: false,
  });
  const bookings = useQuery({
    queryKey: ["bookings", businessId], enabled: !all,
    queryFn: () => api.get<any[]>(`/api/v1/businesses/${businessId}/bookings`),
    retry: false,
  });
  const create = useMutation({
    mutationFn: () => api.post(`/api/v1/businesses/${businessId}/booking-pages`, {
      title: form.title, slug: form.slug,
      duration_minutes: form.duration, buffer_minutes: form.buffer,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "Europe/Budapest",
      availability: form.days.map((weekday) =>
        ({ weekday, start: form.start, end: form.end })),
    }),
    onSuccess: () => { setMsg("Booking page created. Share the public link.");
      qc.invalidateQueries({ queryKey: ["booking-pages"] }); },
    onError: (e: any) => setMsg(e.message),
  });
  const remove = useMutation({
    mutationFn: (id: string) =>
      api.del(`/api/v1/businesses/${businessId}/booking-pages/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["booking-pages"] }),
  });

  if (all) return <section className="card p-5">
    <h2 className="font-semibold">Booking pages</h2>
    <p className="text-sm text-[#555] mt-1">Select one business in the switcher
      to create and manage public booking links.</p></section>;

  return <section className="card p-5" aria-label="Booking pages">
    <h2 className="font-semibold">Booking pages</h2>
    <p className="text-sm text-[#555] mt-1">Public link where prospects book a
      meeting. Booking creates the contact, a deal and a task, and notifies you.
      Google Calendar sync is not connected yet — availability is managed here.</p>
    {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-3 py-2 mt-3" role="status">{msg}</p>}
    {pages.error && <p className="text-sm text-[#555] mt-3">
      You need booking permission in this business to manage booking pages.</p>}
    <ul className="mt-3 space-y-2">
      {(pages.data ?? []).map((p) => <li key={p.id}
        className="flex flex-wrap items-center gap-2 text-sm border border-[#E5E7EB] rounded-xl px-3 py-2.5">
        <span className="font-semibold">{p.title}</span>
        <span className="text-[#777]">{p.duration_minutes} min · {p.timezone}</span>
        <Link className="text-[#007A38] font-semibold" to={p.url} target="_blank">
          {window.location.origin}{p.url}</Link>
        <button aria-label={`Copy link for ${p.title}`} className="btn-ghost !px-2 text-xs"
          onClick={() => navigator.clipboard?.writeText(window.location.origin + p.url)}>
          <Copy size={13} /></button>
        <button aria-label={`Delete ${p.title}`} className="text-[#DC2626] ml-auto"
          onClick={() => remove.mutate(p.id)}><Trash2 size={15} /></button>
      </li>)}
    </ul>
    <form className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3 mt-4"
      onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
      <label className="text-sm"><span className="font-semibold text-[#555]">Title</span>
        <input className="input mt-1" required value={form.title}
          placeholder="Khutbif demo call"
          onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
      <label className="text-sm"><span className="font-semibold text-[#555]">Slug</span>
        <input className="input mt-1" required value={form.slug}
          placeholder="khutbif-demo" pattern="[a-z0-9]+(-[a-z0-9]+)*"
          onChange={(e) => setForm({ ...form, slug: e.target.value })} /></label>
      <label className="text-sm"><span className="font-semibold text-[#555]">Duration (min)</span>
        <input className="input mt-1" type="number" min={5} max={480} value={form.duration}
          onChange={(e) => setForm({ ...form, duration: Number(e.target.value) })} /></label>
      <label className="text-sm"><span className="font-semibold text-[#555]">Buffer (min)</span>
        <input className="input mt-1" type="number" min={0} max={240} value={form.buffer}
          onChange={(e) => setForm({ ...form, buffer: Number(e.target.value) })} /></label>
      <label className="text-sm"><span className="font-semibold text-[#555]">From</span>
        <input className="input mt-1" type="time" value={form.start}
          onChange={(e) => setForm({ ...form, start: e.target.value })} /></label>
      <label className="text-sm"><span className="font-semibold text-[#555]">To</span>
        <input className="input mt-1" type="time" value={form.end}
          onChange={(e) => setForm({ ...form, end: e.target.value })} /></label>
      <fieldset className="text-sm sm:col-span-2">
        <legend className="font-semibold text-[#555]">Days</legend>
        <div className="flex gap-1.5 mt-1.5 flex-wrap">
          {DAY_NAMES.map((d, i) => <button type="button" key={d}
            aria-pressed={form.days.includes(i)}
            className={form.days.includes(i) ? "btn-primary !px-3 text-xs" : "btn-ghost !px-3 text-xs"}
            onClick={() => setForm({ ...form, days: form.days.includes(i)
              ? form.days.filter((x) => x !== i) : [...form.days, i].sort() })}>
            {d}</button>)}
        </div>
      </fieldset>
      <button className="btn-primary flex items-center justify-center gap-1 self-end"
        disabled={create.isPending || form.days.length === 0}>
        <Plus size={15} /> Create booking page</button>
    </form>
    {!!bookings.data?.length && <div className="mt-5">
      <h3 className="font-semibold text-sm">Recent bookings</h3>
      <ul className="mt-2 space-y-1.5 text-sm">
        {bookings.data.slice(0, 10).map((b) => <li key={b.id}
          className="flex flex-wrap gap-2">
          <span className="font-medium">{b.invitee_name}</span>
          <span className="text-[#777]">{b.invitee_email}</span>
          <span>{new Date(b.starts_at).toLocaleString()}</span>
          <span className="capitalize text-[#007A38] font-semibold">{b.status}</span>
        </li>)}
      </ul></div>}
  </section>;
}
