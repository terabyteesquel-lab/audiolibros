"use strict";

const VERSION = "__VERSION__"; // la escribe publicar.py
const $ = (selector, root = document) => root.querySelector(selector);
const view = $("#view"), dialog = $("#dialog"), audio = $("#audio");
let state = null;     // lo que contestó el servidor la última vez
let book = null;      // libro abierto en pantalla
let playing = null;   // { book, chapter } en el reproductor
let online = true;

// ------------------------------------------------------------- utilidades --

const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const megas = (bytes) => `${Math.max(1, Math.round(bytes / 1048576))} MB`;

/** Lo último que se vio queda guardado, para poder abrir la biblioteca sin internet. */
const memory = {
  get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* lleno: no es grave */ } },
};

class Offline extends Error {}

async function api(path, options = {}) {
  if (options.json) {
    options = { method: options.method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options.json) };
  }
  const reading = !options.method;
  const keep = reading && /^(estado|libros\/[\w-]+)$/.test(path) ? `ver:${path}` : null;
  let response;
  try {
    response = await fetch(`/api/${path}`, options);
  } catch {
    setOnline(false);
    const saved = keep && memory.get(keep);
    if (saved) return saved;
    throw new Offline("No hay internet. Los capítulos descargados se pueden escuchar igual.");
  }
  setOnline(true);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    if (response.status === 401) showLogin(body.detail);
    const error = new Error(typeof body.detail === "string" ? body.detail : "Algo salió mal. Probá de nuevo.");
    error.code = body.code;
    throw error;
  }
  if (!(response.headers.get("Content-Type") || "").includes("json")) return response.blob();
  const data = await response.json();
  if (keep) memory.set(keep, data);
  return data;
}

function setOnline(value) {
  if (online === value) return;
  online = value;
  drawBars();
  if (value) sendPositions();
}

function drawBars() {
  const newer = state && !VERSION.startsWith("__") && state.version !== VERSION && online;
  $("#bars").innerHTML = (online ? "" : `<div>Sin internet: podés escuchar lo que descargaste.</div>`)
    + (newer ? `<div>Hay una versión nueva (${esc(state.version)}). <button class="primary" id="update-now">Actualizar</button></div>` : "");
  const button = $("#update-now");
  if (button) button.onclick = () => busy(button, updateApp);
}

async function updateApp() {
  savePosition();
  const registration = await navigator.serviceWorker?.getRegistration();
  await registration?.update().catch(() => {});
  for (const key of await caches.keys()) if (key.startsWith("pantalla-")) await caches.delete(key);
  location.reload();
}

let toastTimer;
function toast(text, bad = false) {
  const box = $("#toast");
  // Un cartel no se ve detrás de una ventana abierta: se muda adentro.
  (dialog.open ? dialog : document.body).append(box);
  box.textContent = text;
  box.className = bad ? "show bad" : "show";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.className = ""; }, bad ? 8000 : 3500);
}

/** Corre una acción con el botón apagado, para que no se mande dos veces. */
async function busy(button, action) {
  if (button) button.disabled = true;
  try {
    return await action();
  } catch (error) {
    if (error.code !== "entrar") toast(error.message, true);
  } finally {
    if (button) button.disabled = false;
  }
}

