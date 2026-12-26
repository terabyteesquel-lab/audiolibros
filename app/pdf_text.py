"""Lee un PDF y devuelve párrafos limpios, listos para leer en voz alta."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf


class PdfError(Exception):
    """Problema con el PDF que se le explica a la persona. `code` lo usa la pantalla."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Line:
    text: str
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    bold: bool = False
    block: int = 0
    right: float = 0.0  # hasta dónde llega la columna de este renglón


@dataclass
class Paragraph:
    text: str
    page: int
    size: float
    bold: bool = False


@dataclass
class Document:
    title: str
    author: str
    pages: int
    paragraphs: list[Paragraph]
    toc: list[tuple[int, str, int]]  # nivel, título, página (desde 0)
    body_size: float
    # Renglones de cada página sin limpiar: los usa la lectura del índice impreso.
    raw_lines: dict[int, list[Line]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


CHAPTER_WORD = re.compile(r"^\s*(cap[ií]tulo|cap\.|parte|libro|secci[oó]n|unidad|lecci[oó]n)\b", re.I)
PAGE_NUMBER = re.compile(
    r"^[\s\-–—|·.\[\]]*(?:(?:p[aá]g(?:ina|\.)?\s*)?\d{1,4}(?:\s*(?:de|/)\s*\d{1,4})?|[ivxlc]{1,7})[\s\-–—|·.\[\]]*$",
    re.I,
)
SENTENCE_END = re.compile(r"[.!?…:;][\"'»”’)\]]*$")
LIGATURES = str.maketrans(
    {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st",
     "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u2002": " ", "\u2003": " ", "\u2009": " ",
     "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": "", "\t": " "}
)


# ------------------------------------------------------------------ apertura --

def open_pdf(path: Path, password: str | None = None) -> pymupdf.Document:
    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception as exc:
        raise PdfError("danado", "No se pudo abrir el PDF: el archivo está dañado o no es un PDF.") from exc
    if doc.needs_pass:
        if not password:
            doc.close()
            raise PdfError("clave", "Este PDF tiene contraseña. Escribila para poder abrirlo.")
        if not doc.authenticate(password):
            doc.close()
            raise PdfError("clave", "La contraseña no es correcta. Probá de nuevo.")
    if len(doc) == 0:
        doc.close()
        raise PdfError("danado", "El PDF está dañado: no tiene páginas que se puedan leer.")
    return doc


# --------------------------------------------------------------- extracción --

def clean_inline(text: str) -> str:
    """Arregla caracteres sueltos dentro de un renglón."""
    text = unicodedata.normalize("NFC", text.translate(LIGATURES))
    text = re.sub(r"_{2,}", " ", text)  # renglones para completar a mano
    text = re.sub(r"(?:\.\s?){5,}", " ", text)  # puntitos de los índices
    text = re.sub(r"[•▪■□●○◦►▶➤✓✔★☆♥♦\uf000-\uf8ff]", " ", text)
    text = text.replace(" · ", ", ")
    text = "".join(c for c in text if c == "\u00ad" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cn"))
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"\s+([,.;:!?])(?=\s|$)", r"\1", text).strip()


def page_lines(page: pymupdf.Page, index: int) -> list[Line]:
    lines: list[Line] = []
    for b, block in enumerate(page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]):
        if block.get("type") != 0:
            continue
        current: list[Line] = []
        for raw in block["lines"]:
            if abs(raw["dir"][1]) > 0.3:  # texto girado: marcas de agua, lomos
                continue
            spans = [s for s in raw["spans"] if s["text"].strip()]
            if not spans:
                continue
            main = max(spans, key=lambda s: len(s["text"].strip()))
            pieces = []
            for s in raw["spans"]:
                # Llamada a nota al pie: numerito chico y elevado, no se lee.
                if s["text"].strip().isdigit() and s["size"] < main["size"] * 0.8 and s is not main:
                    continue
                pieces.append(s["text"])
            text = clean_inline("".join(pieces))
            if not text:
                continue
            x0, y0, x1, y1 = raw["bbox"]
            line = Line(text, index, x0, y0, x1, y1, main["size"],
                        bool(main["flags"] & 16) or "bold" in main["font"].lower(), b)
            # Dos pedazos a la misma altura son un solo renglón, salvo que haya
            # un hueco grande: ahí son dos columnas.
            prev = current[-1] if current else None
            if (prev and abs(prev.y0 - y0) < 0.5 * max(prev.size, line.size)
                    and -1 <= x0 - prev.x1 < 2.5 * line.size):
                # "A   Te encierras…" o "Rótulo   explicación": van con una pausa.
                label = re.fullmatch(r"\d{1,2}|[A-Z]", prev.text) or (
                    prev.bold and not line.bold and text[:1].isupper() and not SENTENCE_END.search(prev.text))
                item = label and x0 - prev.x1 > 0.4 * line.size
                prev.text += (": " if item else " ") + text
                prev.x1, prev.y1 = max(prev.x1, x1), max(prev.y1, y1)
                prev.size = max(prev.size, line.size)
            else:
                current.append(line)
        lines += current
    return lines


