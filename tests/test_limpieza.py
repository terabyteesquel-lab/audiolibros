import pymupdf
import pytest
from conftest import prose_lines

from app.pdf_text import PdfError, clean_inline, read_pdf


def full_text(path, **kw):
    return "\n\n".join(p.text for p in read_pdf(path, **kw).paragraphs)


def test_saca_encabezados_pies_y_numeros(pdf):
    pages = [[(50, 30, 9, "Título del libro" if n % 2 else "Nombre del autor"), (200, 575, 9, f"Página {n + 1}"),
              *prose_lines(20)] for n in range(8)]
    text = full_text(pdf(pages))
    assert "Título del libro" not in text and "Nombre del autor" not in text and "Página" not in text
    assert "El relojero abrió" in text


def test_conserva_titulos_de_capitulo_arriba_de_la_pagina(novel):
    text = full_text(novel)
    assert all(f"Capítulo {n}" in text for n in (1, 2, 3))
    assert "El relojero de la nieve" not in text


def test_une_renglones_y_palabras_cortadas(pdf):
    lines = ["La mañana estaba fría y el camino se había conver-", "tido en una pista de hielo que nadie se atrevía a",
             "cruzar sin ayuda.", ]
    text = full_text(pdf([[(50, 100 + i * 15, 11, l) for i, l in enumerate(lines)]]))
    assert text == "La mañana estaba fría y el camino se había convertido en una pista de hielo que nadie se atrevía a cruzar sin ayuda."


def test_conserva_el_guion_de_palabras_compuestas(pdf):
    lines = ["Era un tratado franco-argentino que firmaron en la ciudad.", "Mucho después otro acuerdo, también franco-",
             "argentino, lo reemplazó sin que nadie se enterara."]
    assert full_text(pdf([[(50, 100 + i * 15, 11, l) for i, l in enumerate(lines)]])).count("franco-argentino") == 2


def test_separa_parrafos_con_sangria(pdf):
    lines = [(50, "El primer párrafo ocupa dos renglones completos de la página"), (50, "y termina justo acá, contra el margen de la derecha, sí."),
             (68, "El segundo empieza con sangría y también tiene dos renglones"), (50, "que siguen un poco más.")]
    text = full_text(pdf([[(x, 100 + i * 15, 11, l) for i, (x, l) in enumerate(lines)]]))
    assert len(text.split("\n\n")) == 2


def test_une_parrafo_que_sigue_en_la_pagina_siguiente(pdf):
    a = [(50, 540, 11, "Salió corriendo hacia el puente de madera que cruzaba el")]
    b = [(50, 60, 11, "arroyo y no volvió a mirar atrás en todo el camino.")]
    assert "cruzaba el arroyo" in full_text(pdf([a, b]))


def test_dos_columnas_mezcladas(pdf):
    # El PDF guarda un renglón de cada columna, alternados: el caso difícil.
    left = [f"izquierda {n} texto de la nota" for n in range(12)]
    right = [f"derecha {n} texto de la nota" for n in range(12)]
    items = []
    for n in range(12):
        items += [(30, 100 + n * 15, 10, left[n]), (225, 100 + n * 15, 10, right[n])]
    text = full_text(pdf([items]))
    assert text.index("izquierda 11") < text.index("derecha 0")


def test_escaneado_avisa(tmp_path):
    doc = pymupdf.open()
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80))
    picture.clear_with(200)
    for _ in range(3):
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=picture)
    doc.save(tmp_path / "foto.pdf")
    with pytest.raises(PdfError) as error:
        read_pdf(tmp_path / "foto.pdf")
    assert error.value.code == "escaneado" and "escaneado" in error.value.message


def test_contrasena(pdf):
    path = pdf([prose_lines(10)], encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="ñandú", owner_pw="otra")
    for wrong in (None, "mala"):
        with pytest.raises(PdfError) as error:
            read_pdf(path, wrong)
        assert error.value.code == "clave"
    assert "relojero" in full_text(path, password="ñandú")


@pytest.mark.parametrize("content", [b"", b"esto no es un pdf", b"%PDF-1.7\nroto a la mitad"])
def test_danado(tmp_path, content):
    (tmp_path / "roto.pdf").write_bytes(content)
    with pytest.raises(PdfError) as error:
        read_pdf(tmp_path / "roto.pdf")
    assert error.value.code == "danado"


def test_caracteres_raros():
    assert clean_inline("el ﬁnal  del ﬂujo ______ , sí") == "el final del flujo, sí"
