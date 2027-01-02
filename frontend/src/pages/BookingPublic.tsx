import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CalendarCheck, CalendarX } from "lucide-react";
import { api } from "../lib/api";
import { LogoInline } from "../components/Logo";

type PublicPage = { slug: string; title: string; description?: string;
  duration_minutes: number; timezone: string; business_name?: string;
  owner_name?: string; slots: string[] };

function SlotPicker({ slots, value, onChange, timezone }:
  { slots: string[]; value: string; onChange: (v: string) => void; timezone?: string }) {
  const grouped = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const s of slots) {
      const day = new Date(s).toLocaleDateString(undefined,
        { weekday: "short", month: "short", day: "numeric", timeZone: timezone });
      map.set(day, [...(map.get(day) ?? []), s]);
    }
    return [...map.entries()].slice(0, 7);
  }, [slots, timezone]);
  if (!slots.length) return <p className="text-sm text-[#555]">
    No available times in the next two weeks. Please check back later.</p>;
  return <div className="space-y-3 max-h-[320px] overflow-y-auto pr-1">
    {grouped.map(([day, daySlots]) => <div key={day}>
      <p className="text-xs font-semibold text-[#777] mb-1.5">{day}</p>
      <div className="flex flex-wrap gap-1.5">
        {daySlots.map((s) => <button type="button" key={s}
          aria-pressed={value === s}
          className={value === s ? "btn-primary !px-3 text-xs" : "btn-ghost !px-3 text-xs"}
          onClick={() => onChange(s)}>
          {new Date(s).toLocaleTimeString(undefined,
            { hour: "2-digit", minute: "2-digit", timeZone: timezone })}
        </button>)}
      </div>
    </div>)}
  </div>;
}

export default function BookingPublicPage() {
  const { slug } = useParams();
  const [slot, setSlot] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [notes, setNotes] = useState("");
  const [done, setDone] = useState<any>(null);
  const page = useQuery({ queryKey: ["public-booking", slug],
    queryFn: () => api.get<PublicPage>(`/api/v1/public/booking/${slug}`),
    retry: false });
  const book = useMutation({
    mutationFn: () => api.post<any>(`/api/v1/public/booking/${slug}`,
      { name, email, starts_at: slot, notes: notes || undefined }),
    onSuccess: setDone,
  });

  if (page.isLoading) return <Shell><div className="h-40 rounded-xl bg-[#F0F2F1] animate-pulse" /></Shell>;
  if (page.error || !page.data) return <Shell>
    <h1 className="text-xl font-semibold">Booking page not found</h1>
    <p className="text-sm text-[#555] mt-2">This link may have been removed.
      Please contact the sender for a new link.</p></Shell>;
  const p = page.data;
  if (done) return <Shell>
    <CalendarCheck className="text-[#00B14F]" size={36} />
    <h1 className="text-xl font-semibold mt-3">You are booked</h1>
    <p className="text-sm text-[#555] mt-2">
      {p.title} with {p.owner_name ?? p.business_name} on{" "}
      {new Date(done.starts_at).toLocaleString(undefined, { timeZone: p.timezone })}
      {" "}({p.timezone}).</p>
    {done.manage_url && <p className="text-sm mt-3">
      Need to change it? <Link className="text-[#007A38] font-semibold"
        to={done.manage_url}>Cancel or reschedule</Link> — keep this link private.</p>}
  </Shell>;

  return <Shell>
    <p className="text-xs font-semibold uppercase tracking-wide text-[#007A38]">
      {p.business_name}</p>
    <h1 className="text-[26px] font-semibold mt-1">{p.title}</h1>
    <p className="text-sm text-[#555] mt-1">
      {p.duration_minutes} minutes with {p.owner_name} · times in {p.timezone}</p>
    {p.description && <p className="text-sm mt-3">{p.description}</p>}
    <form className="mt-5 space-y-4" onSubmit={(e) => { e.preventDefault(); book.mutate(); }}>
      <fieldset><legend className="text-sm font-semibold mb-2">Pick a time</legend>
        <SlotPicker slots={p.slots} value={slot} onChange={setSlot} timezone={p.timezone} />
      </fieldset>
      <label className="block text-sm"><span className="font-semibold text-[#555]">Your name</span>
        <input className="input mt-1" required value={name} autoComplete="name"
          onChange={(e) => setName(e.target.value)} /></label>
      <label className="block text-sm"><span className="font-semibold text-[#555]">Email</span>
        <input className="input mt-1" required type="email" value={email} autoComplete="email"
          onChange={(e) => setEmail(e.target.value)} /></label>
      <label className="block text-sm"><span className="font-semibold text-[#555]">Notes (optional)</span>
        <textarea className="input mt-1 !h-20 py-2" value={notes}
          onChange={(e) => setNotes(e.target.value)} /></label>
      {book.error && <p className="text-sm text-[#DC2626]" role="alert">
        {(book.error as Error).message}</p>}
      <button className="btn-primary w-full" disabled={!slot || book.isPending}>
        {book.isPending ? "Booking…" : "Book meeting"}</button>
    </form>
  </Shell>;
}

