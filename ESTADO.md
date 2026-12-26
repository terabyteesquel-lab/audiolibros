# Estado de Audiolibros

**Versión 1.1.0 (26/12/2026):** suma Google Drive. Anda de punta a punta. Publicada en
https://github.com/terabyteesquel-lab/audiolibros (repositorio público, ya cargado en Ajustes de fábrica).

## Qué es

App local para Windows: PDF → un MP3 por capítulo con voz argentina (edge-tts, gratis). Se instala con
`instalar.bat` y se abre con `iniciar.bat`. Uso en `README.md`.

## Decisiones y porqués

- **Python y no TypeScript** (se aparta del stack estándar): lo pidió Walter, y edge-tts y PyMuPDF son de Python.
- **uv baja su propio Python** a `.runtime/`. La PC de Walter no tenía Python (sólo el acceso directo de la Tienda).
  No toca Windows ni pide permisos de administrador. La descarga de uv se comprueba con su huella SHA-256.
- **ffmpeg viene en la librería `imageio-ffmpeg`**: no hay paso aparte.
- **Los libros van en Documentos\Audiolibros**, fuera de la app: actualizar o reinstalar no los toca.
- **Reanudar = mirar qué fragmentos ya están.** Cada fragmento se guarda con un nombre que sale de su texto, voz y
  velocidad. No hay un "por dónde iba" que se pueda desincronizar, y corregir un párrafo rehace sólo ese pedazo.
- **Los fragmentos se unen como sonido sin comprimir y se comprime una sola vez.** Pegar MP3 deja saltitos.
- **La pausa entre párrafos se inserta a mano** (0,35 s): el servicio no distingue párrafo de oración (medido: ~1 s en
  los dos). El punto exacto sale de las marcas de oración que manda el servicio y cae dentro del silencio.
- **Un pedido por vez**, con medio segundo entre uno y otro. Sin internet reintenta siempre (5 s a 5 min); si falla el
  servicio, se detiene a los 8 intentos y se puede reanudar.
- **El celular entra por otro servidor**, que se prende sólo al tocar "Pasar al celular" y entrega sólo ese libro a
  quien tenga el código del QR. La app en sí no se ve desde la red.
- **Nube = Google Drive para computadoras** (1.1.0). A Walter no le gustó el QR con ZIP: quiere bajar los libros desde
  cualquier celular. La app copia a `Audiolibros` dentro del disco de Drive y Drive sube solo. Se descartó la API de
  Google (pide registrar la app, claves y permisos) y Firebase/Supabase (otro servicio que mantener). Sólo borra de la
  nube archivos que puso la app; borrar un libro en la PC no toca la copia. El QR queda como segunda opción.
- **Actualizar** baja `audiolibros.zip` de la última release, comprueba la huella que informa GitHub y lo instala
  `lanzador.py` con la app cerrada. Si la nueva no arranca, vuelve a la anterior.
- **Las viñetas de un cómic no se reordenan**: sólo se tocan las dos columnas cuando el PDF las trae mezcladas.
- En Windows el antivirus retiene archivos recién escritos: siempre usar `config.replace_file` y `config.discard`.

## Publicar una versión

Subir el número en `pyproject.toml`, `uv lock`, commitear, `git push` y `publicar.py novedades.md`. El repositorio es
público: nunca commitear PDF, MP3 ni datos personales. Los commits usan el mail "noreply" de GitHub.

## Versión en la nube (en marcha desde el 26/12/2026)

Pedido: usarla desde el celular, con base de datos en la nube. Plan: Firebase (proyecto `audiolibros-terabyte`), web
instalable, entrada con Google, conversión en Cloud Run reutilizando `pdf_text`, `chapters`, `audio` y `voice`.
Archivos en una región de Estados Unidos: sólo ahí hay 5 GB gratis.

- **Voz desde la nube: anda en GitHub Actions.** 4 servidores a la vez, 80 fragmentos de 2.176 letras, 0 fallas,
  17 s de promedio cada uno (unos 2,5 min de audio). Cortada a mano en el 20 de 25 de cada servidor.
- Falta: plan Blaze (lo activa Walter), repetir la prueba en servidores de Google y recién ahí construir la app.

## Pendiente

- Que Walter pruebe la descarga en su celular, desde Drive y por wifi.
- Segunda etapa: OCR para PDF escaneados.

## Probado el 26/12/2026

- 46 pruebas automáticas (`tests/`): limpieza, capítulos, reanudación, app, nube.
- Cómic de 125 páginas de Walter, completo, con voz real; corte brusco a mitad de la generación y siguió sola.
- Instalación desde cero en una carpeta con espacios y eñes (71 s).
- Actualización con un GitHub simulado: versión buena, archivo alterado y versión que no arranca.
