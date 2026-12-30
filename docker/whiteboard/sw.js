// The whiteboard of 1.6.1 and earlier left a copy of itself in the browser, which would
// open instead of this one. The browser fetches this file in its place, and it clears up.
// Drawings are kept somewhere else and stay.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys()) {
        await caches.delete(name);
      }
      await self.registration.unregister();
      for (const page of await self.clients.matchAll({ type: "window" })) {
        page.navigate(page.url);
      }
    })(),
  );
});
