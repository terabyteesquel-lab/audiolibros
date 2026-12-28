"""La versión en la nube, con un Drive de mentira y la voz simulada."""

import asyncio
import os
import tempfile
import time

os.environ.setdefault("NUBE_LOCAL", tempfile.mkdtemp(prefix="audiolibros-nube-"))
os.environ["PERMITIDOS"] = "yo@ejemplo.com"

import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

from nube import api, libros
from nube.convertir import Turn
from nube.datos import FirestoreStore, MemoryStore
from nube.drive import DiskDrive


@pytest.fixture(params=["memoria", "firestore"])
def cloud(request, tmp_path, engine, monkeypatch):
    if request.param == "firestore":
        if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
            pytest.skip("Hace falta el emulador de Firestore.")
        store = FirestoreStore()
        for uid, _ in store.list("usuarios"):
            for book_id, _ in store.list(f"usuarios/{uid}/libros"):
                store.delete(f"usuarios/{uid}/libros/{book_id}")
            store.delete(f"usuarios/{uid}")
    else:
        store = MemoryStore()
    drive = DiskDrive(tmp_path / "drive")
    monkeypatch.setattr(api, "_store", store)
    monkeypatch.setattr(api, "_local_drive", drive)
    monkeypatch.setattr(api, "engine", engine)
    monkeypatch.setattr(api, "kick", lambda *_: None)
    client = TestClient(api.app)
    client.store, client.drive, client.engine = store, drive, engine
    return client


def load(cloud, path, name="libro.pdf", password=""):
    data = path.read_bytes()
    url = cloud.post("/api/subidas", json={"name": name, "size": len(data)}).json()["url"]
    file_id = cloud.put(url, content=data).json()["id"]
    return cloud.post("/api/libros", json={"file": file_id, "name": name, "password": password}), file_id


def turn(cloud, book_id, **options):
    return asyncio.run(Turn(cloud.store, cloud.drive, cloud.engine, libros.book_path("local", book_id),
                            waits=(0, 0), **options).run())


def names(cloud):
    return sorted(name for name, _ in cloud.drive.names.values() if name.endswith(".mp3"))


def test_del_pdf_al_mp3(cloud, novel):
    book = load(cloud, novel)[0].json()
    assert len(book["list"]) == 3 and book["status"] == "revision"
    assert cloud.post(f"/api/libros/{book['id']}/generar").json()["status"] == "generando"
    assert turn(cloud, book["id"]) is False
    done = cloud.get(f"/api/libros/{book['id']}").json()
    assert done["status"] == "terminado" and done["done"] == 3 and all(c["current"] for c in done["list"])
    assert [n[:5] for n in names(cloud)] == ["01 - ", "02 - ", "03 - "]  # y ningún fragmento suelto
    file = cloud.drive.root / done["list"][1]["file"]
    tags = ID3(file)
    assert str(tags["TRCK"]) == "2/3" and tags.getall("APIC")
    assert abs(MP3(file).info.length - done["list"][1]["duration"]) < 0.2
    assert cloud.get(f"/api/libros/{book['id']}/portada").headers["content-type"] == "image/jpeg"


def test_una_tanda_corta_sigue_en_la_otra_sin_repetir(cloud, novel):
    book_id = load(cloud, novel)[0].json()["id"]
    cloud.post(f"/api/libros/{book_id}/generar")
    turns = 1
    while turn(cloud, book_id, turn=0.001 if turns % 2 else 190):
        turns += 1
        assert turns < 20
    asked = [c[0] if isinstance(c, tuple) else c for c in cloud.engine.calls]
    assert len(asked) == len(set(asked))
    assert cloud.get(f"/api/libros/{book_id}").json()["status"] == "terminado"


def test_dos_tandas_a_la_vez_no_se_pisan(cloud, novel):
    book_id = load(cloud, novel)[0].json()["id"]
    cloud.post(f"/api/libros/{book_id}/generar")
    path = libros.book_path("local", book_id)

    async def both():
        return await asyncio.gather(*(Turn(cloud.store, cloud.drive, cloud.engine, path, waits=(0,)).run() for _ in range(2)))

    assert asyncio.run(both()) == [False, False]
    assert len(names(cloud)) == 3