def order_columns(lines: list[Line], width: float) -> list[Line]:
    """Ordena una página a dos columnas: primero la izquierda y después la derecha.

    Casi todos los PDF ya guardan el texto en orden de lectura y ahí no se toca
    nada (reordenar rompería, por ejemplo, las viñetas de un cómic). Sólo se
    interviene si el PDF salta de una columna a la otra renglón por medio.
    """
    if len(lines) < 8:
        return lines
    mid = width / 2
    margin = width * 0.03

    def side(line: Line) -> str:
        if line.x1 <= mid + margin and line.x0 < mid - margin:
            return "L"
        if line.x0 >= mid - margin:
            return "R"
        return "F"  # ocupa todo el ancho

    sides = [side(l) for l in lines]
    left, right, full = sides.count("L"), sides.count("R"), sides.count("F")
    if min(left, right) < 4 or full > 0.4 * len(lines):
        return lines
    columns = [s for s in sides if s != "F"]
    jumps = sum(a != b for a, b in zip(columns, columns[1:]))
    if jumps <= max(4, 0.3 * len(columns)):
        return lines
    result: list[Line] = []
    band: list[Line] = []

    def flush() -> None:
        for wanted in ("L", "R"):
            result.extend(sorted((l for l in band if side(l) == wanted), key=lambda l: (l.y0, l.x0)))
        band.clear()

    for line in sorted(lines, key=lambda l: (round(l.y0), l.x0)):
        if side(line) == "F":
            flush()
            result.append(line)
        else:
            band.append(line)
    flush()
    # Cada columna pasa a ser su propio bloque para armar bien los párrafos.
    for line in result:
        line.block = {"L": -1, "R": -2, "F": -3}[side(line)]
    return result


# ----------------------------------------------------- encabezados y pies --

def normalize_key(text: str) -> str:
    text = unicodedata.normalize("NFD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9ñ]+", " ", text).strip()


def remove_running_lines(pages: list[list[Line]], heights: list[float], body: float) -> list[list[Line]]:
    """Saca lo que se repite arriba y abajo de las páginas, y los números de página."""
    def zone(line: Line, height: float) -> str | None:
        if line.y0 < height * 0.10:
            return "top"
        if line.y1 > height * 0.90:
            return "bottom"
        return None

    def key(line: Line) -> str:
        text = normalize_key(line.text)
        # "Capítulo 3" no se confunde con "Capítulo 4": podrían ser los títulos.
        return text if CHAPTER_WORD.match(line.text) else re.sub(r"\d+", "#", text)

    seen: dict[tuple[str, str], set[int]] = defaultdict(set)
    for lines, height in zip(pages, heights):
        for line in lines:
            z = zone(line, height)
            if z:
                seen[z, key(line)].add(line.page)

    def repeated(line: Line, z: str) -> bool:
        if z == "top" and line.size > body * 1.25:
            return False  # letra grande arriba: es un título, no un encabezado
        found = seen[z, key(line)]
        if CHAPTER_WORD.match(line.text):
            return any(p + d in found for p in (line.page,) for d in (-2, -1, 1, 2))
        return len(found) >= 3

    result = []
    for lines, height in zip(pages, heights):
        kept = []
        for line in lines:
            z = zone(line, height)
            if z and (repeated(line, z) or (PAGE_NUMBER.match(line.text) and line.size <= body * 1.5)):
                continue
            kept.append(line)
        result.append(kept)
    return result


