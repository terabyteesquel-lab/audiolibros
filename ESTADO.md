# Estado de Audiolibros

**Versión 1.2.1 (28/12/2026):** suma las voces Ava, Emma y Brian (la nube, 1.1.1). La 1.1.0 había sumado Google Drive. Anda de punta a punta. Publicada en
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
- **Voces nuevas (28/12/2026).** A Walter las argentinas le sonaron robóticas. Se sumaron las "Multilingual" Ava, Emma y
  Brian, del mismo servicio gratis: sin tonada y más lentas (906 letras: Tomás 11-15 s, Emma 22-28, Brian 47-53, Ava 36
  y una de más de 85). Por eso piden pedazos de 700 letras: los de 2400 no entran en los 5 minutos de Vercel. Andrew
  quedó afuera por pedido de Walter: falló 4 de 5 veces.
- **Actualizar** baja `audiolibros.zip` de la última release, comprueba la huella que informa GitHub y lo instala
  `lanzador.py` con la app cerrada. Si la nueva no arranca, vuelve a la anterior.
- **Las viñetas de un cómic no se reordenan**: sólo se tocan las dos columnas cuando el PDF las trae mezcladas.
- En Windows el antivirus retiene archivos recién escritos: siempre usar `config.replace_file` y `config.discard`.

## Publicar una versión

Subir el número en `pyproject.toml`, `uv lock`, commitear, `git push` y `publicar.py novedades.md`. El repositorio es
público: nunca commitear PDF, MP3 ni datos personales. Los commits usan el mail "noreply" de GitHub.

## Versión en la nube (carpeta `nube/`, desde el 26/12/2026)

https://audiolibros-terabyte.vercel.app — web instalable para usar desde cualquier celular. Se descartó Blaze (Walter no
quiere poner tarjeta), y también convertir en GitHub Actions: sus reglas no permiten ese uso.

- **Reparto:** datos en Firestore (proyecto `audiolibros-terabyte`, plan gratis, São Paulo), PDF y MP3 en el Drive de
  cada persona (permiso `drive.file`: sólo lo que crea la app), servidor y conversión en Vercel gratis (São Paulo).
- **Mismo código que la PC** para leer el PDF, armar capítulos, voz y audio. `publicar.py` arma el paquete.
- **Conversión por tandas** (`convertir.py`): Vercel corta a los 5 minutos, así que cada tanda trabaja ~3 y llama a la
  siguiente. Los fragmentos quedan en Drive. Si una tanda se pierde, la vuelve a llamar la pantalla o el repaso diario.
- **La base sólo la toca el servidor.** Entra únicamente quien figure en `PERMITIDOS` (variable de Vercel).
- **Voz desde Vercel: probada**, 28 de 28 fragmentos bien, hasta 8 pedidos a la vez.
- Probar en la PC sin cuentas: `python -m nube.local`. Pruebas contra la base real: `firebase emulators:exec --config
  nube/firebase.json --only firestore --project demo-audiolibros "... pytest tests/test_en_la_nube.py -k firestore"`.
- Publicar: subir `nube/version.json` (número y novedades) y `python -m nube.publicar`.
- **Google configurado el 28/12/2026:** app en producción (así el permiso no vence cada semana), claves en Vercel. Para
  publicar, Google exigió página principal, `privacidad.html` y el dominio autorizado.
- **Probada en línea el 28/12/2026** con el cómic de 125 páginas, la voz de Tomás y la app cerrada: 19 capítulos, 80 min
  de audio en unos 12 minutos, 4 tandas encadenadas, sin errores. Los 19 MP3 coinciden en duración, número y portada.
  Walter entró desde el celular.
- **Voces nuevas en línea (28/12/2026):** Brian y Ava probadas con PDF cortos. Ava hizo unos 11 min de audio en unos
  5 y medio: un libro de 80 min llevaría cerca de 40, contra 12 de Tomás. Emma sólo se probó en la PC.
- **Falta que Walter confirme en el celular:** escuchar con la pantalla bloqueada, descargar y usarla sin internet.
- En su Drive hay dos carpetas "Audiolibros": una la creó la app de la PC y otra la de la nube, que por el permiso
  limitado no puede ver la primera.

## Pendiente

- Que Walter pruebe la descarga en su celular, desde Drive y por wifi.
- Segunda etapa: OCR para PDF escaneados.

## Probado el 26/12/2026

- 46 pruebas automáticas (`tests/`): limpieza, capítulos, reanudación, app, nube.
- Cómic de 125 páginas de Walter, completo, con voz real; corte brusco a mitad de la generación y siguió sola.
- Instalación desde cero en una carpeta con espacios y eñes (71 s).
- Actualización con un GitHub simulado: versión buena, archivo alterado y versión que no arranca.