def test_pausar_frena_y_reanudar_termina(cloud, novel):
    book_id = load(cloud, novel)[0].json()["id"]
    cloud.post(f"/api/libros/{book_id}/generar")
    assert cloud.put(f"/api/libros/{book_id}", json={"title": "Otro"}).status_code == 409
    real, count = cloud.engine.synthesize, 0

    async def pausing(*args):
        nonlocal count
        count += 1
        if count == 2:
            await asyncio.to_thread(cloud.post, f"/api/libros/{book_id}/pausar")
        return await real(*args)

    cloud.engine.synthesize = pausing
    assert turn(cloud, book_id) is False
    assert cloud.get(f"/api/libros/{book_id}").json()["status"] == "pausado"
    assert turn(cloud, book_id) is False and count <= 4  # pausado no trabaja
    cloud.post(f"/api/libros/{book_id}/generar")
    turn(cloud, book_id)
    assert cloud.get(f"/api/libros/{book_id}").json()["done"] == 3


def test_cambiar_un_nombre_no_vuelve_a_pedir_voz(cloud, novel):
    book = load(cloud, novel)[0].json()
    path = f"/api/libros/{book['id']}"
    cloud.post(f"{path}/generar")
    turn(cloud, book["id"])
    before = len(cloud.engine.calls)
    first, second, _ = book["list"]
    changed = cloud.put(path, json={"chapters": [{"id": first["id"], "title": first["title"], "include": False},
                                                 {"id": second["id"], "title": "La carta", "include": True}]}).json()
    assert changed["done"] == 2 and not any(c["current"] for c in changed["list"])
    cloud.post(f"{path}/generar")
    turn(cloud, book["id"])
    assert len(cloud.engine.calls) == before
    assert names(cloud)[0] == "01 - La carta.mp3" and len(names(cloud)) == 2
    assert all(c["current"] for c in cloud.get(path).json()["list"][1:])


def test_corregir_el_texto_rehace_solo_ese_capitulo(cloud, novel):
    book = load(cloud, novel)[0].json()
    path = f"/api/libros/{book['id']}"
    cloud.post(f"{path}/generar")
    turn(cloud, book["id"])
    text = f"{path}/capitulos/{book['list'][0]['id']}/texto"
    cloud.put(text, json={"text": "Un texto nuevo."})
    assert cloud.get(text).json()["text"] == "Un texto nuevo."
    assert [c["current"] for c in cloud.get(path).json()["list"]] == [False, True, True]
    before = len(cloud.engine.calls)
    cloud.post(f"{path}/generar")
    turn(cloud, book["id"])
    assert len(cloud.engine.calls) == before + 1


def test_si_la_voz_falla_avisa_y_no_pierde_lo_hecho(cloud, novel):
    book_id = load(cloud, novel)[0].json()["id"]
    cloud.post(f"/api/libros/{book_id}/generar")

    async def broken(*_):
        raise api.VoiceError("El servicio de voz falló.")

    real, cloud.engine.synthesize = cloud.engine.synthesize, broken
    assert [turn(cloud, book_id) for _ in range(4)] == [True, True, True, False]
    book = cloud.get(f"/api/libros/{book_id}").json()
    assert book["status"] == "error" and "Reanudar" in book["error"]
    cloud.engine.synthesize = real
    cloud.post(f"/api/libros/{book_id}/generar")
    assert turn(cloud, book_id) is False


def test_las_voces_lentas_piden_pedazos_cortos(cloud, novel, monkeypatch):
    slow = "en-US-AvaMultilingualNeural"
    monkeypatch.setattr(cloud.engine, "voices", {slow: "Ava"})
    book = load(cloud, novel)[0].json()
    assert cloud.put(f"/api/libros/{book['id']}", json={"voice": slow}).status_code == 200
    cloud.post(f"/api/libros/{book['id']}/generar")
    assert turn(cloud, book["id"]) is False
    assert max(map(len, cloud.engine.calls)) <= 700
    assert cloud.get(f"/api/libros/{book['id']}").json()["status"] == "terminado"


def test_una_falla_al_final_de_la_tanda_no_frena_el_libro(cloud, novel, errors, monkeypatch):
    book = load(cloud, novel)[0].json()
    cloud.post(f"/api/libros/{book['id']}/generar")
    real, calls = cloud.engine.synthesize, []

    async def late(*args):
        calls.append(1)
        if len(calls) == 1:
            return await real(*args)
        await asyncio.sleep(1.5)  # se pasa del tiempo de la tanda y encima falla
        raise errors["service"]()

    monkeypatch.setattr(cloud.engine, "synthesize", late)
    assert turn(cloud, book["id"], turn=1) is True
    monkeypatch.setattr(cloud.engine, "synthesize", real)
    assert turn(cloud, book["id"]) is False
    assert cloud.get(f"/api/libros/{book['id']}").json()["status"] == "terminado"