# ---------------------------------------------------------------- párrafos --

def set_right_edges(lines: list[Line]) -> None:
    by_block: dict[tuple[int, int], list[Line]] = defaultdict(list)
    for line in lines:
        by_block[line.page, line.block].append(line)
    for group in by_block.values():
        right = max(l.x1 for l in group)
        for line in group:
            line.right = right
    # Hay PDF donde cada renglón es un bloque: se mira a los vecinos alineados.
    for i, line in enumerate(lines):
        if len(by_block[line.page, line.block]) == 1:
            for other in lines[max(0, i - 6): i + 7]:
                if (other.page == line.page and abs(other.x0 - line.x0) < 2.5 * line.size
                        and abs(other.size - line.size) < 1):
                    line.right = max(line.right, other.x1)


def joins(prev: Line, cur: Line, body: float) -> bool:
    """¿`cur` sigue el mismo párrafo que `prev`?"""
    starts_lower = cur.text[:1].islower()
    if re.search(r"\w[-\u00ad]$", prev.text) and cur.text[:1].isalpha():
        return True
    if max(prev.size, cur.size) / max(min(prev.size, cur.size), 1) > 1.15:
        return False
    if prev.block != cur.block and (prev.text.isdigit() or cur.text.isdigit()):
        return False  # número suelto (viñeta, figura): se descarta más adelante
    if prev.bold != cur.bold and not starts_lower:
        return False  # un rótulo en negrita y su explicación
    ended = bool(SENTENCE_END.search(prev.text))
    is_title = prev.size > body * 1.15
    same_place = cur.page == prev.page and cur.y0 > prev.y0
    height = max(prev.y1 - prev.y0, 1)
    if is_title:
        return same_place and cur.y0 - prev.y1 < 0.9 * height and not ended and prev.bold == cur.bold
    short = prev.x1 < prev.right - 0.12 * max(prev.right - prev.x0, 1)
    if not same_place:  # cambio de página o de columna
        return not ended and (starts_lower or not short)
    if cur.y0 - prev.y1 > 0.9 * height:
        return not ended and starts_lower
    if re.match(r"^[—–\-]\s?[\w¿¡]", cur.text) and (ended or short):
        return False  # raya de diálogo
    if ended and 0.8 * cur.size < cur.x0 - prev.x0 < 6 * cur.size:
        return False  # sangría de comienzo de párrafo
    if short:
        return starts_lower
    return True


def join_text(a: str, b: str, hyphenated: set[str]) -> str:
    if a.endswith("\u00ad"):
        return a[:-1] + b
    match = re.search(r"(\w+)-$", a)
    if match and b[:1].isalpha():
        tail = re.match(r"\w+", b)
        whole = f"{match.group(1)}-{tail.group(0)}".casefold() if tail else ""
        # "franco-argentino" conserva el guion si el libro lo escribe así en otro lado.
        if b[0].isupper() or whole in hyphenated:
            return a + b
        return a[:-1] + b
    return f"{a} {b}"


def build_paragraphs(lines: list[Line], body: float) -> list[Paragraph]:
    set_right_edges(lines)
    hyphenated = {m.casefold() for l in lines for m in re.findall(r"\b\w+-\w+\b", l.text)}
    result: list[Paragraph] = []
    prev: Line | None = None
    for line in lines:
        if prev and result and joins(prev, line, body):
            result[-1].text = join_text(result[-1].text, line.text, hyphenated)
        else:
            result.append(Paragraph(line.text, line.page, line.size, line.bold))
        prev = line
    for p in result:
        p.text = p.text.replace("\u00ad", "")
    return merge_chapter_numbers(result)


