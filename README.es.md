# 🧲 TorBox Manager Telegram Bot

[English](README.md) · **Español**

Bot de Telegram autoalojado para **buscar torrents, enviarlos a tu cuenta de TorBox y gestionar tus descargas** con un toque. No descarga nada en tu servidor: busca, envía a TorBox y te da los enlaces.

> ⚠️ **Proyecto NO oficial.** Lo ha hecho de forma independiente un usuario de TorBox. No está afiliado a TorBox, ni avalado, patrocinado o mantenido por TorBox. «TorBox» y su marca pertenecen a sus dueños. El bot oficial de TorBox en Telegram es [@torboxapp_command_bot](https://t.me/torboxapp_command_bot). Para problemas de cuenta, pagos o plan, acude al [soporte de TorBox](https://support.torbox.app); para fallos de este bot, abre un issue en este repositorio.

> 🌐 La interfaz del bot está por ahora **solo en español**.

## Funciones

- 🔍 **Buscar** en varias fuentes a la vez. Los resultados que ya están en la caché de TorBox llevan ⚡. Incluye filtros de calidad y códec.
- 🧲 **Magnets, hashes y archivos `.torrent`**: pégalos o envíalos y se añaden.
- 🌐 **Enlaces web**: `/link url`, o pega el enlace, para usar las descargas web de TorBox.
- 📥 **Descargas**: progreso, enlace de cada archivo o ZIP completo, reanunciar, borrar y cancelar todo lo que está en curso.
- 🔔 **Avisos** cuando termina, falla o se atasca lo que enviaste, con el enlace de descarga si está disponible.
- 🔎 **Búsqueda inline**: escribe `@tu_bot nombre` en cualquier chat para compartir un enlace de descarga de uno de tus archivos.
- 🧪 **Modo prueba**: deja que otras personas usen tu cuenta de TorBox durante un tiempo, con límites y sin revelar tu clave.
- 💬 **Contacto**: los usuarios te escriben a través del bot y tú contestas con «Responder».
- 🛠 **Panel de administración** (`/admin`, solo el dueño): estadísticas, buscadores, mensajes, difusión y modo prueba.
- ✨ **Rich Messages** (Bot API 10.1+), con paso automático al formato clásico si no se admiten.

Salvo en el modo prueba, cada usuario debe conectar su propia API Key de TorBox para buscar o descargar.

## Instalación

Necesitas un servidor o NAS con Docker y Docker Compose, una cuenta de Telegram y una cuenta de TorBox.

1. **Crea el bot**: abre [@BotFather](https://t.me/BotFather), envía `/newbot` y copia el token. Es secreto.
2. **Averigua tu ID numérico de Telegram**, por ejemplo con [@userinfobot](https://t.me/userinfobot). Es tu `OWNER_ID`; solo ese usuario puede abrir `/admin`.
3. **Descarga el proyecto**:
   ```bash
   git clone https://github.com/JoseKill09/torbox-manager-telegram-bot.git
   cd torbox-manager-telegram-bot
   ```
4. **Crea la configuración** y rellena `TELEGRAM_BOT_TOKEN` y `OWNER_ID`:
   ```bash
   cp .env.example .env
   nano .env
   ```
5. **Arráncalo**:
   ```bash
   docker compose up -d --build
   docker compose logs -f --tail=50
   ```
6. **Conecta TorBox**: envía `/start` a tu bot, pulsa «Conectar TorBox» y pega tu API Key de [torbox.app/settings](https://torbox.app/settings).
7. **Activa la búsqueda inline** (opcional): en @BotFather usa `/setinline`. También conviene `/setinlinefeedback` → *Enabled*, para que el enlace se cree en cuanto eliges un resultado.
8. **Revisa los buscadores**: `/admin` → **Buscadores** → **🩺 Probar todos**. Después prueba `/buscar ubuntu`.

**Actualizar:** `git pull` y luego `docker compose up -d --build`. Tus datos siguen en `./data`.

La zona horaria es `Europe/Madrid` en `docker-compose.yml`; cambia `TZ` si necesitas otra.

## Comandos

| Comando | Qué hace |
|---|---|
| `/start` | Menú principal |
| `/buscar` | Buscar un torrent |
| `/descargas` | Tus descargas en TorBox |
| `/link` | Enviar un enlace web a TorBox |
| `/cuenta` | Tu cuenta de TorBox |
| `/ajustes` | Ajustes y filtros |
| `/ayuda` | Ayuda |
| `/contacto` | Escribir al administrador del bot |
| `/acerca` | Acerca de este bot |
| `/simple`, `/rich` | Desactivar o activar los Rich Messages para ti |
| `/admin`, `/post`, `/addsource` | Solo el dueño: panel, difusión, añadir un buscador |

El bot registra sus comandos automáticamente al arrancar.

## Buscadores

Integrados: TPB (apibay), YTS, Nyaa, Knaben, Torrents-CSV, LimeTorrents, EZTV, 1337x, Torlock, MagnetDL y TorrentDownloads, además del buscador público de TorBox (experimental, apagado por defecto).

En `/admin` → **Buscadores** puedes activar, apagar y probar cada uno, cambiar su URL, poner espejos o añadir los tuyos:

- **Torznab / Jackett**: URL Torznab y API key, p. ej. `http://192.168.1.50:9117/api/v2.0/indexers/all/results/torznab/`
- **URL genérica**: cualquier web con API JSON o RSS, p. ej. `https://example.com/api/search?q={q}` (usa `{key}` si necesita clave).

Algunos buscadores se leen de su página web y pueden dejar de funcionar si el sitio cambia, cae o está tras Cloudflare. Si uno falla, los demás siguen. Los espejos integrados pueden quedarse obsoletos.

## Privacidad

**Se guarda** en `./data`, en tu servidor:

- El ID de Telegram, los ajustes y la API Key de TorBox, **cifrada**.
- Un identificador de cada descarga en curso si los avisos están activados, hasta que termina (7 días como máximo).
- Si un usuario ha bloqueado el bot.
- Modo prueba: el nombre público del invitado, su ID, cuándo caduca su acceso y los números de los elementos que añadió; se borra 30 días después de terminar el acceso.
- Contacto: que se envió un mensaje (ID, tipo y fecha, 60 días), no su texto.

**No se guarda:** las búsquedas, los resultados, ni los nombres o hashes de lo que envías.

Quien aloja el bot tiene la base de datos y la clave de cifrado (`data/.secret_key`), así que **conecta tu API Key solo a un bot que alojes tú o cuyo responsable sea de confianza**. Haz copia de `data/` y no la compartas nunca.

## Conviene saber

- Funciona solo en chats privados, salvo la búsqueda inline.
- Los enlaces de descarga de TorBox caducan; el bot los crea al pedirlos.
- El bot siempre pide a TorBox **no sembrar**, porque el sembrado ocupa descargas activas de tu plan.

## Pruebas

Se ejecutan contra servidores simulados de Telegram y TorBox. Con Python 3.12:

```bash
pip install -r requirements.txt
python -m unittest discover -s tests
```

## Uso responsable

Los buscadores son webs de terceros ajenas a este proyecto, que no aloja ni distribuye contenido. Úsalo solo con material que tengas derecho a descargar, como ISOs de Linux o software libre, y respeta las leyes de tu país y las condiciones de TorBox.