function clock(seconds) {
  seconds = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds / 60) % 60, s = String(seconds % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

function span(minutes) {
  if (minutes < 1) return "menos de 1 min";
  const total = Math.round(minutes);
  return total < 60 ? `${total} min` : `${Math.floor(total / 60)} h ${total % 60} min`;
}

function openDialog(html) {
  document.body.append($("#toast"));
  dialog.innerHTML = html;
  if (!dialog.open) dialog.showModal();
}
function closeDialog() {
  document.body.append($("#toast"));
  dialog.close();
  dialog.innerHTML = "";
}
dialog.addEventListener("cancel", (event) => {
  if ($("progress", dialog)) event.preventDefault(); // hay algo subiendo
  else document.body.append($("#toast"));
});

function confirmDialog(title, text, button) {
  return new Promise((resolve) => {
    openDialog(`<h2>${esc(title)}</h2><p>${esc(text)}</p><div class="row"><button id="yes" class="danger">${esc(button)}</button><button id="no">Volver</button></div>`);
    const finish = (value) => { if (dialog.open) closeDialog(); resolve(value); };
    $("#yes").onclick = () => finish(true);
    $("#no").onclick = () => finish(false);
    dialog.addEventListener("close", () => resolve(false), { once: true });
  });
}

const STATUS = { revision: "Listo para revisar", cola: "En espera", generando: "Generando", pausado: "Pausado", terminado: "Terminado", error: "Se detuvo", cancelado: "Cancelado" };
const isActive = (b) => b.status === "generando" || b.status === "cola";
const percentOf = (b) => (b.progress.total ? Math.floor(100 * b.progress.done / b.progress.total) : 0);

// ----------------------------------------------------------------- entrada --

const LOGIN = {
  cancelado: "No se completó la entrada. Probá de nuevo.",
  fallo: "Google no confirmó la entrada. Probá de nuevo.",
  cuenta: "Esa cuenta de Google no está habilitada para esta app.",
  permiso: "Falta el permiso de Drive: al entrar, dejá tildada la casilla de Google Drive. Ahí se guardan tus audios.",
};

function showLogin(message = "") {
  if (dialog.open) closeDialog();
  state = book = null;
  $("nav").hidden = true;
  view.innerHTML = `<section class="card login"><img src="/icono.svg" alt=""><h1>Audiolibros</h1>
    <p>Convertí tus PDF en audiolibros y escuchalos en cualquier celular.</p>
    ${message ? `<p class="notice">${esc(message)}</p>` : ""}
    <p><a class="button primary" href="/api/entrar">Entrar con Google</a></p>
    <p class="soft small">Los libros se guardan en tu propio Google Drive. La app ve sólo los archivos que crea ella. <a href="/privacidad.html">Privacidad</a></p></section>`;
}

// ------------------------------------------------------------- biblioteca --

function showLibrary() {
  view.innerHTML = `
    <section class="card drop" id="drop">
      <h1>Convertí un libro en audiolibro</h1>
      <p>Elegí un PDF del celular o de la computadora.</p>
      <button class="primary" id="choose">Elegir un PDF</button>
      <input type="file" id="file" accept=".pdf,application/pdf" hidden>
    </section>
    <section id="books"></section>
    <footer class="small">Audiolibros, versión ${esc(state.version)}</footer>`;
  $("#choose").onclick = () => $("#file").click();
  $("#file").onchange = (event) => event.target.files[0] && upload(event.target.files[0]);
  drawBooks();
}

function drawBooks() {
  const box = $("#books");
  if (!box) return;
  if (!state.books.length) {
    box.innerHTML = `<p>Tu biblioteca está vacía. Cuando cargues un libro va a aparecer acá.</p>`;
    return;
  }
  box.innerHTML = `<h2>Tu biblioteca</h2><div class="books">${state.books.map((b) => {
    const active = b.status === "generando";
    return `<article class="book">
      <img src="/api/libros/${b.id}/portada" alt="" loading="lazy">
      <div>
        <a class="title" href="#libro/${b.id}">${esc(b.title)}</a>
        <span class="small soft">${esc(b.author)}</span>
        <span class="state ${b.status}">${STATUS[b.status]}${active ? ` ${percentOf(b)} %` : ""}</span>
        ${active ? `<progress max="100" value="${percentOf(b)}"></progress>` : ""}
        <span class="small soft">${b.done ? `${plural(b.done, "capítulo", "capítulos")} · ${span(b.duration / 60)}` : plural(b.chapters, "capítulo", "capítulos")}</span>
        <div class="row">
          ${b.done ? `<button class="primary" data-listen="${b.id}">${b.position ? "Seguir" : "Escuchar"}</button>` : ""}
          <a class="button" href="#libro/${b.id}">Abrir</a>
        </div>
      </div></article>`;
  }).join("")}</div>`;
  box.querySelectorAll("[data-listen]").forEach((button) => {
    button.onclick = () => busy(button, async () => listen(await api(`libros/${button.dataset.listen}`)));
  });
}

/** Sube derecho a Google Drive, mostrando cuánto falta. */
function send(url, file, progress) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", url);
    request.setRequestHeader("Content-Type", "application/pdf");
    request.upload.onprogress = (event) => progress(event.loaded / event.total);
    request.onerror = () => reject(new Error("Se cortó la subida. Fijate la conexión y probá de nuevo."));
    request.onload = () => {
      try {
        if (request.status >= 300) throw new Error();
        resolve(JSON.parse(request.responseText).id);
      } catch { reject(new Error("Google Drive no aceptó el archivo. Probá de nuevo.")); }
    };
    request.send(file);
  });
}

async function upload(file, password = "", id = "") {
  const name = file.name;
  try {
    if (!/\.pdf$/i.test(name) && file.type !== "application/pdf") throw new Error("Ese archivo no es un PDF.");
    if (!id) {
      openDialog(`<h2>Subiendo “${esc(name)}”</h2><p>No cierres la app hasta que termine.</p><progress max="1" value="0"></progress>`);
      const { url } = await api("subidas", { json: { name, size: file.size } });
      id = await send(url, file, (part) => { const bar = $("progress", dialog); if (bar) bar.value = part; });
    }
    openDialog(`<h2>Leyendo “${esc(name)}”</h2><p>Estoy sacando el texto y buscando los capítulos. En un libro largo puede tardar un minuto.</p><progress></progress>`);
    const created = await api("libros", { json: { file: id, name, password } });
    closeDialog();
    await refresh();
    location.hash = `libro/${created.id}`;
  } catch (error) {
    if (error.code === "entrar") return;
    if (error.code === "clave") return askPassword(file, id, error.message);
    openDialog(`<h2>No se pudo cargar el libro</h2><p>${esc(error.message)}</p><button class="primary" id="ok">Entendido</button>`);
    $("#ok").onclick = closeDialog;
  }
}

