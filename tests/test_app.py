import io
import re
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import main, phone, updater


@pytest.fixture
def client(engine, monkeypatch):
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main.worker, "engine", engine)
    with TestClient(main.app) as c:
        yield c


def test_recorrido_completo(client, novel):
    with open(novel, "rb") as f:
        book = client.post("/api/libros", files={"file": ("Mi ñandú.pdf", f)}).json()
    url = f"/api/libros/{book['id']}"
    assert book["title"] == "Mi ñandú" and len(book["list"]) == 3
    client.put(url, json={"author": "José", "chapters": [{"id": "c002", "title": "Chau", "include": False}]})
    client.post(f"{url}/generar")
    for _ in range(300):
        book = client.get(url).json()
        if book["status"] in ("terminado", "error"):
            break
        time.sleep(0.1)
    assert book["status"] == "terminado" and book["done"] == 2
    part = client.get(f"{url}/audio/c001", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100
    client.put(f"{url}/posicion", json={"chapter": "c003", "seconds": 42.5})
    assert client.get(url).json()["position"] == {"chapter": "c003", "seconds": 42.5}

    phone._shared["secreto"] = main.library.books[book["id"]]
    visitor = TestClient(phone.app)
    assert "José" in visitor.get("/secreto").text
    names = zipfile.ZipFile(io.BytesIO(visitor.get("/secreto/zip").content)).namelist()
    assert "Mi ñandú/01 - Capítulo 1.mp3" in names and "Mi ñandú/portada.jpg" in names
    assert visitor.get("/otro").status_code == 404 and visitor.get("/api/estado").status_code == 404

    assert client.delete(url).json() == {"ok": True}
    assert client.get(url).status_code == 404


def test_pdf_malo_no_deja_carpeta(client):
    before = list(main.library.root.iterdir())
    answer = client.post("/api/libros", files={"file": ("x.pdf", b"nada")})
    assert answer.status_code == 422 and answer.json()["code"] == "danado"
    assert [p for p in main.library.root.iterdir() if p.name != ".temporal"] == [p for p in before if p.name != ".temporal"]


def test_otra_pagina_no_puede_manejar_la_app(client):
    assert client.post("/api/muestra", json={"voice": "x"}, headers={"Origin": "https://malo.example"}).status_code == 403
    assert client.get("/api/estado", headers={"Host": "malo.example"}).status_code == 403


def test_actualizar_sin_repositorio_avisa(client):
    client.put("/api/ajustes", json={"repository": ""})
    answer = client.get("/api/actualizacion")
    assert answer.status_code == 409 and "repositorio" in answer.json()["detail"]


def test_repositorio_acepta_la_direccion_completa(client):
    saved = client.put("/api/ajustes", json={"repository": "https://github.com/alguien/algo.git"}).json()
    assert saved["repository"] == "alguien/algo"
    assert client.put("/api/ajustes", json={"repository": "cualquier cosa"}).status_code == 422
    client.put("/api/ajustes", json={"repository": ""})


def test_comparar_versiones():
    assert updater.as_tuple("v1.10.0") > updater.as_tuple("1.9.3")
    assert not updater.as_tuple("1.0.0") > updater.as_tuple("1.0.0")
