// Minimal service worker so the app can be installed on a phone. It caches nothing private:
// the chat, memory and skills always come live from the server.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
