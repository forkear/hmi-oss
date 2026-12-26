// Service worker de la HMI: muestra los avisos (Web Push) cuando la app no está a la vista, y al tocarlos la abre
// donde corresponde (una tarea, una reunión lista para escuchar).

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (e) => {
  let msg = {};
  try { msg = e.data ? e.data.json() : {}; } catch { msg = { title: "HMI", body: e.data ? e.data.text() : "" }; }
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    if (wins.some((w) => w.visibilityState === "visible")) return;     // la app está abierta: ya muestra la tarjeta
    await self.registration.showNotification(msg.title || "HMI", {
      body: msg.body || "", icon: "/img/icon-192.png?v=3", badge: "/img/icon-192.png?v=3",
      tag: msg.data?.kind ? `${msg.data.kind}:${msg.data.id || msg.data.task || ""}` : undefined,
      data: msg.data || {},
    });
  })());
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const d = e.notification.data || {};
  const hash = d.kind === "meeting" ? `#reunion=${encodeURIComponent(d.project || "")}:${encodeURIComponent(d.id || "")}`
    : d.kind === "system" ? "#sistema" : d.task ? `#tarea=${encodeURIComponent(d.task)}` : "";
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const w = wins[0];
    if (w) { await w.focus(); w.postMessage({ type: "open", ...d }); return; }
    await self.clients.openWindow(`/${hash}`);
  })());
});
