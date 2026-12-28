"""Corta el texto en fragmentos, une los audios y pone las etiquetas del MP3."""

from __future__ import annotations

import re
import subprocess
import uuid
from collections.abc import Iterable
from pathlib import Path

import imageio_ffmpeg
from mutagen.id3 import APIC, ID3, TALB, TCON, TIT2, TLAN, TPE1, TRCK
from mutagen.mp3 import MP3

from .archivos import discard, replace_file
from .voice import Sentence, is_slow

SAMPLE_RATE = 24_000  # la calidad en que entrega el audio el servicio
BYTES_PER_SECOND = SAMPLE_RATE * 2
# La voz ya hace ~1 s entre oraciones; esto se SUMA entre párrafos.
PARAGRAPH_PAUSE = 0.35
MAX_CHARS = 2400  # unos 3 minutos: pocas conexiones y poco que rehacer si se corta
SLOW_CHARS = 700  # con las voces lentas, un pedido más largo no entra en los 5 minutos que da la nube
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ABBREVIATIONS = re.compile(
    r"\b(?:sr|sra|srta|dr|dra|lic|ing|prof|gral|cnel|ud|uds|vd|etc|p[aá]g|cap|art|n[uú]m|av|depto|"
    r"ej|vol|ed|fig|aprox|tel|[a-záéíóúñ])\.$", re.I)


# ------------------------------------------------------------------- texto --

def split_sentences(paragraph: str) -> list[str]:
    parts = re.split(r"(?<=[.!?…])([\"'»”’)\]]*)\s+(?=[\"'«“‘(\[¿¡—–-]*[A-ZÁÉÍÓÚÜÑ0-9])", paragraph)
    # re.split devuelve texto, cierre, texto, cierre… se vuelve a unir el cierre.
    raw = [parts[i] + (parts[i + 1] if i + 1 < len(parts) else "") for i in range(0, len(parts), 2)]
    sentences: list[str] = []
    for piece in raw:
        if sentences and ABBREVIATIONS.search(sentences[-1]):
            sentences[-1] += " " + piece
        else:
            sentences.append(piece)
    return [s.strip() for s in sentences if s.strip()]