def merge_chapter_numbers(items: list[Paragraph]) -> list[Paragraph]:
    """Une "1" + "CAPÍTULO" (o al revés) y descarta números sueltos."""
    number = re.compile(r"^(\d{1,3}|[IVXLC]{1,7})\.?$")
    word = re.compile(r"^cap[ií]tulo$", re.I)
    out: list[Paragraph] = []
    skip = False
    for i, p in enumerate(items):
        if skip:
            skip = False
            continue
        if word.match(p.text):
            after = items[i + 1] if i + 1 < len(items) else None
            if out and out[-1].page == p.page and number.match(out[-1].text):
                value = out.pop().text
            elif after and after.page == p.page and number.match(after.text):
                value, skip = after.text, True
            else:
                out.append(p)
                continue
            out.append(Paragraph(f"Capítulo {value.rstrip('.')}", p.page, p.size, p.bold))
        else:
            out.append(p)
    # Un número solo en su renglón es el de una viñeta, una figura o una lista
    # rota: leído en voz alta no dice nada. Los de cuatro cifras pueden ser años.
    return [p for p in out if not re.match(r"^\W*\d{0,3}\W*$", p.text)]


# ---------------------------------------------------------------- principal --

def body_font_size(pages: list[list[Line]]) -> float:
    sizes: Counter[float] = Counter()
    for lines in pages:
        for line in lines:
            sizes[round(line.size * 2) / 2] += len(line.text)
    return sizes.most_common(1)[0][0] if sizes else 11.0


def is_scanned(chars: int, pages: int, image_pages: int) -> bool:
    if chars < 40:
        return True
    return chars / pages < 30 and image_pages >= pages * 0.5


def read_pdf(path: Path, password: str | None = None, fallback_title: str = "") -> Document:
    doc = open_pdf(path, password)
    try:
        raw: list[list[Line]] = []
        heights: list[float] = []
        image_only = image_pages = 0
        for i in range(len(doc)):
            try:
                page = doc[i]
                lines = order_columns(page_lines(page, i), page.rect.width)
                has_image = bool(page.get_images())
                height = page.rect.height
            except Exception:  # una página rota no tiene que tirar todo el libro
                lines, has_image, height = [], False, 800.0
            image_pages += has_image
            image_only += has_image and sum(len(l.text) for l in lines) < 20
            raw.append(lines)
            heights.append(height)
        text = "".join(l.text for lines in raw for l in lines)
        if is_scanned(len(text), len(doc), image_pages):
            raise PdfError(
                "escaneado",
                "Este PDF no tiene texto: las páginas son imágenes (está escaneado). "
                "Por ahora la app no puede leerlo. Buscá otra versión del libro con texto "
                "que se pueda seleccionar.",
            )
        if text.count("\ufffd") > len(text) * 0.1:
            raise PdfError("ilegible", "El texto de este PDF está codificado de una forma que no se puede leer. "
                                       "Probá con otra versión del libro.")
        warnings = []
        if image_only > 1 and image_only >= len(doc) * 0.05:
            warnings.append(f"{image_only} de {len(doc)} páginas son imágenes sin texto y no se van a leer.")
        body = body_font_size(raw)
        clean = remove_running_lines(raw, heights, body)
        paragraphs = build_paragraphs([l for lines in clean for l in lines], body)
        meta = doc.metadata or {}
        title = clean_inline(meta.get("title") or "")
        if len(title) < 3 or re.search(r"\.(docx?|pdf|indd|qxd|rtf|odt)$|^(untitled|sin t[ií]tulo|microsoft word)", title, re.I):
            title = fallback_title or "Libro sin título"
        author = clean_inline(meta.get("author") or "")
        if author.casefold() in {"anonymous", "unknown", "user", "usuario", "admin", "administrador"}:
            author = ""
        toc = [(lvl, clean_inline(t), max(p - 1, 0)) for lvl, t, p in doc.get_toc() if clean_inline(t)]
        return Document(title, author, len(doc), paragraphs, toc, body, dict(enumerate(raw)), warnings)
    finally:
        doc.close()


def save_cover(path: Path, dest: Path, password: str | None = None) -> None:
    """Guarda la primera página como portada JPG."""
    doc = open_pdf(path, password)
    try:
        page = doc[0]
        zoom = 900 / max(page.rect.width, page.rect.height, 1)
        page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(dest, jpg_quality=82)
    finally:
        doc.close()


def save_unlocked(path: Path, dest: Path, password: str | None) -> None:
    """Copia el PDF sin contraseña, para no tener que guardarla."""
    doc = open_pdf(path, password)
    try:
        doc.save(dest, encryption=pymupdf.PDF_ENCRYPT_NONE)
    finally:
        doc.close()
