/* PWA registration + install/update events (Phase 13).
   Service worker caches only the app shell/static assets; API data is
   network-only so private business data is never stored by the SW. */

let deferredInstall: any = null;
const listeners = new Set<() => void>();
function emit() { listeners.forEach((fn) => fn()); }

export function onPwaChange(fn: () => void) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}
export function canInstall() { return Boolean(deferredInstall); }
export async function promptInstall(): Promise<boolean> {
  if (!deferredInstall) return false;
  deferredInstall.prompt();
  const choice = await deferredInstall.userChoice.catch(() => null);
  deferredInstall = null; emit();
  return choice?.outcome === "accepted";
}

let updateReady = false;
let waitingWorker: ServiceWorker | null = null;
export function hasUpdate() { return updateReady; }
export function applyUpdate() {
  waitingWorker?.postMessage("SKIP_WAITING");
}

export function registerPwa() {
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault(); deferredInstall = e; emit();
  });
  window.addEventListener("appinstalled", () => { deferredInstall = null; emit(); });
  if (!("serviceWorker" in navigator)) return;
  // Only in production builds; dev server HMR + SW fight each other.
  if (!import.meta.env.PROD) return;
  window.addEventListener("load", async () => {
    try {
      const reg = await navigator.serviceWorker.register("/sw.js");
      const watch = (worker: ServiceWorker | null) => {
        if (!worker) return;
        worker.addEventListener("statechange", () => {
          if (worker.state === "installed" && navigator.serviceWorker.controller) {
            updateReady = true; waitingWorker = worker; emit();
          }
        });
      };
      watch(reg.installing);
      reg.addEventListener("updatefound", () => watch(reg.installing));
      let reloading = false;
      navigator.serviceWorker.addEventListener("controllerchange", () => {
        if (!reloading) { reloading = true; window.location.reload(); }
      });
    } catch {
      /* PWA is progressive enhancement; app works without it. */
    }
  });
}

export function urlBase64ToUint8Array(base64: string): Uint8Array {
  const padding = "=".repeat((4 - (base64.length % 4)) % 4);
  const raw = atob((base64 + padding).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}