function askPassword(file, id, message) {
  openDialog(`<form><h2>PDF con contraseña</h2><p>${esc(message)}</p>
    <label class="field">Contraseña<input type="password" id="pass" autocomplete="off" required></label><br>
    <div class="row"><button class="primary">Abrir el PDF</button><button type="button" id="no">Cancelar</button></div></form>`);
  $("#pass").focus();
  $("#no").onclick = closeDialog;
  $("form", dialog).onsubmit = (event) => { event.preventDefault(); upload(file, $("#pass").value, id); };
}

// En la computadora se puede soltar el PDF en cualquier lugar de la ventana.
addEventListener("dragover", (event) => { event.preventDefault(); $("#drop")?.classList.add("over"); });
addEventListener("dragleave", (event) => { if (!event.relatedTarget) $("#drop")?.classList.remove("over"); });
addEventListener("drop", (event) => {
  event.preventDefault();
  $("#drop")?.classList.remove("over");
  const file = event.dataTransfer.files[0];
  if (file && state && !dialog.open) upload(file);
});

// ------------------------------------------------------- audios descargados --

const audioKey = (chapter) => `/audio/${chapter.file}`;
const audioCache = () => caches.open("audios");
const isSaved = async (chapter) => Boolean(await (await audioCache()).match(audioKey(chapter)));

let key = null; // permiso de una hora para bajar de Drive
async function driveKey(renew = false) {
  if (renew || !key || key.until < Date.now()) key = { ...await api("llave"), until: Date.now() + 8 * 60000 };
  return key;
}

const downloading = new Map(); // para no bajar dos veces lo mismo a la vez
function getAudio(chapter, progress = () => {}) {
  if (!downloading.has(chapter.file)) {
    downloading.set(chapter.file, fetchAudio(chapter, progress).finally(() => downloading.delete(chapter.file)));
  }
  return downloading.get(chapter.file);
}

async function fetchAudio(chapter, progress) {
  const cache = await audioCache();
  const saved = await cache.match(audioKey(chapter));
  if (saved) return saved.blob();
  let response;
  for (const renew of [false, true]) {
    const { token, url } = await driveKey(renew);
    try {
      response = await fetch(url.replace("{id}", chapter.file), { headers: { Authorization: `Bearer ${token}` } });
    } catch { throw new Offline("No hay internet y este capítulo no está descargado."); }
    if (response.ok) break;
    if (response.status === 404) throw new Error("Ese MP3 ya no está en tu Google Drive.");
  }
  if (!response.ok) throw new Error("Google Drive no entregó el audio. Probá de nuevo en un rato.");
  const total = Number(response.headers.get("Content-Length")) || chapter.duration * 8000;
  const parts = [], reader = response.body.getReader();
  let size = 0;
  try {
    for (let step = await reader.read(); !step.done; step = await reader.read()) {
      parts.push(step.value);
      size += step.value.length;
      progress(Math.min(1, size / total));
    }
  } catch { throw new Offline("Se cortó la descarga. Tocá de nuevo cuando vuelva internet."); }
  const blob = new Blob(parts, { type: "audio/mpeg" });
  // Si el celular está lleno se escucha igual, pero no queda descargado.
  await cache.put(audioKey(chapter), new Response(blob, { headers: { "Content-Length": String(blob.size) } })).catch(() => {});
  navigator.storage?.persist?.();
  return blob;
}

async function savedAudios() {
  const cache = await audioCache();
  const list = [];
  for (const request of await cache.keys()) {
    const answer = await cache.match(request);
    list.push({ url: request.url, size: Number(answer.headers.get("Content-Length")) || 0 });
  }
  return list;
}

/** Marca en la lista qué capítulos ya están en este aparato. */
async function markSaved() {
  const shown = book;
  if (!shown) return;
  const ready = shown.list.filter((c) => c.include && c.ready);
  let count = 0;
  for (const chapter of ready) {
    const saved = await isSaved(chapter);
    if (saved) count += 1;
    const mark = $(`.chapters li[data-id="${chapter.id}"] .saved`);
    if (mark) mark.textContent = saved ? "✓" : "";
  }
  const button = $("#download"), note = $("#download-note");
  if (book !== shown || !button || button.disabled) return;
  button.hidden = count === ready.length;
  $("#forget").hidden = !count;
  note.textContent = count === ready.length ? "Está descargado en este aparato: se escucha sin internet."
    : count ? `Descargados en este aparato: ${count} de ${ready.length}.` : "";
}

