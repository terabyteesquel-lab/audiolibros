"""Divide el libro en capítulos: índice del PDF, índice impreso, títulos o partes."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .audio import estimate_seconds
from .pdf_text import CHAPTER_WORD, Document, Paragraph, normalize_key

PART_MINUTES = 30

NAMED = re.compile(
    r"^(pr[oó]logo|ep[ií]logo|introducci[oó]n|prefacio|pre[aá]mbulo|conclusi[oó]n(?:es)?|"
    r"agradecimientos|ap[eé]ndice|anexo|posfacio|dedicatoria|nota del autor|nota de la autora)\b", re.I)
NUMBERED = re.compile(r"^\s*cap(?:[ií]tulo|\.)\s+(\d{1,3}|[ivxlc]+|[a-záéíóú]+)\b", re.I)
INDEX_TITLE = re.compile(r"^([ií]ndice|contenidos?|sumario|tabla de contenidos?)\b", re.I)
SKIP_BY_DEFAULT = re.compile(
    r"^([ií]ndice|contenidos?|sumario|tabla de contenidos?|cr[eé]ditos|copyright|p[aá]gina legal|"
    r"legales|portada|cubierta|contraportada)\b", re.I)


@dataclass
class Chapter:
    title: str
    text: str
    include: bool = True


def split_chapters(doc: Document) -> tuple[list[Chapter], str]:
    """Devuelve los capítulos y de dónde salieron."""
    items = doc.paragraphs
    for method, find in (("indice", from_pdf_toc), ("impreso", from_printed_index), ("titulos", from_headings)):
        starts = find(doc)
        if len(starts) >= 2:
            index_pages = printed_index_pages(doc) if method != "indice" else set()
            return build(items, starts, index_pages), method
    return split_parts(items), "partes"


def build(items: list[Paragraph], starts: list[tuple[int, str]], index_pages: set[int]) -> list[Chapter]:
    starts = sorted(dict(starts).items())  # si dos caen en el mismo lugar, queda uno
    chapters: list[Chapter] = []
    if starts[0][0] > 0:
        starts.insert(0, (0, "Comienzo"))
    for (begin, title), (end, _) in zip(starts, starts[1:] + [(len(items), "")]):
        text = "\n\n".join(p.text for p in items[begin:end] if p.page not in index_pages)
        if re.search(r"\w", text):
            chapters.append(Chapter(title[:120], text, not SKIP_BY_DEFAULT.match(title)))
    return chapters


# --------------------------------------------------------- índice del PDF --

def from_pdf_toc(doc: Document) -> list[tuple[int, str]]:
    if not doc.toc:
        return []
    # Se usa el primer nivel que tenga al menos tres entradas (hay libros cuyo
    # nivel 1 es sólo el título).
    level = next((lvl for lvl in sorted({e[0] for e in doc.toc})
                  if sum(e[0] <= lvl for e in doc.toc) >= 3), max(e[0] for e in doc.toc))
    starts = []
    for lvl, title, page in doc.toc:
        if lvl <= level:
            pos = locate(doc, title, page)
            if pos is not None:
                starts.append((pos, title))
    return starts


def locate(doc: Document, title: str, page: int) -> int | None:
    """Posición del título dentro de su página, o el comienzo de la página."""
    wanted = strip_number(title)
    first = None
    for i, p in enumerate(doc.paragraphs):
        if p.page < page:
            continue
        if first is None:
            first = i
        if p.page > page:
            break
        if wanted and same_title(p.text, wanted):
            return back_to_label(doc.paragraphs, i)
    return first


def strip_number(title: str) -> str:
    key = normalize_key(title)
    short = re.sub(r"^(?:cap(?:itulo)?\s+)?(?:\d{1,3}|[ivxlc]+)\s+(?=\w)", "", key)
    return short or key


def same_title(text: str, wanted: str) -> bool:
    if len(text) > 200:
        return False
    key = strip_number(text)
    return key == wanted or (len(wanted) > 8 and key.startswith(wanted) and len(key) < len(wanted) * 1.5)


def back_to_label(items: list[Paragraph], i: int) -> int:
    """Si arriba del título dice "Capítulo 4", el capítulo empieza ahí."""
    if i and items[i - 1].page == items[i].page and NUMBERED.match(items[i - 1].text) and len(items[i - 1].text) < 40:
        return i - 1
    return i


# -------------------------------------------------------- índice impreso --

def printed_index_pages(doc: Document) -> set[int]:
    """Páginas con el índice impreso: se saltean, nadie quiere oír una lista de números."""
    pages: set[int] = set()
    for page in range(min(doc.pages, 40)):
        lines = doc.raw_lines.get(page, [])
        headed = any(INDEX_TITLE.match(l.text) and len(l.text) < 40 for l in lines[:6])
        follows = page - 1 in pages
        if (headed or follows) and len(index_entries(doc, page)) >= 3:
            pages.add(page)
    return pages


def index_entries(doc: Document, page: int) -> list[tuple[str, int]]:
    """Lee filas "título ....... número" de una página."""
    rows: list[list] = []
    for line in sorted(doc.raw_lines.get(page, []), key=lambda l: l.y0):
        if rows and line.y0 < rows[-1][0].y0 + 0.6 * rows[-1][0].size:
            rows[-1].append(line)
        else:
            rows.append([line])
    entries = []
    for row in rows:
        pending = ""
        for line in sorted(row, key=lambda l: l.x0):
            if re.fullmatch(r"\d{1,4}", line.text):
                if pending:
                    entries.append((pending, int(line.text)))
                    pending = ""
                continue
            match = re.match(r"^(.*?\D)[\s.…]+(\d{1,4})$", line.text)
            if match and len(match.group(1).strip()) > 2:
                entries.append((f"{pending} {match.group(1)}".strip(" .…"), int(match.group(2))))
                pending = ""
            else:
                pending = f"{pending} {line.text}".strip()
    return entries


def from_printed_index(doc: Document) -> list[tuple[int, str]]:
    pages = printed_index_pages(doc)
    entries = [e for page in sorted(pages) for e in index_entries(doc, page)]
    if len(entries) < 3:
        return []
    starts: list[tuple[int, str]] = []
    after = max(pages)
    for title, number in entries:
        wanted = strip_number(title)
        found = [
            i for i, p in enumerate(doc.paragraphs)
            if p.page > after and (p.size > doc.body_size * 1.1 or p.bold) and same_title(p.text, wanted)
        ]
        if found:
            # El número impreso rara vez es el de la página del PDF, pero sirve
            # para elegir entre dos títulos iguales.
            best = min(found, key=lambda i: (abs(doc.paragraphs[i].page + 1 - number), i))
            starts.append((back_to_label(doc.paragraphs, best), label(doc, best)))
    return starts if len(starts) >= max(3, 0.6 * len(entries)) else []


def label(doc: Document, i: int) -> str:
    start = back_to_label(doc.paragraphs, i)
    text = doc.paragraphs[i].text
    return f"{doc.paragraphs[start].text}: {text}" if start != i else text


# ---------------------------------------------------------------- títulos --

def from_headings(doc: Document) -> list[tuple[int, str]]:
    items = doc.paragraphs
    skip = printed_index_pages(doc)
    starts: list[tuple[int, str]] = []
    numbered = 0
    for i, p in enumerate(items):
        if p.page in skip or len(p.text) > 120:
            continue
        stands_out = p.size > doc.body_size * 1.1 or p.bold or p.text.isupper()
        opens_page = i == 0 or items[i - 1].page != p.page
        is_number = bool(NUMBERED.match(p.text)) and not p.text.endswith((",", ";"))
        if is_number and (stands_out or opens_page or len(p.text) < 25):
            numbered += 1
            title = re.sub(r"\s+", " ", p.text).strip(" .")
            following = items[i + 1] if i + 1 < len(items) else None
            if (len(p.text) < 25 and following and following.page == p.page and len(following.text) < 100
                    and (following.size > doc.body_size * 1.1 or following.bold)):
                title = f"{title}: {following.text}"
            starts.append((i, title))
        elif stands_out and (NAMED.match(p.text) or (CHAPTER_WORD.match(p.text) and opens_page)) and len(p.text) < 60:
            starts.append((i, p.text))
    if numbered >= 2 or len(starts) >= 3:
        return starts
    return from_big_titles(doc, skip)


def from_big_titles(doc: Document, skip: set[int]) -> list[tuple[int, str]]:
    """Sin la palabra "capítulo": el tamaño de letra grande que más se repite."""
    items = doc.paragraphs
    total = sum(estimate_seconds(p.text) for p in items)
    by_size: dict[int, list[int]] = {}
    for i, p in enumerate(items):
        if p.size > doc.body_size * 1.25 and len(p.text) < 100 and p.page not in skip and re.search(r"[^\W\d]{2}", p.text):
            by_size.setdefault(round(p.size), []).append(i)
    for size in sorted(by_size, reverse=True):
        found = by_size[size]
        # Si salen más de uno cada dos minutos son subtítulos, no capítulos.
        if len(found) >= 3 and total / len(found) > 120:
            return [(i, items[i].text) for i in found]
    return []


# ----------------------------------------------------------------- partes --

def split_parts(items: list[Paragraph], minutes: float = PART_MINUTES) -> list[Chapter]:
    lengths = [estimate_seconds(p.text) for p in items]
    total = sum(lengths)
    count = max(1, round(total / (minutes * 60)))
    target = total / count  # partes parejas, sin una última de dos minutos
    parts: list[list[str]] = [[]]
    done = 0
    for p, seconds in zip(items, lengths):
        if parts[-1] and done >= target * len(parts) and len(parts) < count:
            parts.append([])
        parts[-1].append(p.text)
        done += seconds
    if len(parts) == 1:
        return [Chapter("Libro completo", "\n\n".join(parts[0]))]
    return [Chapter(f"Parte {n}", "\n\n".join(texts)) for n, texts in enumerate(parts, 1)]
