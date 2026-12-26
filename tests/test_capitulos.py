import re

from conftest import PROSE, prose_lines

from app.audio import estimate_seconds
from app.chapters import split_chapters, split_parts
from app.pdf_text import Paragraph, read_pdf


def chapters(path):
    return split_chapters(read_pdf(path))


def test_por_indice_del_pdf(pdf):
    pages = [[(50, 90, 18, t), *prose_lines(15)] for t in ("La llegada", "El invierno", "La partida")]
    found, method = chapters(pdf(pages, toc=[[1, "La llegada", 1], [1, "El invierno", 2], [1, "La partida", 3]]))
    assert method == "indice"
    assert [c.title for c in found] == ["La llegada", "El invierno", "La partida"]
    assert all(c.text.startswith(c.title) for c in found)


def test_por_titulos(novel):
    found, method = chapters(novel)
    assert method == "titulos"
    assert [c.title for c in found] == ["Capítulo 1", "Capítulo 2", "Capítulo 3"]
    for n, c in enumerate(found, 1):
        assert re.findall(r"Página (\d)\d", c.text) and set(re.findall(r"Página (\d)\d", c.text)) == {str(n)}


def test_titulo_debajo_del_numero(pdf):
    pages = [[(50, 90, 16, f"CAPÍTULO {n}"), (50, 125, 22, t), *prose_lines(15, y=170)]
             for n, t in (("I", "La llegada"), ("II", "El invierno"))]
    found, _ = chapters(pdf(pages))
    assert [c.title for c in found] == ["CAPÍTULO I: La llegada", "CAPÍTULO II: El invierno"]


def test_por_indice_impreso_y_no_lo_lee(pdf):
    names = ["La llegada", "El invierno", "La partida"]
    index = [(50, 60, 18, "Índice")] + [
        item for i, t in enumerate(names) for item in ((50, 120 + 25 * i, 11, t), (350, 120 + 25 * i, 11, str(i + 2)))]
    found, method = chapters(pdf([index] + [[(50, 90, 18, t), *prose_lines(15)] for t in names]))
    assert method == "impreso"
    assert [c.title for c in found] == names
    assert "Índice" not in "".join(c.text for c in found)


def test_sin_capitulos_divide_en_partes(pdf):
    found, method = chapters(pdf([prose_lines(28) for _ in range(3)]))
    assert method == "partes" and len(found) == 1


def test_partes_de_media_hora():
    items = [Paragraph(PROSE.strip(), n, 11) for n in range(400)]
    parts = split_parts(items)
    minutes = [estimate_seconds(p.text) / 60 for p in parts]
    assert len(parts) > 2 and all(24 < m < 36 for m in minutes)
    assert "\n\n".join(p.text for p in parts) == "\n\n".join(i.text for i in items)


def test_mencionar_un_capitulo_no_abre_uno_nuevo(pdf):
    pages = [[(50, 90, 18, f"Capítulo {n}"), *prose_lines(10),
              (50, 300, 11, "Capítulo 1 fue el que más le costó escribir, según contó años después en una carta.")] for n in (1, 2)]
    assert len(chapters(pdf(pages))[0]) == 2