async function downloadBook() {
  const target = book, note = () => (book?.id === target.id ? $("#download-note") : null);
  const list = target.list.filter((c) => c.include && c.ready);
  for (const [i, chapter] of list.entries()) {
    const show = (part) => { const box = note(); if (box) box.textContent = `Descargando ${i + 1} de ${list.length}: ${Math.floor(100 * part)} %. No cierres la app.`; };
    show(0);
    await getAudio(chapter, show);
    if (!await isSaved(chapter)) throw new Error("No hay lugar en este aparato para guardar el libro.");
  }
  toast("Listo: ya lo podés escuchar sin internet.");
}

// ------------------------------------------------------------------ libro --

const METHOD = {
  indice: "Los capítulos salieron del índice del PDF.",
  impreso: "Los capítulos salieron del índice impreso en el libro.",
  titulos: "Los capítulos se detectaron por los títulos.",
  partes: "No encontré capítulos, así que dividí el libro en partes de unos 30 minutos.",
};

const RATES = [[-20, "Muy lenta"], [-10, "Lenta"], [0, "Normal"], [10, "Un poco rápida"], [20, "Rápida"], [35, "Muy rápida"]];

function voiceOptions(voice) {
  return Object.entries(state.voices).map(([id, name]) => `<option value="${id}" ${id === voice ? "selected" : ""}>${esc(name)}</option>`).join("");
}
function rateOptions(rate) {
  return RATES.map(([value, name]) => `<option value="${value}" ${value === rate ? "selected" : ""}>${name}</option>`).join("");
}

async function showBook(id) {
  view.innerHTML = "<p>Abriendo…</p>";
  try {
    book = await api(`libros/${id}`);
  } catch (error) {
    if (error.code !== "entrar") view.innerHTML = `<div class="card"><h2>${esc(error.message)}</h2><a class="button" href="#">Ir a la biblioteca</a></div>`;
    return;
  }
  drawBook();
}

function drawBook() {
  const active = isActive(book), off = active ? "disabled" : "";
  const waiting = book.list.filter((c) => c.include && !c.current);
  const minutes = book.list.filter((c) => c.include).reduce((sum, c) => sum + (c.current ? c.duration / 60 : c.minutes), 0);
  const label = book.status === "pausado" || book.status === "error" ? "Reanudar" : book.done ? "Generar los cambios" : "Generar el audiolibro";
  view.innerHTML = `
    <section class="card head">
      <img src="/api/libros/${book.id}/portada" alt="Portada">
      <div>
        <div class="grid2">
          <label class="field">Título<input type="text" id="title" value="${esc(book.title)}" maxlength="200" ${off}></label>
          <label class="field">Autor<input type="text" id="author" value="${esc(book.author)}" maxlength="200" ${off}></label>
          <label class="field">Voz<br><select id="voice" ${off}>${voiceOptions(book.voice)}</select></label>
          <label class="field">Velocidad<br><select id="rate" ${off}>${rateOptions(book.rate)}</select></label>
        </div>
        <div class="row"><button id="sample">Escuchar una muestra</button><span class="soft small">${plural(book.pages, "página", "páginas")} · ${span(minutes)} de audio</span></div>
      </div>
    </section>
    ${book.warnings.map((w) => `<p class="notice">${esc(w)}</p>`).join("")}
    <section class="card">
      ${active ? `<div id="live"></div><div class="row"><button id="pause">Pausar</button><button id="cancel" class="danger">Cancelar</button></div>` : `
        ${book.error ? `<p class="notice bad">${esc(book.error)}</p>` : ""}
        ${waiting.length && book.done ? `<p>Listos: ${book.list.filter((c) => c.include && c.current).length} de ${book.chapters}. Falta generar ${plural(waiting.length, "capítulo", "capítulos")}.</p>` : ""}
        ${book.list.some((c) => c.include) ? "" : "<p>No hay ningún capítulo tildado.</p>"}
        <div class="row">${waiting.length ? `<button class="primary" id="go">${label}</button>` : ""}
        ${book.status === "pausado" || book.status === "error" ? `<button id="cancel" class="danger">Cancelar</button>` : ""}</div>`}
      ${book.done ? `<div class="row" style="margin-top:10px">
        <button id="listen" class="${active || waiting.length ? "" : "primary"}">${book.position ? "Seguir escuchando" : "Escuchar"}</button>
        <button id="download">Descargar en este aparato</button><button id="forget" hidden>Quitar la descarga</button></div>
        <p class="small" id="download-note" style="margin:10px 0 0" aria-live="polite"></p>` : ""}
    </section>
    <section class="card">
      <h2>Capítulos</h2>
      <p class="soft small">${METHOD[book.method] || ""} ${active ? "Para cambiarlos, pausá primero." : "Destildá los que no quieras escuchar, cambiales el nombre o corregí el texto."}</p>
      <ul class="chapters">${book.list.map((c, i) => `
        <li data-id="${c.id}" class="${c.include ? "" : "off"}">
          <input type="checkbox" ${c.include ? "checked" : ""} ${off} aria-label="Incluir ${esc(c.title)}">
          <span class="n">${i + 1}</span>
          <input type="text" value="${esc(c.title)}" maxlength="200" ${off} aria-label="Nombre del capítulo ${i + 1}">
          <span class="time"><span class="saved" title="Descargado en este aparato"></span> ${c.ready ? clock(c.duration) : `~${span(c.minutes).replace("menos de ", "<")}`}</span>
          <span class="actions">${c.ready ? `<button data-play aria-label="Escuchar ${esc(c.title)}">▶</button>` : ""}<button data-text>Texto</button></span>
        </li>`).join("")}</ul>
    </section>
    <section class="card row">
      <a class="button" href="${esc(book.folder)}" target="_blank" rel="noopener">Ver los MP3 en Google Drive</a>
      <button id="delete" class="danger">Borrar el libro</button>
    </section>`;
  drawLive();
  markPlaying();
  markSaved();
  wireBook();
}

