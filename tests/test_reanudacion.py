import asyncio
import json
from pathlib import Path

import pytest
from mutagen.id3 import ID3

from app import audio
from app.library import Library, safe_name
from app.worker import Worker


@pytest.fixture
def make(tmp_path, novel, engine, monkeypatch):
    monkeypatch.setattr(audio, "MAX_CHARS", 700)
    monkeypatch.setattr(audio.split_chunks, "__defaults__", (700,))
    root = tmp_path / "biblioteca"
    root.mkdir()

    def build(create=True):
        library = Library(root)
        if create:
            library.create(novel, "Ñandú: ¿el relojero?.pdf", None, "2026-01-01T00:00:00")
        book = next(iter(library.books.values()))
        return library, book, Worker(library, engine, waits=(0.01,), gap=0)
    return build


async def until(condition, seconds=40):
    for _ in range(int(seconds / 0.02)):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("tardó demasiado")


def ended(book):
    return lambda: book.data["status"] in ("terminado", "error")


def all_chunks(book):
    return [c.strip() for ch in book.included for c in audio.split_chunks(book.text(ch))]


def test_cerrar_la_app_y_seguir(make, engine):
    async def first():
        _, book, worker = make()
        engine.block_after = 4
        worker.start(book)
        await until(lambda: len(list((book.work / "fragmentos").glob("*.mp3"))) == 4)
        await worker.shutdown()
        assert book.data["status"] == "generando", book.data["error"]

    async def second():
        engine.block_after = None
        _, book, worker = make(create=False)  # como si se abriera de nuevo
        worker.resume_all()
        await until(ended(book))
        return book

    asyncio.run(first())
    before = list(engine.calls)
    book = asyncio.run(second())
    assert book.data["status"] == "terminado", book.data["error"]
    assert len(before) == 4
    assert sorted(engine.calls) == sorted(all_chunks(book)), "algún fragmento se pidió dos veces o faltó"


def test_pausar_y_reanudar(make, engine):
    async def run():
        _, book, worker = make()
        engine.block_after = 2
        worker.start(book)
        await until(lambda: len(engine.calls) == 2 and len(list((book.work / "fragmentos").glob("*.mp3"))) == 2)
        await worker.stop(book, "pausado")
        assert book.data["status"] == "pausado" and worker.current is None
        engine.block_after = None
        worker.start(book)
        await until(ended(book))
        assert sorted(engine.calls) == sorted(all_chunks(book))
        assert not list(book.folder.glob("~*")) and not list(book.folder.glob("*.tmp"))
    asyncio.run(run())


def test_cancelar_borra_fragmentos_y_conserva_terminados(make, engine):
    async def run():
        _, book, worker = make()
        engine.block_after = len(audio.split_chunks(book.text(book.included[0]))) + 1
        worker.start(book)
        await until(lambda: book.included[0].get("tags") and len(engine.calls) == engine.block_after)
        await worker.stop(book, "cancelado")
        assert book.data["status"] == "cancelado"
        assert not (book.work / "fragmentos").exists()
        assert len(list(book.folder.glob("*.mp3"))) == 1
    asyncio.run(run())


def test_sin_internet_insiste_y_termina(make, engine, errors):
    async def run():
        _, book, worker = make()
        engine.fail = [errors["offline"]() for _ in range(30)]
        worker.start(book)
        await until(ended(book))
        assert book.data["status"] == "terminado"
    asyncio.run(run())


def test_servicio_roto_se_detiene_y_se_puede_reanudar(make, engine, errors):
    async def run():
        _, book, worker = make()
        engine.fail = [errors["service"]() for _ in range(8)]
        worker.start(book)
        await until(ended(book))
        assert book.data["status"] == "error" and "Reanudar" in book.data["error"]
        worker.start(book)
        await until(ended(book))
        assert book.data["status"] == "terminado"
    asyncio.run(run())


def test_corregir_un_capitulo_rehace_solo_ese(make, engine):
    async def run():
        _, book, worker = make()
        worker.start(book)
        await until(ended(book))
        engine.calls.clear()
        chapter = book.included[1]
        book.set_text(chapter, "Un texto nuevo y corto.")
        assert not book.is_done(chapter) and book.is_done(book.included[0])
        worker.start(book)
        await until(ended(book))
        assert engine.calls == ["Un texto nuevo y corto."]
        assert len(list(book.folder.glob("*.mp3"))) == 3
    asyncio.run(run())


def test_archivos_etiquetas_y_renombrar(make):
    async def run():
        _, book, worker = make()
        worker.start(book)
        await until(ended(book))
        names = sorted(p.name for p in book.folder.glob("*.mp3"))
        assert names == ["01 - Capítulo 1.mp3", "02 - Capítulo 2.mp3", "03 - Capítulo 3.mp3"]
        a, b, c = book.chapters
        a["title"], b["title"], c["include"] = "¿Quién? El ñandú: parte 1/2", "Capítulo 1", False
        book.data["author"] = "José Núñez"
        book.organize()
        assert sorted(p.name for p in book.folder.glob("*.mp3")) == ["01 - ¿Quién El ñandú - parte 1 - 2.mp3", "02 - Capítulo 1.mp3"]
        tags = ID3(book.folder / a["file"])
        assert str(tags["TIT2"]) == a["title"] and str(tags["TPE1"]) == "José Núñez"
        assert str(tags["TRCK"]) == "1/2" and str(tags["TALB"]) == book.data["title"]
        assert tags.getall("APIC")[0].data[:2] == b"\xff\xd8"
    asyncio.run(run())


def test_duracion_suma_las_pausas(make):
    async def run():
        _, book, worker = make()
        worker.start(book)
        await until(ended(book))
        for chapter in book.included:
            path = book.audio_path(chapter)
            assert abs(audio.duration(path) - chapter["duration"]) < 0.2
            assert audio.plausible(book.text(chapter), chapter["duration"], 0)
    asyncio.run(run())


def test_libro_sin_texto_no_genera_audio_vacio(make):
    async def run():
        _, book, worker = make()
        for chapter in book.chapters:
            book.set_text(chapter, " \n\n … ")
        worker.start(book)
        await until(ended(book))
        assert book.data["status"] == "error" and not list(book.folder.glob("*.mp3"))
    asyncio.run(run())


def test_corte_en_fin_de_oracion_sin_perder_texto(novel):
    paragraph = "El Dr. Núñez llegó a las 8. «¿Y ahora?», preguntó. —Nada —dijo ella—. Siguieron viaje… Llovía. " * 40
    text = f"{paragraph}\n\nCorto.\n\n{paragraph}"
    chunks = audio.split_chunks(text, 500)
    assert all(len(c) <= 500 for c in chunks)
    assert all(c.rstrip()[-1] in ".?!…»" and not c.rstrip().endswith("Dr.") for c in chunks)
    assert "".join("".join(chunks).split()) == "".join(text.split())
    assert sum(c.endswith("\n") for c in chunks) >= 2


@pytest.mark.parametrize("raw, expected", [
    ("Ñandú: ¿el último?", "Ñandú - ¿el último"), ("a/b\\c|d", "a - b - c - d"), ("CON", "Libro CON"),
    ("...", "Libro"), ("fin. ", "fin"), ('"<>*', "Libro")])
def test_nombres_validos_en_windows(tmp_path, raw, expected):
    name = safe_name(raw)
    assert name == expected
    (tmp_path / name).mkdir()
    assert (tmp_path / name).exists()
