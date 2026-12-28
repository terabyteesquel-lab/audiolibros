"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const view = $("#view"), dialog = $("#dialog"), audio = $("#audio");
let state = { books: [], voices: {}, progress: {}, current: null, version: "" };
let book = null;      // libro abierto en pantalla
let playing = null;   // { book, chapter } en el reproductor

// ------------------------------------------------------------- utilidades --

const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

async function api(path, options = {}) {
  if (options.json) {
    options = { method: options.method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options.json) };
  }
  let response;
  try {
    response = await fetch(`/api/${path}`, options);
  } catch {
    throw new Error("La app está cerrada. Abrila de nuevo con iniciar.bat.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = new Error(typeof body.detail === "string" ? body.detail : "Algo salió mal. Probá de nuevo.");
    error.code = body.code;
    throw error;
  }
  return (response.headers.get("Content-Type") || "").includes("json") ? response.json() : response.blob();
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
    toast(error.message, true);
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
dialog.addEventListener("cancel", () => document.body.append($("#toast")));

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

function progressText() {
  const p = state.progress;
  if (!p.total) return "Preparando…";
  if (p.retry_at) return `${p.message} Reintento en ${Math.max(0, Math.round(p.retry_at - Date.now() / 1000))} s. No se pierde nada.`;
  if (p.message) return p.message;
  const left = p.eta ? ` · faltan ${span(p.eta / 60)}` : "";
  return `${p.chapter || ""}${left}`;
}

// ------------------------------------------------------------- biblioteca --

function showLibrary() {
  view.innerHTML = `
    <section class="card drop" id="drop">
      <h1>Convertí un libro en audiolibro</h1>
      <p>Arrastrá un PDF hasta acá, o elegilo de la computadora.</p>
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
    const active = b.id === state.current && state.progress.total;
    const percent = active ? Math.floor(100 * state.progress.done / state.progress.total) : 0;
    return `<article class="book">
      <img src="/api/libros/${b.id}/portada" alt="">
      <div>
        <a class="title" href="#libro/${b.id}">${esc(b.title)}</a>
        <span class="small soft">${esc(b.author)}</span>
        <span class="state ${b.status}">${STATUS[b.status]}${active ? ` ${percent} %` : ""}</span>
        ${active ? `<progress max="100" value="${percent}"></progress>` : ""}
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

async function upload(file, password = "") {
  if (!/\.pdf$/i.test(file.name)) return toast("Ese archivo no es un PDF.", true);
  openDialog(`<h2>Leyendo “${esc(file.name)}”</h2><p>Estoy sacando el texto y buscando los capítulos. En un libro largo puede tardar un minuto.</p><progress></progress>`);
  const form = new FormData();
  form.append("file", file);
  form.append("password", password);
  try {
    const created = await api("libros", { method: "POST", body: form });
    closeDialog();
    await refresh();
    location.hash = `libro/${created.id}`;
  } catch (error) {
    if (error.code === "clave") return askPassword(file, error.message);
    openDialog(`<h2>No se pudo cargar el libro</h2><p>${esc(error.message)}</p><button class="primary" id="ok">Entendido</button>`);
    $("#ok").onclick = closeDialog;
  }
}

function askPassword(file, message) {
  openDialog(`<form><h2>PDF con contraseña</h2><p>${esc(message)}</p>
    <label class="field">Contraseña<input type="password" id="pass" autocomplete="off" required></label><br>
    <div class="row"><button class="primary">Abrir el PDF</button><button type="button" id="no">Cancelar</button></div></form>`);
  $("#pass").focus();
  $("#no").onclick = closeDialog;
  $("form", dialog).onsubmit = (event) => { event.preventDefault(); upload(file, $("#pass").value); };
}

// Se puede soltar el PDF en cualquier lugar de la ventana.
addEventListener("dragover", (event) => { event.preventDefault(); $("#drop")?.classList.add("over"); });
addEventListener("dragleave", (event) => { if (!event.relatedTarget) $("#drop")?.classList.remove("over"); });
addEventListener("drop", (event) => {
  event.preventDefault();
  $("#drop")?.classList.remove("over");
  const file = event.dataTransfer.files[0];
  if (file && !dialog.open) upload(file);
});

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

const isActive = (b) => b.status === "generando" || b.status === "cola";

async function showBook(id) {
  view.innerHTML = "<p>Abriendo…</p>";
  try {
    book = await api(`libros/${id}`);
  } catch (error) {
    view.innerHTML = `<div class="card"><h2>${esc(error.message)}</h2><a class="button" href="#">Ir a la biblioteca</a></div>`;
    return;
  }
  drawBook();
}

function drawBook() {
  const active = isActive(book), off = active ? "disabled" : "";
  const waiting = book.list.filter((c) => c.include && !c.current);
  const minutes = book.list.filter((c) => c.include).reduce((sum, c) => sum + (c.current ? c.duration / 60 : c.minutes), 0);
  const label = { pausado: "Reanudar", error: "Reanudar", cancelado: "Generar el audiolibro" }[book.status] || (book.done ? "Generar los cambios" : "Generar el audiolibro");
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
    <section class="card" id="status"></section>
    <section class="card">
      <h2>Capítulos</h2>
      <p class="soft small">${METHOD[book.method] || ""} ${active ? "Para cambiarlos, pausá primero." : "Destildá los que no quieras escuchar, cambiales el nombre o corregí el texto."}</p>
      <ul class="chapters">${book.list.map((c, i) => `
        <li data-id="${c.id}" class="${c.include ? "" : "off"}">
          <input type="checkbox" ${c.include ? "checked" : ""} ${off} aria-label="Incluir ${esc(c.title)}">
          <span class="n">${i + 1}</span>
          <input type="text" value="${esc(c.title)}" maxlength="200" ${off} aria-label="Nombre del capítulo ${i + 1}">
          <span class="time">${c.ready ? clock(c.duration) : `~${span(c.minutes).replace("menos de ", "<")}`}</span>
          <span class="actions">${c.ready ? `<button data-play aria-label="Escuchar ${esc(c.title)}">▶</button>` : ""}<button data-text>Texto</button></span>
        </li>`).join("")}</ul>
    </section>
    <section class="card row">
      <button id="folder">Abrir la carpeta</button>
      <button id="delete" class="danger">Borrar el libro</button>
    </section>`;

  const status = $("#status");
  status.innerHTML = active ? `<div id="live"></div><div class="row"><button id="pause">Pausar</button><button id="cancel" class="danger">Cancelar</button></div>` : `
    ${book.error ? `<p class="notice bad">${esc(book.error)}</p>` : ""}
    <div class="row">
      ${waiting.length ? `<button class="primary" id="go">${label}</button>` : ""}
      ${book.status === "pausado" || book.status === "error" ? `<button id="cancel" class="danger">Cancelar</button>` : ""}
      ${book.done ? `<button id="listen" class="${waiting.length ? "" : "primary"}">${book.position ? "Seguir escuchando" : "Escuchar"}</button>${book.cloud.current ? "" : `<button id="cloud">Guardar en Google Drive</button>`}<button id="phone">Pasar por wifi</button>` : ""}
    </div>
    ${book.cloud.error ? `<p class="notice bad" style="margin:12px 0 0">${esc(book.cloud.error)}</p>` : ""}
    ${book.done && book.cloud.current ? `<p class="small" style="margin:12px 0 0"><b>Está en tu Google Drive.</b> En el celular: app Drive → carpeta Audiolibros → este libro. Mantené apretado un capítulo, tocá los demás y elegí Descargar.</p>` : ""}
    ${waiting.length && book.done ? `<p class="soft small" style="margin:10px 0 0">Listos: ${book.list.filter((c) => c.include && c.current).length} de ${book.chapters}. Falta generar ${plural(waiting.length, "capítulo", "capítulos")}.</p>` : ""}
    ${book.list.some((c) => c.include) ? "" : "<p>No hay ningún capítulo tildado.</p>"}`;
  drawLive();
  markPlaying();
  wireBook();
}

function drawLive() {
  const live = $("#live");
  if (!live || !book) return;
  if (book.id !== state.current) {
    live.innerHTML = `<p>En espera: empieza cuando termine el libro que se está generando.</p>`;
    return;
  }
  const p = state.progress, percent = p.total ? Math.floor(100 * p.done / p.total) : 0;
  live.innerHTML = `<b>Generando: ${percent} %</b><progress max="100" value="${percent}"></progress><p>${esc(progressText())}</p>`;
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
  const send = async (action, message) => {
    await api(`libros/${id}/${action}`, { method: "POST" });
    await refresh();
    await showBook(id);
    if (message) toast(message);
  };
  for (const key of ["title", "author", "voice"]) $(`#${key}`).onchange = (e) => saveBook({ [key]: e.target.value });
  $("#rate").onchange = (e) => saveBook({ rate: Number(e.target.value) });
  on("#sample", async () => {
    const blob = await api("muestra", { json: { voice: $("#voice").value, rate: Number($("#rate").value), book: id } });
    playSample(blob);
  });
  on("#go", () => send("generar"));
  on("#pause", () => send("pausar", "Pausado. Lo hecho queda guardado."));
  on("#cancel", async () => {
    if (await confirmDialog("¿Cancelar?", "Se descarta el capítulo que estaba por la mitad. Los capítulos ya terminados se conservan.", "Sí, cancelar")) await send("cancelar", "Cancelado.");
  });
  on("#listen", () => listen(book));
  on("#phone", showPhone);
  on("#cloud", async () => {
    const s = await api("ajustes");
    if (!s.cloud) {
      if (!s.accounts.length) throw new Error("Para usar la nube hay que tener instalado Google Drive para computadoras en esta PC.");
      const chosen = await chooseAccount(s.accounts);
      if (!chosen) return;
      await api("ajustes", { method: "PUT", json: { cloud: chosen } });
    }
    await send("nube", "Guardado. Google Drive lo está subiendo.");
  });
  on("#folder", () => api(`libros/${id}/carpeta`, { method: "POST" }));
  on("#delete", async () => {
    if (!await confirmDialog("¿Borrar este libro?", `Se borran “${book.title}” y sus MP3 de esta computadora. No se puede deshacer.${book.cloud.folder ? " La copia de Google Drive no se toca." : ""}`, "Sí, borrar")) return;
    if (playing?.book.id === id) closePlayer();
    await api(`libros/${id}`, { method: "DELETE" });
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
    if (play) play.onclick = () => listen(book, chapter.id);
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

function chooseAccount(accounts) {
  return new Promise((resolve) => {
    openDialog(`<h2>¿En qué cuenta de Google Drive?</h2><p>La app la recuerda, y desde ahora guarda ahí cada libro al terminarlo.</p>
      <div class="row">${accounts.map((a, i) => `<button class="primary" data-account="${i}">${esc(a.name)}</button>`).join("")}<button id="no">Volver</button></div>`);
    dialog.querySelectorAll("[data-account]").forEach((b) => { b.onclick = () => { closeDialog(); resolve(accounts[b.dataset.account].path); }; });
    $("#no").onclick = () => { closeDialog(); resolve(null); };
    dialog.addEventListener("close", () => resolve(null), { once: true });
  });
}

async function showPhone() {
  const { url, qr } = await api(`libros/${book.id}/celular`, { method: "POST" });
  openDialog(`<h2>Pasar al celular por wifi</h2>
    <div class="qr">${qr.slice(qr.indexOf("<svg"))}</div>
    <p style="text-align:center"><code>${esc(url)}</code></p>
    <ol class="steps">
      <li>El celular tiene que estar en <b>el mismo wifi</b> que esta computadora.</li>
      <li>Apuntá la cámara al código y abrí el enlace.</li>
      <li>Tocá <b>Descargar el libro completo</b>.</li>
      <li>Abrí la app Archivos, entrá en Descargas, tocá el ZIP y elegí <b>Extraer</b>.</li>
    </ol>
    <p class="notice" style="margin-top:14px">Si Windows pregunta por el firewall, tocá <b>Permitir acceso</b>. Si la página no abre en el celular, casi siempre es por eso.</p>
    <button class="primary" id="no">Listo</button>`);
  $("#no").onclick = closeDialog;
}

let sampleAudio;
function playSample(blob) {
  sampleAudio?.pause();
  audio.pause();
  sampleAudio = new Audio(URL.createObjectURL(blob));
  sampleAudio.onended = () => URL.revokeObjectURL(sampleAudio.src);
  sampleAudio.play();
}

// ------------------------------------------------------------ reproductor --

function listen(target, chapterId) {
  const list = target.list.filter((c) => c.include && c.ready);
  const saved = target.position;
  const chapter = list.find((c) => c.id === (chapterId || saved?.chapter)) || list[0];
  if (!chapter) return toast("Este libro todavía no tiene audio.", true);
  const samePlace = saved?.chapter === chapter.id;
  // Al volver después de un rato, retrocede unos segundos para retomar el hilo.
  play(target, chapter, samePlace ? Math.max(0, saved.seconds - 3) : 0);
}

function play(target, chapter, seconds = 0) {
  savePosition();
  sampleAudio?.pause();
  playing = { book: target, chapter };
  if (seconds > chapter.duration - 5) seconds = 0;
  audio.src = `/api/libros/${target.id}/audio/${chapter.id}`;
  audio.onloadedmetadata = () => { audio.currentTime = seconds; audio.playbackRate = Number($("#p-speed").value); };
  audio.play().catch(() => {});
  $("#p-cover").src = `/api/libros/${target.id}/portada`;
  $("#p-chapter").textContent = chapter.title;
  $("#p-book").textContent = target.title;
  $("#player").hidden = false;
  markPlaying();
}

function move(step) {
  if (!playing) return;
  const list = playing.book.list.filter((c) => c.include && c.ready);
  const next = list[list.findIndex((c) => c.id === playing.chapter.id) + step];
  if (next) play(playing.book, next);
}

let savedAt = 0;
function savePosition() {
  if (!playing || !audio.currentTime) return;
  savedAt = Date.now();
  const position = { chapter: playing.chapter.id, seconds: audio.currentTime };
  playing.book.position = position;
  // keepalive: se guarda aunque se esté cerrando la pestaña.
  fetch(`/api/libros/${playing.book.id}/posicion`, { method: "PUT", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(position) }).catch(() => {});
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
  if (Date.now() - savedAt > 5000 && !audio.paused) savePosition();
};
audio.onplay = () => { $("#p-play").textContent = "⏸"; };
audio.onpause = () => { $("#p-play").textContent = "▶"; savePosition(); };
audio.onended = () => move(1);
audio.onerror = () => { if (playing) toast("No se pudo abrir ese audio.", true); };
$("#p-play").onclick = () => (audio.paused ? audio.play() : audio.pause());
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

async function showSettings() {
  const s = await api("ajustes");
  view.innerHTML = `
    <section class="card"><h1>Ajustes</h1><p class="soft">Se usan para los libros nuevos.</p>
      <div class="grid2">
        <label class="field">Voz<br><select id="voice">${voiceOptions(s.voice)}</select></label>
        <label class="field">Velocidad<br><select id="rate">${rateOptions(s.rate)}</select></label>
      </div>
      <div class="row"><button class="primary" id="save">Guardar</button><button id="sample">Escuchar una muestra</button></div>
    </section>
    <section class="card"><h2>Google Drive</h2>
      <p>Cada libro terminado se copia a la carpeta <b>Audiolibros</b> de tu Drive, para bajarlo desde cualquier celular con esa cuenta.</p>
      ${s.accounts.length || s.cloud ? `<label class="field">Cuenta<br><select id="cloud-account"><option value="">No guardar en la nube</option>
        ${s.accounts.map((a) => `<option value="${esc(a.path)}" ${a.path === s.cloud ? "selected" : ""}>${esc(a.name)}</option>`).join("")}
        ${s.cloud && !s.accounts.some((a) => a.path === s.cloud) ? `<option value="${esc(s.cloud)}" selected>${esc(s.cloud)} (Drive está cerrado)</option>` : ""}</select></label>`
        : `<p class="notice">No encontré Google Drive en esta PC. Instalá “Google Drive para computadoras” y entrá con tu cuenta.</p>`}
    </section>
    <section class="card"><h2>Actualización</h2>
      <p>Versión instalada: <b>${esc(state.version)}</b></p>
      <label class="field">Repositorio de GitHub<input type="text" id="repo" value="${esc(s.repository)}" placeholder="usuario/nombre"></label>
      <p class="soft small" style="margin-top:6px">De ahí se bajan las versiones nuevas. Tiene que ser público.</p>
      <div class="row"><button id="save-repo">Guardar el repositorio</button><button class="primary" id="update">Actualizar</button></div>
      <div id="update-result" style="margin-top:14px"></div>
    </section>
    <section class="card"><h2>Dónde están los libros</h2><p><code>${esc(s.folder)}</code></p>
      <p class="soft">Están fuera de la carpeta de la app, así que actualizarla no los toca.</p></section>`;
  const values = () => ({ voice: $("#voice").value, rate: Number($("#rate").value) });
  $("#save").onclick = (e) => busy(e.target, async () => { await api("ajustes", { method: "PUT", json: values() }); toast("Ajustes guardados."); });
  $("#sample").onclick = (e) => busy(e.target, async () => playSample(await api("muestra", { json: values() })));
  const account = $("#cloud-account");
  if (account) account.onchange = () => busy(account, async () => { await api("ajustes", { method: "PUT", json: { cloud: account.value } }); toast(account.value ? "Listo: los libros se van a guardar en esa cuenta." : "Ya no se guardan en la nube."); });
  const saveRepo = async () => {
    const saved = await api("ajustes", { method: "PUT", json: { repository: $("#repo").value } });
    $("#repo").value = saved.repository;
  };
  $("#save-repo").onclick = (e) => busy(e.target, async () => { await saveRepo(); toast("Repositorio guardado."); });
  $("#update").onclick = (e) => busy(e.target, async () => {
    const box = $("#update-result");
    box.innerHTML = "<p>Buscando una versión nueva…</p>";
    try {
      await saveRepo();
      const info = await api("actualizacion");
      if (!info.available) {
        box.innerHTML = `<p class="notice">Ya tenés la última versión (${esc(info.current)}).</p>`;
        return;
      }
      box.innerHTML = `<div class="notice"><p><b>Hay una versión nueva: ${esc(info.latest)}</b></p><p style="white-space:pre-line">${esc(info.notes)}</p>
        <button class="primary" id="install">Instalar ahora</button></div>`;
      $("#install").onclick = (ev) => busy(ev.target, () => install(box));
    } catch (error) {
      box.innerHTML = `<p class="notice bad">${esc(error.message)}</p>`;
    }
  });
}

async function install(box) {
  const { version } = await api("actualizar", { method: "POST" });
  savePosition();
  box.innerHTML = `<p class="notice">Instalando la versión ${esc(version)}. La app se cierra y vuelve sola en un minuto…</p><progress></progress>`;
  const before = state.version, limit = Date.now() + 300000;
  await new Promise((r) => setTimeout(r, 4000));
  while (Date.now() < limit) {
    try {
      const now = await api("estado");
      if (now.version !== before) return location.reload();
      box.innerHTML = `<p class="notice bad">La versión nueva no pudo arrancar y volví a la ${esc(before)}. Tus libros están intactos.</p>`;
      return;
    } catch { await new Promise((r) => setTimeout(r, 1500)); }
  }
  box.innerHTML = `<p class="notice bad">Está tardando más de lo normal. Mirá la ventana negra de Audiolibros o abrí iniciar.bat de nuevo.</p>`;
}

function showHelp() {
  view.innerHTML = `<section class="card"><h1>Cómo se usa</h1><ol class="steps">
    <li><b>Cargá el PDF</b> en la Biblioteca. La app saca el texto y arma los capítulos.</li>
    <li><b>Revisá los capítulos.</b> Destildá los que no quieras, cambiales el nombre o tocá “Texto” para corregir lo que se va a leer.</li>
    <li><b>Elegí la voz y la velocidad</b>, y tocá “Escuchar una muestra”. Elena y Tomás son argentinos y rápidos. Ava, Emma y Brian son voces más nuevas, sin tonada argentina, y tardan bastante más en generar.</li>
    <li><b>Tocá “Generar el audiolibro”.</b> Necesita internet. Podés pausar, y si se corta la luz o cerrás la app, sigue desde donde quedó.</li>
    <li><b>Escuchalo acá</b> (recuerda por dónde ibas) o bajalo en el celular.</li></ol></section>
    <section class="card"><h2>Escucharlo en el celular</h2>
    <p><b>Con Google Drive.</b> Elegí tu cuenta en Ajustes una sola vez. Cada libro terminado se sube solo. En cualquier celular con esa cuenta: app Drive → carpeta Audiolibros → el libro. Mantené apretado un capítulo, tocá los demás y elegí Descargar. No hay que descomprimir nada.</p>
    <p><b>Por wifi, sin nube.</b> Tocá “Pasar por wifi” y escaneá el código.</p></section>
    <section class="card"><h2>Si algo no anda</h2>
    <p><b>“El PDF está escaneado”.</b> Las páginas son fotos y no hay texto para leer. Buscá otra versión del libro.</p>
    <p><b>El celular no abre el enlace.</b> Fijate que esté en el mismo wifi, no con datos móviles, y que hayas permitido el acceso cuando preguntó Windows.</p>
    <p><b>Se quedó reintentando.</b> No hay internet o el servicio de voz está ocupado. Dejala abierta: sigue sola.</p></section>`;
}

// ------------------------------------------------------- navegación y pulso --

async function refresh() {
  state = await api("estado");
}

async function route() {
  if (dialog.open) closeDialog();
  const [page, id] = location.hash.slice(1).split("/");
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

let offline = false;
async function pulse() {
  try {
    const previous = JSON.stringify(state.books) + state.current;
    await refresh();
    if (offline) { offline = false; toast("La app volvió a conectarse."); }
    const changed = JSON.stringify(state.books) + state.current !== previous;
    if ($("#books") && (changed || state.current)) drawBooks();
    if (book) {
      const now = state.books.find((b) => b.id === book.id);
      if (now && (now.status !== book.status || now.done !== book.done) && !dialog.open) {
        const finished = now.status === "terminado" && book.status !== "terminado";
        const fresh = await api(`libros/${book.id}`);
        if (book?.id === fresh.id) { book = fresh; drawBook(); }
        if (finished) toast("El audiolibro está listo.");
      } else drawLive();
    }
  } catch (error) {
    if (!offline && !$("#update-result progress")) { offline = true; toast(error.message, true); }
  }
  setTimeout(pulse, state.current ? 1000 : 3000);
}

addEventListener("hashchange", route);
refresh().then(route).catch((e) => toast(e.message, true)).finally(() => setTimeout(pulse, 1500));