function drawLive() {
  const live = $("#live"), now = state.books.find((b) => b.id === book?.id);
  if (!live || !now) return;
  if (now.status === "cola") {
    live.innerHTML = `<p>En espera: empieza cuando termine el libro que se está generando.</p>`;
    return;
  }
  const p = now.progress, left = p.eta ? ` · faltan ${span(p.eta / 60)}` : "";
  live.innerHTML = `<b>Generando: ${percentOf(now)} %</b><progress max="100" value="${percentOf(now)}"></progress>
    <p>${p.total ? esc(p.message || p.chapter + left) : "Preparando…"}</p>
    <p class="soft small">Podés cerrar la app o apagar el celular: sigue solo en la nube.</p>`;
}

async function saveBook(changes) {
  try {
    book = await api(`libros/${book.id}`, { method: "PUT", json: changes });
  } catch (error) {
    toast(error.message, true);
    book = await api(`libros/${book.id}`);
  }
  drawBook();
}

function wireBook() {
  const id = book.id;
  const on = (selector, action) => { const b = $(selector); if (b) b.onclick = () => busy(b, action); };
  const order = async (action, message) => {
    book = await api(`libros/${id}/${action}`, { method: "POST" });
    await refresh();
    drawBook();
    pulseSoon();
    if (message) toast(message);
  };
  for (const field of ["title", "author", "voice"]) $(`#${field}`).onchange = (e) => saveBook({ [field]: e.target.value });
  $("#rate").onchange = (e) => saveBook({ rate: Number(e.target.value) });
  on("#sample", async () => playSample(await api("muestra", { json: { voice: $("#voice").value, rate: Number($("#rate").value), book: id } })));
  on("#go", () => order("generar"));
  on("#pause", () => order("pausar", "Pausado. Lo hecho queda guardado."));
  on("#cancel", async () => {
    if (await confirmDialog("¿Cancelar?", "Se descarta el capítulo que estaba por la mitad. Los capítulos ya terminados se conservan.", "Sí, cancelar")) await order("cancelar", "Cancelado.");
  });
  on("#listen", () => listen(book));
  on("#download", async () => { try { await downloadBook(); } finally { const b = $("#download"); if (b) b.disabled = false; markSaved(); } });
  on("#forget", async () => {
    const cache = await audioCache();
    for (const chapter of book.list) if (chapter.file) await cache.delete(audioKey(chapter));
    await markSaved();
    toast("Se quitó de este aparato. En la nube sigue estando.");
  });
  on("#delete", async () => {
    if (!await confirmDialog("¿Borrar este libro?", `“${book.title}” se borra de la app en todos tus aparatos. Sus MP3 van a la papelera de tu Google Drive.`, "Sí, borrar")) return;
    if (playing?.book.id === id) closePlayer();
    const files = book.list.filter((c) => c.file);
    await api(`libros/${id}`, { method: "DELETE" });
    const cache = await audioCache();
    for (const chapter of files) await cache.delete(audioKey(chapter));
    localStorage.removeItem(`ver:libros/${id}`);
    await refresh();
    location.hash = "";
    toast("Libro borrado.");
  });
  view.querySelectorAll(".chapters li").forEach((li) => {
    const chapter = book.list.find((c) => c.id === li.dataset.id);
    const [check, name] = li.querySelectorAll("input");
    const save = () => saveBook({ chapters: [{ id: chapter.id, title: name.value, include: check.checked }] });
    name.onchange = save;
    check.onchange = async () => {
      if (!check.checked && chapter.ready && !await confirmDialog("¿Sacar este capítulo?", "Ya tiene audio: se borra su MP3. Si lo volvés a incluir, hay que generarlo otra vez.", "Sí, sacarlo")) {
        check.checked = true;
        return;
      }
      if (!check.checked && playing?.chapter.id === chapter.id && playing.book.id === id) closePlayer();
      save();
    };
    $("[data-text]", li).onclick = (e) => busy(e.target, () => showText(chapter));
    const play = $("[data-play]", li);
    if (play) play.onclick = () => busy(play, () => listen(book, chapter.id));
  });
}

