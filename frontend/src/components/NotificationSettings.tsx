import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, Download } from "lucide-react";
import { api } from "../lib/api";
import { canInstall, onPwaChange, promptInstall, urlBase64ToUint8Array } from "../lib/pwa";

type Prefs = { push_enabled: boolean; replies: boolean; tasks_due: boolean;
  payment_failed: boolean; trial_ending: boolean; mentions: boolean;
  email_digest: string };
type Resp = { preferences: Prefs; push_configured: boolean;
  vapid_public_key: string | null; subscriptions: number };

const LABELS: [keyof Prefs, string][] = [
  ["push_enabled", "Push notifications on this account"],
  ["replies", "New email replies"],
  ["tasks_due", "Tasks assigned / due / overdue"],
  ["payment_failed", "Payment failed"],
  ["trial_ending", "Trial ending soon"],
  ["mentions", "@mentions in task comments"],
];

export default function NotificationSettings() {
  const qc = useQueryClient();
  const [msg, setMsg] = useState("");
  const [, setTick] = useState(0);
  useEffect(() => onPwaChange(() => setTick((t) => t + 1)), []);
  const q = useQuery({ queryKey: ["notification-prefs"],
    queryFn: () => api.get<Resp>("/api/v1/notifications/preferences") });
  const patch = useMutation({
    mutationFn: (body: Partial<Prefs>) =>
      api.patch("/api/v1/notifications/preferences", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notification-prefs"] }),
    onError: (e: any) => setMsg(e.message),
  });

  const enablePush = async () => {
    setMsg("");
    try {
      if (!("serviceWorker" in navigator) || !("PushManager" in window))
        throw new Error("This browser does not support web push. Install the PWA or use Chrome/Edge.");
      if (!q.data?.vapid_public_key)
        throw new Error("Push is not configured on the server yet (VAPID keys missing in backend .env).");
      const permission = await Notification.requestPermission();
      if (permission !== "granted")
        throw new Error("Notification permission was not granted in the browser.");
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(q.data.vapid_public_key) as BufferSource,
      });
      const json = sub.toJSON();
      await api.post("/api/v1/notifications/push-subscriptions", {
        endpoint: json.endpoint, keys: json.keys,
        user_agent: navigator.userAgent });
      setMsg("Push enabled on this device.");
      qc.invalidateQueries({ queryKey: ["notification-prefs"] });
    } catch (e: any) { setMsg(e.message); }
  };

  const testPush = async () => {
    setMsg("");
    try {
      const r = await api.post<{ sent: number; failed: number }>(
        "/api/v1/notifications/test-push");
      setMsg(`Test push sent to ${r.sent} device(s)${r.failed ? `, ${r.failed} failed` : ""}.`);
    } catch (e: any) { setMsg(e.message); }
  };

  const prefs = q.data?.preferences;
  return <section className="card p-5" aria-label="Notifications and app">
    <h2 className="font-semibold flex items-center gap-2">
      <BellRing size={18} className="text-[#00B14F]" /> Notifications &amp; app</h2>
    <p className="text-sm text-[#555] mt-1">
      In-app notifications always appear in the bell. Push also reaches this
      device when the app is closed.</p>
    {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-3 py-2 mt-3" role="status">{msg}</p>}
    {q.isLoading && <div className="h-24 rounded-xl bg-[#F0F2F1] animate-pulse mt-3" />}
    {prefs && <div className="mt-3 space-y-2">
      {LABELS.map(([key, label]) => (
        <label key={key} className="flex items-center gap-3 text-sm">
          <input type="checkbox" checked={Boolean(prefs[key])}
            onChange={(e) => patch.mutate({ [key]: e.target.checked } as Partial<Prefs>)}
            className="w-4 h-4 accent-[#00B14F]" />
          {label}
        </label>))}
      <label className="flex items-center gap-3 text-sm">
        <span>Email digest</span>
        <select className="input max-w-[160px]" value={prefs.email_digest}
          onChange={(e) => patch.mutate({ email_digest: e.target.value })}>
          <option value="off">Off</option><option value="daily">Daily</option>
          <option value="weekly">Weekly</option>
        </select>
        <span className="text-xs text-[#777]">(preference saved; digest sender ships with deployment)</span>
      </label>
    </div>}
    <div className="flex flex-wrap gap-2 mt-4">
      <button className="btn-primary text-sm" onClick={enablePush}>
        Enable push on this device</button>
      <button className="btn-ghost text-sm" onClick={testPush}>Send test push</button>
      {canInstall() && <button className="btn-ghost text-sm flex items-center gap-1"
        onClick={async () => { if (await promptInstall()) setMsg("App installed."); }}>
        <Download size={15} /> Install app</button>}
    </div>
    <p className="text-xs text-[#777] mt-3">
      Server push: {q.data?.push_configured ? "configured" : "not configured (VAPID keys missing)"}
      {" · "}devices subscribed: {q.data?.subscriptions ?? 0}</p>
  </section>;
}