def split_long(sentence: str, limit: int) -> list[str]:
    """Oración más larga que un fragmento (rarísimo): corta en coma o espacio."""
    pieces = []
    while len(sentence) > limit:
        cut = max(sentence.rfind(mark, limit // 2, limit) for mark in (";", ",", ":"))
        if cut < 0:
            cut = sentence.rfind(" ", 1, limit)
        cut = cut + 1 if cut > 0 else limit
        pieces.append(sentence[:cut].strip())
        sentence = sentence[cut:].strip()
    return pieces + [sentence] if sentence else pieces


def speakable(text: str) -> bool:
    return bool(re.search(r"[^\W_]", text))


def chunk_limit(voice: str) -> int:
    return min(SLOW_CHARS, MAX_CHARS) if is_slow(voice) else MAX_CHARS


def split_chunks(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Fragmentos que terminan siempre en fin de párrafo o de oración.

    Adentro, los párrafos van separados por un salto de línea. Un fragmento que
    termina en "\\n" cierra párrafo (lleva pausa); si no, el párrafo sigue.
    """
    chunks: list[str] = []
    current = ""
    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n|\n", text)]
    for paragraph in (p for p in paragraphs if speakable(p)):
        if len(current) + len(paragraph) + 1 <= limit:
            current += paragraph + "\n"
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(paragraph) < limit:
            current = paragraph + "\n"
            continue
        for sentence in split_sentences(paragraph):
            for piece in split_long(sentence, limit - 1):
                if current and len(current) + len(piece) + 1 >= limit:
                    chunks.append(current.strip())
                    current = ""
                current = f"{current} {piece}".strip()
        current += "\n"
    if current:
        chunks.append(current)
    return chunks


def estimate_seconds(text: str) -> float:
    """Cuánto va a durar leído a velocidad normal. Los números salen de medir
    audio real de Elena; contar sólo letras falla en los diálogos cortos."""
    paragraphs = [p for p in text.split("\n") if speakable(p)]
    sentences = sum(len(split_sentences(p)) for p in paragraphs)
    return len(text) / 16.5 + 0.95 * sentences + PARAGRAPH_PAUSE * len(paragraphs)


def paragraph_starts(chunk: str, sentences: list[Sentence]) -> list[float]:
    """Segundos en que empieza cada párrafo del fragmento, menos el primero."""
    def count(text: str) -> int:
        return len(re.findall(r"[^\W_]", text))

    ends, total = set(), 0
    for paragraph in chunk.strip().split("\n")[:-1]:
        total += count(paragraph)
        ends.add(total)
    starts, spoken = [], 0
    for sentence, following in zip(sentences, sentences[1:]):
        spoken += count(sentence.text)
        if spoken in ends:
            starts.append(round(following.start, 3))
    return starts


# ------------------------------------------------------------------- audio --

def ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def decode(path: Path) -> bytes:
    done = subprocess.run(
        [ffmpeg(), "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
        capture_output=True, creationflags=NO_WINDOW)
    if done.returncode or not done.stdout:
        raise ValueError("Fragmento de audio dañado.")
    return done.stdout


def duration(path: Path) -> float:
    return MP3(path).info.length


def plausible(chunk: str, seconds: float, rate: int) -> bool:
    """¿El audio dura lo que tiene que durar? Detecta audios cortados."""
    letters = len(re.findall(r"[^\W_]", chunk))
    return seconds > 0.3 and seconds > letters / (30 * (1 + rate / 100))


def silence(seconds: float) -> bytes:
    return bytes(int(seconds * SAMPLE_RATE) * 2)


def join_chunks(parts: Iterable[tuple[Path, list[float], bool]], dest: Path) -> float:
    """Une los fragmentos en un MP3 y devuelve su duración.

    Se unen como sonido sin comprimir y se comprime una sola vez: pegar MP3 uno
    detrás del otro deja un saltito en cada unión.
    """
    tmp = dest.with_name(f"{uuid.uuid4().hex}.tmp")
    encoder = subprocess.Popen(
        [ffmpeg(), "-v", "error", "-y", "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-i", "-",
         "-codec:a", "libmp3lame", "-b:a", "64k", "-f", "mp3", str(tmp)],
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    assert encoder.stdin
    total = 0
    try:
        for path, pauses, ends_paragraph in parts:
            pcm = decode(path)
            position = 0
            for second in pauses:
                cut = min(int(second * SAMPLE_RATE) * 2, len(pcm))
                encoder.stdin.write(pcm[position:cut])
                encoder.stdin.write(silence(PARAGRAPH_PAUSE))
                position = cut
            encoder.stdin.write(pcm[position:])
            total += len(pcm) + len(pauses) * len(silence(PARAGRAPH_PAUSE))
            if ends_paragraph:
                encoder.stdin.write(silence(PARAGRAPH_PAUSE))
                total += len(silence(PARAGRAPH_PAUSE))
        encoder.stdin.close()
        if encoder.wait():
            raise ValueError("ffmpeg no pudo armar el MP3.")
        length, expected = duration(tmp), total / BYTES_PER_SECOND
        if abs(length - expected) > 1:
            raise ValueError(f"El MP3 dura {length:.0f} s y tenía que durar {expected:.0f} s.")
        replace_file(tmp, dest)
        return length
    finally:
        if encoder.poll() is None:
            encoder.kill()
            encoder.wait()
        discard(tmp)


def write_tags(path: Path, *, title: str, book: str, author: str, number: int, total: int, cover: Path) -> None:
    tags = ID3()
    tags.add(TIT2(encoding=1, text=title))
    tags.add(TALB(encoding=1, text=book))
    tags.add(TPE1(encoding=1, text=author or "Autor desconocido"))
    tags.add(TRCK(encoding=0, text=f"{number}/{total}"))
    tags.add(TCON(encoding=0, text="Audiobook"))
    tags.add(TLAN(encoding=0, text="spa"))
    if cover.exists():
        tags.add(APIC(encoding=0, mime="image/jpeg", type=3, desc="", data=cover.read_bytes()))
    tags.save(path, v2_version=3)  # la versión que entienden Windows y Android