async function showText(chapter) {
  const { text } = await api(`libros/${book.id}/capitulos/${chapter.id}/texto`);
  const locked = isActive(book);
  openDialog(`<h2>${esc(chapter.title)}</h2>
    <p class="soft small">${locked ? "Pausá la generación para poder corregirlo." : "Lo que borres acá no se lee. Dejá un renglón vacío entre párrafos: ahí va la pausa."}</p>
    <textarea ${locked ? "readonly" : ""} aria-label="Texto del capítulo"></textarea>
    <div class="row">${locked ? "" : `<button class="primary" id="save">Guardar el texto</button>`}<button id="no">Cerrar</button></div>`);
  $("textarea", dialog).value = text;
  $("#no").onclick = closeDialog;
  if (!locked) $("#save").onclick = (e) => busy(e.target, async () => {
    book = await api(`libros/${book.id}/capitulos/${chapter.id}/texto`, { method: "PUT", json: { text: $("textarea", dialog).value } });
    closeDialog();
    drawBook();
    toast("Texto guardado.");
  });
}

let sampleAudio;
function playSample(blob) {
  sampleAudio?.pause();
  audio.pause();
  sampleAudio = new Audio(URL.createObjectURL(blob));
  sampleAudio.onended = () => URL.revokeObjectURL(sampleAudio.src);
  return sampleAudio.play();
}

// ------------------------------------------------------------ reproductor --

const playable = (target) => target.list.filter((c) => c.include && c.ready);

/** La posición más nueva entre la de la nube y la que quedó en este aparato. */
function lastPosition(target) {
  const local = memory.get("posiciones")?.[target.id], cloud = target.position;
  return (local?.at || 0) > (cloud?.at || 0) ? local : cloud;
}

async function listen(target, chapterId) {
  const list = playable(target), saved = lastPosition(target);
  const chapter = list.find((c) => c.id === (chapterId || saved?.chapter)) || list[0];
  if (!chapter) return toast("Este libro todavía no tiene audio.", true);
  // Al volver después de un rato, retrocede unos segundos para retomar el hilo.
  await play(target, chapter, saved?.chapter === chapter.id ? Math.max(0, saved.seconds - 3) : 0);
}

async function play(target, chapter, seconds = 0) {
  savePosition();
  sampleAudio?.pause();
  audio.pause();
  const mine = playing = { book: target, chapter, loading: true };
  if (seconds > chapter.duration - 5) seconds = 0;
  $("#p-cover").src = `/api/libros/${target.id}/portada`;
  $("#p-chapter").textContent = chapter.title;
  $("#p-book").textContent = "Abriendo…";
  $("#p-total").textContent = clock(chapter.duration);
  $("#player").hidden = false;
  markPlaying();
  let blob;
  try {
    blob = await getAudio(chapter, (part) => { if (playing === mine) $("#p-book").textContent = `Abriendo… ${Math.floor(100 * part)} %`; });
  } catch (error) {
    if (playing === mine) closePlayer();
    throw error;
  }
  if (playing !== mine) return; // mientras bajaba se eligió otro
  if (audio.src) URL.revokeObjectURL(audio.src);
  audio.src = URL.createObjectURL(blob);
  audio.onloadedmetadata = () => { audio.currentTime = seconds; audio.playbackRate = Number($("#p-speed").value); mine.loading = false; };
  audio.play().catch(() => {});
  $("#p-book").textContent = target.title;
  describe(target, chapter);
  markSaved();
  // El siguiente se baja de antemano, para que no haya un hueco entre capítulos.
  const next = neighbour(1);
  if (next) getAudio(next).then(markSaved).catch(() => {});
}

function neighbour(step) {
  const list = playable(playing.book);
  return list[list.findIndex((c) => c.id === playing.chapter.id) + step];
}

function move(step) {
  const next = playing && neighbour(step);
  if (next) play(playing.book, next).catch((error) => toast(error.message, true));
}

/** Los botones de la pantalla bloqueada, el auto y los auriculares. */
function describe(target, chapter) {
  if (!navigator.mediaSession) return;
  navigator.mediaSession.metadata = new MediaMetadata({ title: chapter.title, artist: target.author, album: target.title,
    artwork: [{ src: `/api/libros/${target.id}/portada`, type: "image/jpeg" }] });
  const jump = (seconds) => () => { audio.currentTime += seconds; };
  const actions = { play: () => audio.play(), pause: () => audio.pause(), previoustrack: () => move(-1), nexttrack: () => move(1),
    seekbackward: jump(-15), seekforward: jump(30), seekto: (e) => { audio.currentTime = e.seekTime; } };
  for (const [name, action] of Object.entries(actions)) {
    try { navigator.mediaSession.setActionHandler(name, action); } catch { /* este navegador no tiene ese botón */ }
  }
}

