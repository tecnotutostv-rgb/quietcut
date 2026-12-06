# QuietCut

[English](README.md) · **Español** · [Última versión](https://github.com/tecnotutostv-rgb/quietcut/releases/latest)

**QuietCut** es una extensión rápida y 100 % local para **Adobe Premiere Pro** (Windows y macOS) que detecta y recorta silencios de tu secuencia con cortes precisos al borde de la voz, vista previa interactiva de onda y protección opcional de palabras con Whisper en local — **sin suscripciones, sin subir nada a la nube y sin claves de API**.

---

## Características

- **Corte al ras de la voz** — Más allá de un umbral fijo en dB, QuietCut analiza el volumen total y los graves de la voz (80–1000 Hz) en cada corte para entrar justo donde empieza la palabra y salir donde termina, quitando respiraciones y chasquidos sin morder sílabas suaves ni consonantes finales.
- **Vista previa interactiva de volumen** — Gráfico de picos cada 20 ms dentro de Premiere:
  - Arrastra la línea amarilla del umbral y se vuelve a analizar solo.
  - Barras aumentadas y avisos en ámbar dentro de los cortes avisan si hay algún sonido suave (risas, susurros, palabras bajitas).
  - Haz clic en cualquier corte para llevar el cabezal de Premiere ahí y pulsa **Salvar** si quieres conservar ese tramo.
  - Mapa completo del video abajo, zoom con la rueda del ratón y sincronización con el cabezal de Premiere.
- **Whisper local opcional** — El instalador te pregunta si quieres instalar Whisper en local (`faster-whisper` en Windows/Linux con aceleración automática por GPU NVIDIA o CPU; `mlx-whisper` en Mac con Apple Silicon):
  - **Proteger palabras**: impide cortar dentro de cualquier palabra reconocida por Whisper aunque se haya dicho muy bajito.
  - **Umbral automático**: prueba distintos umbrales sobre tu secuencia y sugiere el que quita más silencio sin poner palabras en riesgo.
  - ¿Prefieres una instalación mínima? Elige **No** al instalar y QuietCut funcionará solo con FFmpeg + NumPy.
- **Edición segura con Deshacer** — Aplica los cortes directamente en tu secuencia activa (toda la secuencia, clips seleccionados o entre Entrada y Salida) guardando antes una copia exacta de respaldo (`Secuencia (QuietCut backup)`) para volver atrás con un clic en **↶ Deshacer**.
- **Modos guardables e interfaz bilingüe** — Guarda tus ajustes por nombre (*Podcast*, *Corbata*, *Tutorial*) y cambia el idioma entre **Español** e **Inglés** desde `⚙ Configuración`.

---

## Requisitos

- **Adobe Premiere Pro 25.6 o superior** (2025 / 2026 / 2027+)
- **Python 3.10 o superior** ([python.org/downloads](https://www.python.org/downloads/) — en Windows marca la casilla **«Add Python to PATH»**)
- **Windows 10/11** o **macOS 13+** (Intel o Apple Silicon)
- *FFmpeg se instala solo dentro de `.venv` mediante `imageio-ffmpeg` si no está ya en tu sistema.*

---

## Instalación rápida

### Windows

1. Clona o descarga este repositorio en una carpeta fija (por ejemplo `C:\Herramientas\QuietCut`).
2. Haz doble clic en **`install.bat`**.
3. Responde a las dos preguntas:
   - Escribe **`s`** si quieres instalar Whisper local (el modelo de ~1.6 GB se descarga en `models\` la primera vez que lo uses), o **`N`** para instalar solo FFmpeg.
   - Escribe **`Y`** (o pulsa Enter) para que el motor de QuietCut arranque solo en segundo plano al iniciar sesión en Windows (o usa `start-engine.bat` cuando quieras abrirlo a mano).
4. Reinicia Premiere Pro y abre **Ventana → Extensiones (UXP) → QuietCut**.

### macOS

1. Clona o descarga este repositorio en tu carpeta de usuario (por ejemplo `~/QuietCut` — *evita `Documentos`, `Escritorio` o `Descargas` si quieres usar el inicio automático en segundo plano, ya que macOS restringe esas carpetas*).
2. Si hace falta, da permisos de ejecución una vez en Terminal (`chmod +x *.command`) y haz doble clic en **`install.command`**.
3. Elige si deseas instalar Whisper local (`mlx-whisper` en Apple Silicon) y el arranque automático.
4. Reinicia Premiere Pro y abre **Ventana → Extensiones (UXP) → QuietCut**.

> **Instalación manual del `.ccx`:** Si no tienes el instalador de plugins de Adobe en la ruta estándar, haz doble clic en `panel/io.github.tecnotutostv.quietcut_premierepro.ccx` para instalarlo con Creative Cloud, o carga `panel/manifest.json` desde **Adobe UXP Developer Tool**.

---

## Uso

1. Abre tu secuencia en Premiere Pro y pulsa **Analizar** (o **Leer la secuencia activa** primero).
2. Elige en **Aplicar a** (*Toda la secuencia*, *Clips seleccionados* o *Entrada–salida*) y marca las pistas de audio donde está tu voz.
3. Ajusta los parámetros o elige un modo:
   - **Umbral de silencio (dB)** — Todo lo que quede por debajo cuenta como silencio (`-27 dB` por defecto), o pulsa **Umbral automático** si instalaste Whisper.
   - **Eliminar silencios más largos que (ms)** — Las pausas más cortas se respetan (`200 ms` por defecto).
   - **Mantener voz más larga que (ms)** — Descarta golpecitos o clics cortos (`100 ms` por defecto).
   - **Relleno antes / después (ms)** — Margen adicional alrededor de la voz (`0 / 0 ms` con Corte al ras).
4. Revisa el gráfico y la lista de cortes (pulsa **Salvar** en cualquiera que quieras dejar) y haz clic en **Aplicar cortes**.
5. Escucha el resultado: abajo tienes **↶ Deshacer** para regresar la secuencia a como estaba o **✓ Listo, me quedo así** para borrar el respaldo.

---

## Solución de problemas

- **`motor apagado` en el panel:** Abre `start-engine.bat` (Windows) o `./start-engine.command` (macOS), o revisa `cache/engine.log` si activaste el inicio automático.
- **Error `CERTIFICATE_VERIFY_FAILED` al instalar:** Algunos antivirus inspeccionan el tráfico HTTPS con su propio certificado. QuietCut actualiza `pip >= 24.2` y usa `truststore` para leer los certificados del sistema; si falla la descarga inicial de pip, pausa un momento la inspección HTTPS del antivirus.
- **Quitar el inicio automático:** Ejecuta `uninstall-autostart.bat` (Windows) o `./uninstall-autostart.command` (macOS).

---

## Licencia

Publicado bajo la [Licencia MIT](LICENSE).
