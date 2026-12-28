"""Motor de voz.

Es el ÚNICO archivo que conoce edge-tts. Para cambiar de motor alcanza con
escribir otra clase con `voices` y `synthesize`, y devolverla en `get_engine`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import aiohttp
import edge_tts
from edge_tts import exceptions as edge_errors


class VoiceError(Exception):
    """El servicio contestó mal."""


class OfflineError(VoiceError):
    """No hay conexión con el servicio."""


@dataclass
class Sentence:
    text: str
    start: float  # segundos


def is_slow(voice: str) -> bool:
    """Las voces nuevas tardan casi tanto como dura el audio; las argentinas, una quinta parte."""
    return "Multilingual" in voice


class VoiceEngine(Protocol):
    voices: dict[str, str]

    async def synthesize(self, text: str, voice: str, rate: int, dest: Path) -> list[Sentence]:
        """Escribe el audio en `dest` y devuelve en qué segundo empieza cada oración
        (lista vacía si el motor no lo sabe). `rate` es el cambio de velocidad en %."""
        ...


class EdgeEngine:
    # Las "Multilingual" son más nuevas pero no son argentinas. Andrew queda afuera: falló en 4 de 5 pruebas.
    voices = {"es-AR-ElenaNeural": "Elena (Argentina)", "es-AR-TomasNeural": "Tomás (Argentina)",
              "en-US-AvaMultilingualNeural": "Ava (mujer, voz nueva, tarda más)",
              "en-US-EmmaMultilingualNeural": "Emma (mujer, voz nueva, tarda más)",
              "en-US-BrianMultilingualNeural": "Brian (hombre, voz nueva, tarda más)"}

    async def synthesize(self, text: str, voice: str, rate: int, dest: Path) -> list[Sentence]:
        sentences: list[Sentence] = []
        size = 0
        try:
            async with asyncio.timeout(45 + len(text) / 18):
                speaker = edge_tts.Communicate(
                    text, voice, rate=f"{rate:+d}%", boundary="SentenceBoundary",
                    connect_timeout=15, receive_timeout=45)
                with open(dest, "wb") as f:
                    async for event in speaker.stream():
                        if event["type"] == "audio":
                            size += f.write(event["data"])
                        elif event["type"] == "SentenceBoundary":
                            sentences.append(Sentence(event["text"], event["offset"] / 10_000_000))
        except (aiohttp.ClientConnectionError, TimeoutError, ConnectionError) as exc:
            raise OfflineError("No hay conexión con el servicio de voz.") from exc
        except (aiohttp.ClientError, edge_errors.EdgeTTSException, OSError) as exc:
            raise VoiceError(f"El servicio de voz falló ({type(exc).__name__}).") from exc
        if size == 0:
            raise VoiceError("El servicio de voz no devolvió audio.")
        return sentences


def get_engine() -> VoiceEngine:
    return EdgeEngine()