let savedAt = 0;
function savePosition() {
  if (!playing || playing.loading || !audio.currentTime) return;
  savedAt = Date.now();
  const position = { chapter: playing.chapter.id, seconds: audio.currentTime, at: savedAt / 1000 };
  playing.book.position = position;
  // Primero en el aparato: así no se pierde aunque no haya internet.
  memory.set("posiciones", { ...memory.get("posiciones"), [playing.book.id]: { ...position, pending: true } });
  sendPosition(playing.book.id, position);
}

function sendPosition(id, position) {
  const { chapter, seconds, at } = position;
  // keepalive: se manda aunque se esté cerrando la app.
  return fetch(`/api/libros/${id}/posicion`, { method: "PUT", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ chapter, seconds, at }) })
    .then((answer) => {
      const all = memory.get("posiciones") || {};
      if ((answer.ok || answer.status === 404) && all[id]?.at === at) memory.set("posiciones", { ...all, [id]: { chapter, seconds, at } });
    }).catch(() => {});
}

function sendPositions() {
  for (const [id, position] of Object.entries(memory.get("posiciones") || {})) if (position.pending) sendPosition(id, position);
}

function closePlayer() {
  savePosition();
  playing = null;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  $("#player").hidden = true;
  markPlaying();
}

function markPlaying() {
  view.querySelectorAll(".chapters li").forEach((li) => {
    li.classList.toggle("playing", playing?.book.id === book?.id && playing?.chapter.id === li.dataset.id);
  });
}

audio.ontimeupdate = () => {
  const total = audio.duration || playing?.chapter.duration || 0;
  $("#p-now").textContent = clock(audio.currentTime);
  $("#p-total").textContent = clock(total);
  if (total) $("#p-seek").value = 1000 * audio.currentTime / total;
  if (Date.now() - savedAt > 20000 && !audio.paused) savePosition();
};
audio.onplay = () => { $("#p-play").textContent = "⏸"; };
audio.onpause = () => { $("#p-play").textContent = "▶"; savePosition(); };
audio.onended = () => move(1);
audio.onerror = () => { if (playing && audio.getAttribute("src")) toast("No se pudo abrir ese audio.", true); };
$("#p-play").onclick = () => (audio.paused ? audio.play().catch(() => {}) : audio.pause());
$("#p-back").onclick = () => { audio.currentTime -= 15; };
$("#p-fwd").onclick = () => { audio.currentTime += 30; };
$("#p-prev").onclick = () => move(-1);
$("#p-next").onclick = () => move(1);
$("#p-close").onclick = closePlayer;
$("#p-seek").oninput = (e) => { if (audio.duration) audio.currentTime = e.target.value / 1000 * audio.duration; };
$("#p-speed").value = localStorage.getItem("velocidad") || "1";
$("#p-speed").onchange = (e) => { audio.playbackRate = Number(e.target.value); localStorage.setItem("velocidad", e.target.value); };
addEventListener("pagehide", savePosition);

// ---------------------------------------------------------- ajustes, ayuda --

let installPrompt = null;
addEventListener("beforeinstallprompt", (event) => { event.preventDefault(); installPrompt = event; });

async function showSettings() {
  const saved = await savedAudios(), size = saved.reduce((sum, a) => sum + a.size, 0);
  view.innerHTML = `
    <section class="card"><h1>Ajustes</h1><p class="soft">Se usan para los libros nuevos.</p>
      <div class="grid2">
        <label class="field">Voz<br><select id="voice">${voiceOptions(state.settings.voice)}</select></label>
        <label class="field">Velocidad<br><select id="rate">${rateOptions(state.settings.rate)}</select></label>
      </div>
      <div class="row"><button class="primary" id="save">Guardar</button><button id="sample">Escuchar una muestra</button></div>
    </section>
    <section class="card"><h2>Descargas en este aparato</h2>
      <p>${saved.length ? `${plural(saved.length, "capítulo", "capítulos")}, ${megas(size)}. Si las borrás, en la nube siguen estando.` : "No hay nada descargado."}</p>
      ${saved.length ? `<button id="clear">Borrar las descargas</button>` : ""}</section>
    <section class="card"><h2>Versión</h2><p>Versión <b>${esc(state.version)}</b></p>
      <ul>${state.news.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
      <div class="row"><button id="update">Buscar actualización</button>${installPrompt ? `<button class="primary" id="install">Instalar como app</button>` : ""}</div></section>
    <section class="card"><h2>Cuenta</h2><p>${esc(state.email)}</p><button id="exit">Salir</button></section>`;
  const values = () => ({ voice: $("#voice").value, rate: Number($("#rate").value) });
  const on = (selector, action) => { const b = $(selector); if (b) b.onclick = () => busy(b, action); };
  on("#save", async () => { await api("ajustes", { method: "PUT", json: values() }); await refresh(); toast("Ajustes guardados."); });
  on("#sample", async () => playSample(await api("muestra", { json: values() })));
  on("#clear", async () => { await caches.delete("audios"); await showSettings(); toast("Descargas borradas."); });
  on("#update", async () => {
    await refresh();
    if (!online) throw new Offline("No hay internet para buscar.");
    if (VERSION.startsWith("__") || state.version === VERSION) toast("Ya tenés la última versión.");
    else await updateApp();
  });
  on("#install", async () => { await installPrompt.prompt(); installPrompt = null; await showSettings(); });
  on("#exit", async () => {
    closePlayer();
    await api("salir", { method: "POST" });
    for (const name of Object.keys(localStorage)) if (name.startsWith("ver:")) localStorage.removeItem(name);
    await caches.delete("audios");
    await caches.delete("portadas");
    showLogin();
  });
}

