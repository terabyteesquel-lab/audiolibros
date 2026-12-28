# Audiolibros

Convierte un libro en PDF en un audiolibro MP3, con voz argentina natural. Es gratis y no pide cuentas ni claves.

## Instalar (una sola vez)

1. Abrí esta carpeta y hacé doble clic en **`instalar.bat`**.
2. Esperá a que diga "Listo". Necesita internet y tarda unos minutos.

Python, ffmpeg y todo lo demás quedan dentro de esta carpeta. No hay que instalar nada aparte.
Si Windows muestra "Windows protegió su PC", tocá **Más información → Ejecutar de todas formas**.

## Usar

1. Doble clic en **`iniciar.bat`**. Se abre una ventana negra (no la cierres) y la app en el navegador.
2. Arrastrá un PDF.
3. Revisá los capítulos: podés destildarlos, renombrarlos o corregir el texto.
4. Elegí la voz y la velocidad, y tocá **Generar el audiolibro**. Elena y Tomás son argentinos y rápidos; Ava, Emma y
   Brian son más nuevas, sin tonada argentina, y tardan bastante más.
5. Escuchalo ahí mismo o bajalo en el celular.

Para cerrar la app, cerrá la ventana negra. Si estaba generando un libro, sigue sola la próxima vez que la abras.

## Escuchar en el celular, con Google Drive

Hace falta tener **Google Drive para computadoras** instalado en la PC, con tu cuenta.

1. En la app, **Ajustes → Google Drive**, elegí la cuenta. Es una sola vez: desde ahí, cada libro terminado se sube solo.
2. Para un libro que ya estaba hecho, abrilo y tocá **Guardar en Google Drive**.
3. En cualquier celular con esa cuenta, abrí la app **Drive → Audiolibros** y entrá al libro.
4. Mantené apretado un capítulo, tocá los demás y elegí **Descargar**. No hay que descomprimir nada.

La PC tiene que quedar prendida hasta que Drive termine de subir. Borrar un libro en la app no borra la copia de Drive.

## Pasar un libro por wifi, sin nube

El celular tiene que estar en el mismo wifi que la PC. Tocá **Pasar por wifi**, apuntá la cámara al código QR y
descargá el ZIP. Después, en la app Archivos del celular, tocá el ZIP y elegí **Extraer**.

La primera vez Windows pregunta por el firewall: tocá **Permitir acceso**. Sin eso, el celular no puede abrir la página.

## Dónde quedan los libros

En **Documentos → Audiolibros**, una carpeta por libro, con los MP3 numerados. Están fuera de la carpeta de la app:
actualizarla o borrarla no los toca.

## Actualizar

**Ajustes → Actualizar**. Las versiones se bajan de https://github.com/terabyteesquel-lab/audiolibros
(se puede cambiar ahí mismo). Si la versión nueva no arranca, la app vuelve sola a la anterior.

## Si algo no anda

| Qué pasa | Qué hacer |
|---|---|
| "El PDF está escaneado" | Las páginas son fotos, sin texto. Hay que conseguir otra versión del libro. |
| "Reintento en… segundos" | No hay internet o el servicio de voz está ocupado. Dejala abierta: sigue sola. |
| La voz falla siempre, durante días | El servicio de voz es gratuito y no oficial, y puede cambiar. Se cambia en `app/voice.py`. |
| El celular no abre el enlace | Revisá que esté en el mismo wifi y que hayas permitido el acceso en el firewall. |
| La app no abre | Ejecutá `instalar.bat` de nuevo. No borra nada. |

## Para quien programa

- Pruebas: `.runtime\uv.exe sync` y después `.venv\Scripts\python.exe -m pytest`
- Publicar una versión: subir `version` en `pyproject.toml`, commitear y correr `.venv\Scripts\python.exe publicar.py notas.md`
