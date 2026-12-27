"use strict";
// Guarda la pantalla para poder abrir la app sin internet. Los audios los guarda app.js en otra caché.
const SHELL = "pantalla-__VERSION__";
const FILES = ["/", "/app.js", "/estilo.css", "/icono.svg", "/icono-192.png", "/manifest.webmanifest"];

addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES.map((f) => new Request(f, { cache: "reload" })))).then(() => skipWaiting()));
});

addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k.startsWith("pantalla-") && k !== SHELL).map((k) => caches.delete(k))))
    .then(() => clients.claim()));
});

addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin) return;
  const cover = /^\/api\/libros\/[\w-]+\/portada$/.test(url.pathname);
  if (url.pathname.startsWith("/api/") && !cover) return;
  event.respondWith(cover ? savedCover(event.request) : fresh(event.request, url.pathname));
});

/** Primero internet, para tener siempre lo último; si no hay o tarda, lo guardado. */
async function fresh(request, path) {
  const saved = () => caches.match(path === "/index.html" ? "/" : path);
  try {
    return await Promise.race([fetch(request), new Promise((_, no) => setTimeout(no, 4000))]);
  } catch {
    return (await saved()) || fetch(request);
  }
}

async function savedCover(request) {
  const cache = await caches.open("portadas");
  const found = await cache.match(request.url);
  if (found) return found;
  const answer = await fetch(request);
  if (answer.ok) cache.put(request.url, answer.clone());
  return answer;
}