function showHelp() {
  view.innerHTML = `<section class="card"><h1>Cómo se usa</h1><ol class="steps">
    <li><b>Cargá el PDF</b> en la Biblioteca. La app saca el texto y arma los capítulos.</li>
    <li><b>Revisá los capítulos.</b> Destildá los que no quieras, cambiales el nombre o tocá “Texto” para corregir lo que se va a leer.</li>
    <li><b>Elegí la voz y la velocidad</b>, y tocá “Escuchar una muestra”. Elena y Tomás son argentinos y rápidos. Ava, Emma y Brian son voces más nuevas, sin tonada argentina, y tardan bastante más en generar.</li>
    <li><b>Tocá “Generar el audiolibro”.</b> Se hace en la nube: podés cerrar la app y volver más tarde.</li>
    <li><b>Escuchalo</b> desde cualquier aparato donde entres con tu cuenta. Recuerda por dónde ibas.</li></ol></section>
    <section class="card"><h2>Escuchar sin internet</h2>
    <p>Abrí el libro y tocá <b>Descargar en este aparato</b> antes de salir. Los capítulos con ✓ ya están guardados.</p></section>
    <section class="card"><h2>Tenerla como una app</h2>
    <p>En Android, con Chrome: menú de los tres puntitos → <b>Agregar a la pantalla principal</b> → Instalar.</p></section>
    <section class="card"><h2>Dónde están los MP3</h2>
    <p>En tu Google Drive, carpeta <b>Audiolibros</b>. No los borres ni los muevas desde Drive: la app los busca ahí.</p></section>
    <section class="card"><h2>Si algo no anda</h2>
    <p><b>“El PDF está escaneado”.</b> Las páginas son fotos y no hay texto para leer. Buscá otra versión del libro.</p>
    <p><b>“Se detuvo”.</b> El servicio de voz no contestó. Lo hecho está guardado: tocá Reanudar más tarde.</p></section>`;
}

// ------------------------------------------------------- navegación y pulso --

async function refresh() {
  state = await api("estado");
  $("nav").hidden = false;
  drawBars();
}

async function route() {
  const [page, id] = location.hash.slice(1).split("/");
  if (page === "entrar") {
    history.replaceState(null, "", "/");
    return showLogin(LOGIN[id]);
  }
  if (!state) return;
  if (dialog.open) closeDialog();
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("on", a.getAttribute("href") === `#${page}`));
  book = null;
  scrollTo(0, 0);
  try {
    if (page === "libro") await showBook(id);
    else if (page === "ajustes") await showSettings();
    else if (page === "ayuda") showHelp();
    else showLibrary();
  } catch (error) { toast(error.message, true); }
}

let pulseTimer;
const pulseSoon = (wait = 3000) => { clearTimeout(pulseTimer); pulseTimer = setTimeout(pulse, wait); };

async function pulse() {
  if (document.hidden || !state) return; // al volver a la pantalla se retoma
  try {
    const previous = JSON.stringify(state.books);
    await refresh();
    if (JSON.stringify(state.books) !== previous) drawBooks();
    const now = book && state.books.find((b) => b.id === book.id);
    if (now && (now.status !== book.status || now.done !== book.done) && !dialog.open && !view.contains(document.activeElement?.closest("input[type=text]"))) {
      const finished = now.status === "terminado" && isActive(book);
      const fresh = await api(`libros/${book.id}`);
      if (book?.id === fresh.id) { book = fresh; drawBook(); }
      if (finished) toast("El audiolibro está listo.");
    } else drawLive();
  } catch { /* lo avisa la barra de "sin internet" */ }
  // Con algo en marcha mira seguido; si no, casi nada, para no gastar el cupo gratis.
  if (state) pulseSoon(state.books.some(isActive) ? 5000 : 60000);
}

addEventListener("hashchange", route);
addEventListener("online", pulse);
document.addEventListener("visibilitychange", () => { if (document.hidden) savePosition(); else pulse(); });
if (navigator.serviceWorker && !VERSION.startsWith("__")) navigator.serviceWorker.register("/sw.js");

(async () => {
  if (location.hash.startsWith("#entrar")) return route();
  try {
    await refresh();
    sendPositions();
    await route();
    pulseSoon();
  } catch (error) {
    if (error.code !== "entrar") view.innerHTML = `<div class="card"><h2>${esc(error.message)}</h2><button onclick="location.reload()">Probar de nuevo</button></div>`;
  }
})();
