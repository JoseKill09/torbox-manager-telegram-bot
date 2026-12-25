# 🧲 TorBox Manager Telegram Bot

**English** · [Español](README.es.md)

A self-hosted Telegram bot to **search torrents, send them to your TorBox account and manage your downloads** with one tap. It downloads nothing to your server: it searches, sends to TorBox and gives you the links.

> ⚠️ **UNOFFICIAL project.** Built independently by a TorBox user. It is not affiliated with, endorsed, sponsored or maintained by TorBox. "TorBox" and its branding belong to their owners. The official TorBox bot on Telegram is [@torboxapp_command_bot](https://t.me/torboxapp_command_bot). For account, payment or plan issues, contact [TorBox support](https://support.torbox.app); for problems with this bot, open an issue in this repository.

> 🌐 The bot's interface is currently **in Spanish only**.

## Features

- 🔍 **Search** several sources at once. Results already cached by TorBox are marked with ⚡. Quality and codec filters included.
- 🧲 **Magnets, hashes and `.torrent` files**: paste or send them and they are added.
- 🌐 **Web links**: `/link url`, or just paste the link, to use TorBox web downloads.
- 📥 **Downloads**: progress, a link for each file or a full ZIP, reannounce, delete, and cancel everything in progress.
- 🔔 **Notifications** when something you sent finishes, fails or stalls, with the download link when available.
- 🔎 **Inline search**: type `@your_bot name` in any chat to share a download link to one of your files.
- 🧪 **Trial mode**: let other people use your TorBox account for a limited time, with limits and without revealing your key.
- 💬 **Contact**: users write to you through the bot and you answer by replying.
- 🛠 **Admin panel** (`/admin`, owner only): statistics, search sources, messages, broadcasts and trial mode.
- ✨ **Rich Messages** (Bot API 10.1+), with automatic fallback to classic formatting.

Apart from trial mode, each user must connect their own TorBox API key before searching or downloading.

## Installation

You need a server or NAS with Docker and Docker Compose, a Telegram account and a TorBox account.

1. **Create the bot**: open [@BotFather](https://t.me/BotFather), send `/newbot` and copy the token. Keep it secret.
2. **Find your numeric Telegram ID**, for example with [@userinfobot](https://t.me/userinfobot). This is your `OWNER_ID`; only that user can open `/admin`.
3. **Download the project**:
   ```bash
   git clone https://github.com/JoseKill09/torbox-manager-telegram-bot.git
   cd torbox-manager-telegram-bot
   ```
4. **Create the configuration** and fill in `TELEGRAM_BOT_TOKEN` and `OWNER_ID`:
   ```bash
   cp .env.example .env
   nano .env
   ```
5. **Start it**:
   ```bash
   docker compose up -d --build
   docker compose logs -f --tail=50
   ```
6. **Connect TorBox**: send `/start` to your bot, tap «Conectar TorBox» and paste your API key from [torbox.app/settings](https://torbox.app/settings).
7. **Enable inline search** (optional): in @BotFather use `/setinline`. `/setinlinefeedback` → *Enabled* is also recommended, so the link is created as soon as you pick a result.
8. **Check the sources**: `/admin` → **Buscadores** → **🩺 Probar todos**. Then try `/buscar ubuntu`.

**Update:** `git pull`, then `docker compose up -d --build`. Your data stays in `./data`.

The time zone is set to `Europe/Madrid` in `docker-compose.yml`; change `TZ` if you need another one.

## Commands

| Command | What it does |
|---|---|
| `/start` | Main menu |
| `/buscar` | Search for a torrent |
| `/descargas` | Your TorBox downloads |
| `/link` | Send a web link to TorBox |
| `/cuenta` | Your TorBox account |
| `/ajustes` | Settings and filters |
| `/ayuda` | Help |
| `/contacto` | Write to the bot's administrator |
| `/acerca` | About this bot |
| `/simple`, `/rich` | Turn Rich Messages off or on for you |
| `/admin`, `/post`, `/addsource` | Owner only: panel, broadcast, add a source |

The bot registers its commands automatically at startup.

## Search sources

Built in: TPB (apibay), YTS, Nyaa, Knaben, Torrents-CSV, LimeTorrents, EZTV, 1337x, Torlock, MagnetDL and TorrentDownloads, plus TorBox's public search (experimental, off by default).

From `/admin` → **Buscadores** you can enable, disable and test each one, change its URL, set mirrors, or add your own:

- **Torznab / Jackett**: Torznab URL and API key, e.g. `http://192.168.1.50:9117/api/v2.0/indexers/all/results/torznab/`
- **Generic URL**: any site with a JSON API or RSS feed, e.g. `https://example.com/api/search?q={q}` (use `{key}` if it needs a key).

Some sources are read from their web pages and may stop working if the site changes, goes down or is behind Cloudflare. One failing source does not affect the others. Built-in mirrors may become outdated.

## Privacy

**Stored** in `./data`, on your server:

- Telegram ID, settings, and the TorBox API key, **encrypted**.
- An identifier for each download in progress if notifications are on, until it finishes (7 days at most).
- Whether a user has blocked the bot.
- Trial mode: the guest's public name, ID, expiry date and the numbers of the items they added; deleted 30 days after access ends.
- Contact: that a message was sent (ID, type and date, for 60 days), not its text.

**Not stored:** searches, results, or the names and hashes of what you send.

Whoever hosts the bot holds both the database and the encryption key (`data/.secret_key`), so **only connect your API key to a bot you host yourself or whose host you trust**. Back up `data/` and never share it.

## Good to know

- It works in private chats only, except inline search.
- TorBox download links expire; the bot creates them on request.
- The bot always asks TorBox **not to seed**, because seeding uses up active download slots on your plan.

## Tests

They run against simulated Telegram and TorBox servers. With Python 3.12:

```bash
pip install -r requirements.txt
python -m unittest discover -s tests
```

## Responsible use

The search sources are third-party sites unrelated to this project, which neither hosts nor distributes content. Use it only for material you have the right to download, such as Linux ISOs or free software, and follow your local laws and TorBox's terms.