export function BookingManagePage() {
  const { token } = useParams();
  const [slot, setSlot] = useState("");
  const [msg, setMsg] = useState("");
  const q = useQuery({ queryKey: ["booking-manage", token],
    queryFn: () => api.get<any>(`/api/v1/public/booking-manage/${token}`),
    retry: false });
  const cancel = useMutation({
    mutationFn: () => api.post<any>(`/api/v1/public/booking-manage/${token}/cancel`),
    onSuccess: () => { setMsg("Booking cancelled."); q.refetch(); },
    onError: (e: any) => setMsg(e.message),
  });
  const reschedule = useMutation({
    mutationFn: () => api.post<any>(
      `/api/v1/public/booking-manage/${token}/reschedule`, { starts_at: slot }),
    onSuccess: () => { setMsg("Booking rescheduled."); q.refetch(); },
    onError: (e: any) => setMsg(e.message),
  });
  if (q.isLoading) return <Shell><div className="h-32 rounded-xl bg-[#F0F2F1] animate-pulse" /></Shell>;
  if (q.error || !q.data) return <Shell>
    <h1 className="text-xl font-semibold">Booking not found</h1>
    <p className="text-sm text-[#555] mt-2">This manage link is invalid.</p></Shell>;
  const b = q.data;
  return <Shell>
    <h1 className="text-[26px] font-semibold">{b.page_title ?? "Your booking"}</h1>
    <p className="text-sm text-[#555] mt-2">
      {b.invitee_name} · {new Date(b.starts_at).toLocaleString(undefined,
        { timeZone: b.timezone })} ({b.timezone}) ·{" "}
      <span className="capitalize font-semibold">{b.status}</span></p>
    {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-3 py-2 mt-3" role="status">{msg}</p>}
    {b.status !== "cancelled" && <>
      <fieldset className="mt-5"><legend className="text-sm font-semibold mb-2">
        Reschedule to</legend>
        <SlotPicker slots={b.slots ?? []} value={slot} onChange={setSlot}
          timezone={b.timezone} /></fieldset>
      <div className="flex gap-2 mt-4">
        <button className="btn-primary" disabled={!slot || reschedule.isPending}
          onClick={() => reschedule.mutate()}>Reschedule</button>
        <button className="btn-ghost flex items-center gap-1 text-[#DC2626]"
          disabled={cancel.isPending} onClick={() => cancel.mutate()}>
          <CalendarX size={15} /> Cancel booking</button>
      </div></>}
  </Shell>;
}

function Shell({ children }: { children: React.ReactNode }) {
  return <main className="min-h-screen grid place-items-center p-4">
    <section className="card p-6 w-full max-w-xl">
      <div className="mb-4"><LogoInline variant="light" iconSize={32} /></div>
      {children}
    </section>
  </main>;
}
