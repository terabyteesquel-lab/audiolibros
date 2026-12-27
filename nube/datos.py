"""La base de datos. Todo lo demás usa sólo estas operaciones.

`FirestoreStore` es la de verdad; `MemoryStore` hace lo mismo en memoria, para
las pruebas y para usar la app en la PC sin cuentas.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from collections.abc import Callable
from typing import Protocol

# Recibe el documento y devuelve los cambios, o None para no tocar nada.
Change = Callable[[dict], dict | None]


class Store(Protocol):
    def get(self, path: str) -> dict | None: ...
    def set(self, path: str, data: dict) -> None: ...
    def update(self, path: str, fields: dict) -> None: ...
    def delete(self, path: str) -> None: ...
    def list(self, collection: str) -> list[tuple[str, dict]]: ...
    def change(self, path: str, action: Change) -> dict | None:
        """Lee y escribe sin que otro proceso se meta en el medio. Devuelve los cambios hechos."""
        ...


class MemoryStore:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}
        self.lock = threading.RLock()

    def get(self, path: str) -> dict | None:
        with self.lock:
            return copy.deepcopy(self.docs.get(path))

    def set(self, path: str, data: dict) -> None:
        with self.lock:
            self.docs[path] = copy.deepcopy(data)

    def update(self, path: str, fields: dict) -> None:
        with self.lock:
            if path not in self.docs:
                raise KeyError(path)
            self.docs[path] |= copy.deepcopy(fields)

    def delete(self, path: str) -> None:
        with self.lock:
            self.docs.pop(path, None)

    def list(self, collection: str) -> list[tuple[str, dict]]:
        with self.lock:
            depth = collection.count("/") + 1
            return [(path.rsplit("/", 1)[1], copy.deepcopy(data)) for path, data in self.docs.items()
                    if path.startswith(collection + "/") and path.count("/") == depth]

    def change(self, path: str, action: Change) -> dict | None:
        with self.lock:
            data = self.get(path)
            changes = action(data) if data is not None else None
            if changes:
                self.update(path, changes)
            return changes


class FirestoreStore:
    def __init__(self) -> None:
        from google.cloud import firestore

        self.firestore = firestore
        if os.environ.get("FIRESTORE_EMULATOR_HOST"):
            self.db = firestore.Client(project="demo-audiolibros")
        else:
            from google.oauth2 import service_account

            info = json.loads(os.environ["FIREBASE_CLAVE"])
            self.db = firestore.Client(project=info["project_id"],
                                       credentials=service_account.Credentials.from_service_account_info(info))

    def get(self, path: str) -> dict | None:
        return self.db.document(path).get().to_dict()

    def set(self, path: str, data: dict) -> None:
        self.db.document(path).set(data)

    def update(self, path: str, fields: dict) -> None:
        self.db.document(path).update(fields)

    def delete(self, path: str) -> None:
        self.db.document(path).delete()

    def list(self, collection: str) -> list[tuple[str, dict]]:
        return [(doc.id, doc.to_dict()) for doc in self.db.collection(collection).stream()]

    def change(self, path: str, action: Change) -> dict | None:
        ref = self.db.document(path)

        @self.firestore.transactional
        def run(transaction):
            data = ref.get(transaction=transaction).to_dict()
            changes = action(data) if data is not None else None
            if changes:
                transaction.update(ref, changes)
            return changes

        return run(self.db.transaction(max_attempts=15))
