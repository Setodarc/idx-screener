self.addEventListener("push", (e) => {
  const d = e.data ? e.data.json() : { title: "Stock Screener", body: "" };
  e.waitUntil(self.registration.showNotification(d.title, { body: d.body, icon: "icon.png" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(clients.matchAll({ type: "window" }).then((w) => (w[0] ? w[0].focus() : clients.openWindow("./"))));
});
