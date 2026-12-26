"""Los libros en el disco: una carpeta por libro, con `libro.json` adentro."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import uuid
from pathlib import Path

from . import audio, config
from .chapters import split_chapters
from .pdf_text import read_pdf, save_cover, save_unlocked

WORK = ".trabajo"  # textos y fragmentos: nada que haya que mirar a mano
RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)


def safe_name(name: str, limit: int = 80) -> str:
    """Nombre válido en Windows. Los acentos y las eñes se quedan."""
    name = re.sub(r'\s*[:/\\|]\s*', " - ", name)
    name = re.sub(r'[<>"?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", " ", name)[:limit].strip(" .-")
    if not name or RESERVED.match(name):
        name = f"Libro {name}".strip()
    return name


class Book:
    def __init__(self, folder: Path):
        self.folder = folder
        self.work = folder / WORK
        self.lock = threading.RLock()
        self.data: dict = json.loads((folder / "libro.json").read_text(encoding="utf-8"))

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def chapters(self) -> list[dict]:
        return self.data["chapters"]

    @property
    def included(self) -> list[dict]:
        return [c for c in self.chapters if c["include"]]

    @property
    def cover(self) -> Path:
        return self.folder / "portada.jpg"

    def save(self) -> None:
        with self.lock:
            config.write_json(self.folder / "libro.json", self.data)

    def chapter(self, chapter_id: str) -> dict:
        return next(c for c in self.chapters if c["id"] == chapter_id)

    def text(self, chapter: dict) -> str:
        return (self.work / "textos" / f"{chapter['id']}.txt").read_text(encoding="utf-8")

    def set_text(self, chapter: dict, text: str) -> None:
        (self.work / "textos" / f"{chapter['id']}.txt").write_text(text, encoding="utf-8")
        chapter["chars"] = len(text)
        chapter["estimate"] = round(audio.estimate_seconds(text))

    # -- estado del audio ----------------------------------------------------

    def signature(self, chapter: dict) -> str:
        """Cambia si cambian el texto, la voz o la velocidad: ahí hay que rehacer."""
        key = f"{self.data['voice']}|{self.data['rate']}|{self.text(chapter)}"
        return hashlib.sha256(key.encode()).hexdigest()[:20]

    def audio_path(self, chapter: dict) -> Path | None:
        path = self.folder / chapter["file"] if chapter.get("file") else None
        return path if path and path.exists() else None

    def is_done(self, chapter: dict) -> bool:
        return self.audio_path(chapter) is not None and chapter.get("signature") == self.signature(chapter)

    def chunk_path(self, chunk: str) -> Path:
        """El nombre sale del contenido: si el fragmento ya está, no se vuelve a pedir."""
        key = f"{self.data['voice']}|{self.data['rate']}|{chunk}"
        return self.work / "fragmentos" / f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.mp3"

    def drop_audio(self, chapter: dict) -> None:
        if path := self.audio_path(chapter):
            path.unlink()
        for key in ("file", "signature", "duration"):
            chapter.pop(key, None)

    def organize(self) -> None:
        """Deja los MP3 con el número, el nombre y las etiquetas que corresponden."""
        with self.lock:
            for chapter in self.chapters:
                if not chapter["include"]:
                    self.drop_audio(chapter)
            included = self.included
            width = max(2, len(str(len(included))))
            moves = []
            for n, chapter in enumerate(included, 1):
                path = self.audio_path(chapter)
                if not path:
                    continue
                name = f"{n:0{width}d} - {safe_name(chapter['title'])}.mp3"
                stamp = [chapter["title"], self.data["title"], self.data["author"], n, len(included)]
                if path.name != name or chapter.get("tags") != stamp:
                    moves.append((chapter, path, name, stamp))
            # En dos pasos, para que dos capítulos puedan intercambiar nombres.
            # El nombre intermedio se guarda: si se corta acá, el audio no se pierde.
            for chapter, path, name, _ in moves:
                if path.name != name:
                    temp = path.with_name(f"~{chapter['id']}.mp3")
                    config.replace_file(path, temp)
                    chapter["file"] = temp.name
            self.save()
            for chapter, _, name, stamp in moves:
                path = self.folder / chapter["file"]
                audio.write_tags(path, title=stamp[0], book=stamp[1], author=stamp[2],
                                 number=stamp[3], total=stamp[4], cover=self.cover)
                if path.name != name:
                    config.replace_file(path, self.folder / name)
                    chapter["file"] = name
                chapter["tags"] = stamp
            self.save()

    def clear_chunks(self) -> None:
        shutil.rmtree(self.work / "fragmentos", ignore_errors=True)

    def summary(self) -> dict:
        d = self.data
        done = [c for c in self.included if self.audio_path(c)]
        return {
            "id": d["id"], "title": d["title"], "author": d["author"], "status": d["status"],
            "chapters": len(self.included), "done": len(done),
            "duration": sum(c.get("duration", 0) for c in done),
            "position": d.get("position"), "created": d["created"], "error": d.get("error", ""),
        }

    def detail(self) -> dict:
        rate = 1 + self.data["rate"] / 100
        return self.summary() | {
            "folder": str(self.folder), "voice": self.data["voice"], "rate": self.data["rate"],
            "pages": self.data["pages"], "method": self.data["method"], "warnings": self.data["warnings"],
            "list": [{
                "id": c["id"], "title": c["title"], "include": c["include"], "chars": c["chars"],
                "minutes": c.get("estimate", c["chars"] / 12) / 60 / rate, "ready": self.audio_path(c) is not None,
                "current": self.is_done(c), "duration": c.get("duration", 0),
            } for c in self.chapters],
        }


class Library:
    def __init__(self, root: Path):
        self.root = root
        self.books: dict[str, Book] = {}
        for file in root.glob("*/libro.json"):
            try:
                book = Book(file.parent)
                self.books[book.id] = book
            except (OSError, ValueError, KeyError):
                continue  # una carpeta rota no impide abrir las demás

    def create(self, pdf: Path, filename: str, password: str | None, created: str) -> Book:
        """Lee el PDF y recién si se pudo leer crea la carpeta del libro."""
        doc = read_pdf(pdf, password, fallback_title=Path(filename).stem.replace("_", " ").strip())
        chapters, method = split_chapters(doc)
        base = safe_name(doc.title)
        folder, n = self.root / base, 2
        while folder.exists():
            folder, n = self.root / f"{base} ({n})", n + 1
        settings = config.load_settings()
        try:
            (folder / WORK / "textos").mkdir(parents=True)
            save_unlocked(pdf, folder / WORK / "original.pdf", password)
            save_cover(pdf, folder / "portada.jpg", password)
            listed = []
            for n, chapter in enumerate(chapters, 1):
                item = {"id": f"c{n:03d}", "title": chapter.title, "include": chapter.include, "chars": len(chapter.text),
                        "estimate": round(audio.estimate_seconds(chapter.text))}
                (folder / WORK / "textos" / f"{item['id']}.txt").write_text(chapter.text, encoding="utf-8")
                listed.append(item)
            config.write_json(folder / "libro.json", {
                "id": uuid.uuid4().hex[:12], "title": doc.title, "author": doc.author, "pages": doc.pages,
                "created": created, "status": "revision", "method": method, "warnings": doc.warnings,
                "voice": settings["voice"], "rate": settings["rate"], "chapters": listed,
            })
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)  # la acabamos de crear nosotros
            raise
        book = Book(folder)
        self.books[book.id] = book
        return book

    def delete(self, book: Book) -> None:
        shutil.rmtree(book.folder)
        del self.books[book.id]
