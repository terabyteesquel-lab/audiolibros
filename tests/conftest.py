import asyncio
import functools
import os
import re
import subprocess
import tempfile
from pathlib import Path

# Antes de importar la app: las pruebas nunca tocan la biblioteca de verdad.
os.environ["AUDIOLIBROS_DATOS"] = tempfile.mkdtemp(prefix="audiolibros-pruebas-")

import pymupdf
import pytest

from app import audio
from app.voice import OfflineError, Sentence, VoiceError

PROSE = (
    "El relojero abrió la puerta del taller y encontró la nieve apilada contra el umbral. "
    "Nadie había pasado por ahí en toda la noche. Encendió la estufa, puso el agua y se sentó a esperar. "
    "¿Quién podía necesitar un reloj con semejante frío? "
)


def write_pdf(path: Path, pages: list[list[tuple]], toc=None, **save) -> Path:
    """Cada página es una lista de (x, y, tamaño, texto)."""
    doc = pymupdf.open()
    for items in pages:
        page = doc.new_page(width=420, height=595)
        for x, y, size, text in items:
            page.insert_text((x, y), text, fontsize=size)
    if toc:
        doc.set_toc(toc)
    doc.save(path, **save)
    return path


def wrap(text: str, width: int = 60) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return lines + [current]


def prose_lines(n: int, y: int = 110, text: str = PROSE) -> list[tuple]:
    lines = wrap(text * 6)[:n]
    return [(50, y + i * 15, 11, line) for i, line in enumerate(lines)]


@pytest.fixture
def pdf(tmp_path):
    return lambda pages, toc=None, name="libro.pdf", **save: write_pdf(tmp_path / name, pages, toc, **save)


@pytest.fixture
def novel(pdf):
    """Tres capítulos con encabezado y número de página."""
    pages = []
    for chapter in range(1, 4):
        for part in range(2):
            items = [(50, 30, 9, "El relojero de la nieve"), (205, 575, 9, str(len(pages) + 1))]
            if part == 0:
                items.append((50, 90, 20, f"Capítulo {chapter}"))
            pages.append(items + prose_lines(26, text=f"Página {chapter}{part} de la historia. {PROSE}"))
    return pdf(pages)


@functools.cache
def tone() -> bytes:
    """Diez minutos de tono, que se hacen una sola vez y después se recortan."""
    return subprocess.run([
        audio.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=24000:duration=600",
        "-b:a", "48k", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "-"], check=True, capture_output=True).stdout


class FakeEngine:
    """Voz de mentira: un tono que dura lo que duraría la lectura."""

    voices = {"es-AR-ElenaNeural": "Elena", "es-AR-TomasNeural": "Tomás"}

    def __init__(self):
        self.calls: list[str] = []
        self.fail: list[Exception] = []   # errores que da antes de funcionar
        self.block_after: int | None = None  # se cuelga después de tantos pedidos

    async def synthesize(self, text, voice, rate, dest):
        if self.fail:
            raise self.fail.pop(0)
        if self.block_after is not None and len(self.calls) >= self.block_after:
            await asyncio.sleep(3600)
        self.calls.append(text)
        sentences, clock = [], 0.0
        for paragraph in text.split("\n"):
            for sentence in audio.split_sentences(paragraph):
                sentences.append(Sentence(sentence, clock))
                clock += len(re.findall(r"\w", sentence)) / 27 + 0.02
        # MP3 de 48 kbps a 24 kHz: cada cuadro son 144 bytes y 0,024 segundos.
        dest.write_bytes(tone()[: 144 * max(20, round(clock / 0.024))])
        return sentences


@pytest.fixture
def engine():
    return FakeEngine()


@pytest.fixture
def errors():
    return {"offline": lambda: OfflineError("Sin internet."), "service": lambda: VoiceError("Falló.")}