def test_los_libros_van_de_a_uno(cloud, novel):
    first, second = (load(cloud, novel)[0].json()["id"] for _ in range(2))
    cloud.post(f"/api/libros/{first}/generar")
    assert cloud.post(f"/api/libros/{second}/generar").json()["status"] == "cola"
    cloud.post(f"/api/libros/{first}/pausar")
    assert cloud.get(f"/api/libros/{second}").json()["status"] == "generando"


def test_borrar_se_lleva_todo(cloud, novel):
    book_id = load(cloud, novel)[0].json()["id"]
    cloud.post(f"/api/libros/{book_id}/generar")
    turn(cloud, book_id)
    assert cloud.delete(f"/api/libros/{book_id}").json() == {"ok": True}
    assert [n for n, _ in cloud.drive.names.values()] == ["Audiolibros"]
    assert cloud.get(f"/api/libros/{book_id}").status_code == 404
    assert not cloud.store.list(f"{libros.book_path('local', book_id)}/textos")


def test_la_posicion_mas_nueva_gana(cloud, novel):
    book = load(cloud, novel)[0].json()
    path, chapter = f"/api/libros/{book['id']}", book["list"][0]["id"]
    now = time.time()
    cloud.put(f"{path}/posicion", json={"chapter": chapter, "seconds": 90, "at": now})
    cloud.put(f"{path}/posicion", json={"chapter": chapter, "seconds": 10, "at": now - 60})  # llegó tarde
    assert cloud.get(path).json()["position"]["seconds"] == 90


def test_pdf_con_clave_y_pdf_roto(cloud, pdf, tmp_path):
    import pymupdf
    from conftest import prose_lines
    locked = pdf([prose_lines(25)], encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="abc", owner_pw="abc")
    answer, file_id = load(cloud, locked)
    assert answer.status_code == 422 and answer.json()["code"] == "clave"
    again = cloud.post("/api/libros", json={"file": file_id, "name": "x.pdf", "password": "abc"})
    assert again.status_code == 200
    bad = tmp_path / "roto.pdf"
    bad.write_bytes(b"esto no es un pdf")
    answer, file_id = load(cloud, bad)
    assert answer.status_code == 422 and file_id not in cloud.drive.names


# --------------------------------------------------------------- seguridad --

@pytest.fixture
def real_login(monkeypatch):
    monkeypatch.setattr(api, "LOCAL", "")
    monkeypatch.setattr(api, "_store", MemoryStore())
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cliente")
    monkeypatch.setenv("DIRECCION", "https://libros.ejemplo")
    who = {"uid": "1", "email": "yo@ejemplo.com", "refresh": "permiso-secreto", "drive": True}
    monkeypatch.setattr(api.google, "finish_login", lambda *_: who)
    return TestClient(api.app, base_url="https://libros.ejemplo", follow_redirects=False), who


def enter(client):
    state = client.get("/api/entrar").headers["location"].split("state=")[1]
    return client.get(f"/api/vuelta?code=x&state={state}").headers["location"]


def test_sin_entrar_no_se_ve_nada(real_login):
    client, _ = real_login
    for path in ("estado", "llave", "libros/abc", "libros/abc/portada"):
        assert client.get(f"/api/{path}").status_code == 401
    assert client.post("/api/tarea").status_code == 403 and client.get("/api/repaso").status_code == 403


def test_entrar_guarda_el_permiso_cifrado(real_login):
    client, _ = real_login
    assert enter(client) == "/"
    assert client.get("/api/estado").json()["email"] == "yo@ejemplo.com"
    assert b"permiso-secreto" not in api.store().get("usuarios/1")["refresh"]


@pytest.mark.parametrize("change, reason", [({"email": "otro@ejemplo.com"}, "cuenta"), ({"email": ""}, "cuenta"),
                                            ({"drive": False}, "permiso")])
def test_no_entra_cualquiera(real_login, change, reason):
    client, who = real_login
    who |= change
    assert enter(client) == f"/#entrar/{reason}" and client.get("/api/estado").status_code == 401


def test_entrada_con_estado_ajeno_y_sesion_falsa(real_login):
    client, _ = real_login
    client.get("/api/entrar")
    assert client.get("/api/vuelta?code=x&state=otro").headers["location"] == "/#entrar/cancelado"
    client.cookies.set("sesion", api.sign("tarea", {"uid": "1"}, 60))
    assert client.get("/api/estado").status_code == 401


def test_otra_pagina_no_puede_dar_ordenes(real_login):
    client, _ = real_login
    enter(client)
    assert client.post("/api/salir", headers={"Origin": "https://malo.ejemplo"}).status_code == 403
