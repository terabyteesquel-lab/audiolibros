import pytest

from app import cloud, config
from app.library import Library


@pytest.fixture
def setup(tmp_path, novel):
    drive = tmp_path / "Mi unidad"
    drive.mkdir()
    config.save_settings({"cloud": str(drive)})
    root = tmp_path / "libros"
    root.mkdir()
    book = Library(root).create(novel, "Ñandú.pdf", None, "2026")
    for n, chapter in enumerate(book.chapters, 1):
        chapter["file"] = f"0{n} - Capítulo {n}.mp3"
        (book.folder / chapter["file"]).write_bytes(bytes(100 * n))
    yield book, drive / "Audiolibros"
    config.save_settings({"cloud": ""})


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_copia_y_se_mantiene_al_dia(setup):
    book, base = setup
    assert not cloud.up_to_date(book)
    cloud.save(book)
    assert cloud.up_to_date(book)
    assert names(base / "Ñandú") == ["01 - Capítulo 1.mp3", "02 - Capítulo 2.mp3", "03 - Capítulo 3.mp3", "portada.jpg"]
    (base / "Ñandú" / "ajeno.txt").write_text("de otra persona")
    book.chapters[2]["include"] = False
    book.data["title"] = "Otro nombre"
    cloud.save(book)
    assert names(base / "Otro nombre") == ["01 - Capítulo 1.mp3", "02 - Capítulo 2.mp3", "portada.jpg"]
    assert names(base / "Ñandú") == ["ajeno.txt"], "no se borra lo que no puso la app"


def test_no_pisa_una_carpeta_que_ya_existia(setup):
    book, base = setup
    (base / "Ñandú").mkdir(parents=True)
    cloud.save(book)
    cloud.save(book)
    assert names(base) == ["Ñandú", "Ñandú (2)"] and names(base / "Ñandú") == []


def test_drive_cerrado_no_arruina_el_libro(setup):
    book, base = setup
    config.save_settings({"cloud": str(base / "no existe")})
    cloud.save_if_enabled(book)
    assert "Google Drive no está abierto" in book.data["cloud_error"]


def test_sin_cuenta_elegida_no_hace_nada(setup):
    book, base = setup
    config.save_settings({"cloud": ""})
    cloud.save_if_enabled(book)
    assert not base.exists() and "cloud" not in book.data
