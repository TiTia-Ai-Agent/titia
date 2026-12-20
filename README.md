<p align="center"><img src="docs/logo/lockup.svg" height="64" alt="TiTia AI Agent"></p>

# TiTia AI Agent

A personal AI agent you run on your own server. It remembers you, writes its own skills, runs jobs on a schedule,
works with a team of profiles on a board, and asks before doing anything risky.
Use it from a **web app** (installable on your phone), from the **terminal on the server** (`titia chat`),
from **Telegram or WhatsApp**, or from any script through an **OpenAI-compatible API**.

Pure Python standard library. No pip, no npm, no Docker. Python 3.11 or newer.

<p align="center">
  <img src="docs/chat.png" width="49%" alt="TiTia web app, light">
  <img src="docs/chat-dark.png" width="49%" alt="TiTia web app, dark">
</p>
<p align="center"><img src="docs/phone.png" width="24%" alt="TiTia on a phone"></p>

The web app follows your device's light or dark setting (the moon button in the sidebar overrides it) and works as an installable app on a phone.

## Install on a VPS (Ubuntu or Debian)

```bash
curl -fsSL https://raw.githubusercontent.com/TiTia-Ai-Agent/titia/main/install.sh | sudo bash
```

Prefer to read it first? That is the safer habit with any `curl | sudo bash`:

```bash
curl -fsSLO https://raw.githubusercontent.com/TiTia-Ai-Agent/titia/main/install.sh
less install.sh
sudo bash install.sh
```

The installer puts the code in `/opt/titia` and your data in `/var/lib/titia`, creates a `titia` system user
with no login and no sudo rights, installs a systemd service, and adds the `titia` command.
At the end it prints the address of the dashboard and an **admin user name and password** (shown once):

```
  Open the dashboard:   http://203.0.113.7:8765

  Your login  (shown only now; write it down)
      User name:  admin
      Password:   kT7m-9Qpa-xR4n-Zs2w
```

Open that address, sign in, then add a model on the **Models** page (or run `titia setup` on the server).
Lost the password? `sudo titia password` makes a new one. `sudo titia url` shows the address and user name again.

> **Plain http.** Port 8765 is open to the internet so you can get in straight away, but it is not encrypted: anyone on the network
> path can read what you type, including the password. Put HTTPS in front as soon as you have a domain
> (`sudo titia https your.domain.com`, below). If you would rather not open the port at all, install with
> `TITIA_LOCAL_ONLY=1` or run `sudo titia public off`.
> If `ufw` is active the installer opens the port for you; otherwise, and always at VPS providers that have their own firewall panel,
> allow TCP port 8765 there.

Then:

```bash
titia setup      # pick a model, paste its API key (OpenRouter and Groq have free models), optionally connect Telegram
titia chat       # talk to it right here
```

> You can also override the download repository without editing: `TITIA_REPO=you/repo sudo -E bash install.sh`.

### Connect a model (OpenRouter, Gemini, NVIDIA, Claude and others)

On the home screen (or **Models** in the sidebar) choose a provider, paste your API key, press **Fetch models** and pick one.
Built in: OpenRouter, Google Gemini, NVIDIA NIM, Anthropic (Claude), OpenAI, Groq, Cerebras, Hugging Face, DeepSeek, Mistral, Together,
Fireworks, xAI, and local servers (Ollama, LM Studio, vLLM, llama.cpp). Anything else that speaks the OpenAI format works as a **Custom endpoint**.
Add several keys to one provider and TiTia rotates between them; add a fallback model for outages.

### Open the web app

- **Straight to the port:** `http://YOUR-SERVER-IP:8765` (or `http://your.domain:8765`). Sign in with the user name and password.
- **Your own domain with HTTPS (recommended):** point a DNS "A" record at the server, open ports 80 and 443, then
  `sudo titia https your.domain.com`. This installs Caddy, which gets and renews the certificate, closes the plain port 8765,
  and tells TiTia to read each visitor's real address from Caddy. (HTTPS is also what lets a phone install the web app.)
- **Only on the server:** `sudo titia public off`, then `ssh -L 8765:127.0.0.1:8765 you@your-server` and open http://127.0.0.1:8765.
  `sudo titia public on` opens it again.

The API key (`sudo titia key`) still works on the login screen, and is what scripts use. It is also the way back in if you forget the password.

### Update, remove

```bash
sudo titia update                 # downloads the newest version, backs up first, rolls back if the new one does not start
sudo titia uninstall              # removes the program; your data stays in /var/lib/titia
sudo bash /opt/titia/install.sh uninstall --purge   # removes the data too (asks you to type DELETE)
```

## The `titia` command

```
titia chat [-c] [-s ID]      chat in the terminal (-c continues the last chat)
titia ask "question"         one answer on stdout.  cat notes.txt | titia ask "summarise"
titia setup                  model + API key wizard, optional Telegram
titia status | doctor        what is running; a health check that says how to fix each problem
titia models                 show models;  titia models use CONNECTION MODEL
titia password [set]         new web password (printed once), or type your own;  --user NAME to rename
titia url                    the dashboard address and user name
titia public on|off          open the dashboard on port 8765, or keep it on the server only
titia key [new NAME]         the API key for scripts; make more keys (--admin for full access)
titia backup [list|restore]  zip backups of your chats, memory, skills and settings
titia batch FILE [--out F]   run one prompt per line, collect the answers (CSV)
titia start|stop|restart|logs [-f]|update|https DOMAIN|uninstall|version
```

When TiTia wants to run a risky command in `titia chat`, it asks you right there (yes / no / always for this kind).
In a script (`titia ask` with no terminal) there is nobody to ask, so the answer is no. There is no "approve everything" flag.

## What is in it

| Area | What you get |
| --- | --- |
| Chat | Streaming answers, stop button, about 20 slash commands, `/goal` (keeps working until a judge model says it is done). |
| Memory and skills | Short notes about you and your world; skills it writes itself from routines you show it; a curator that tidies them. 13 starter skills. |
| Models | Many providers with several keys each (rotation when one is rate-limited), free-model filter, backups, optional cheaper model for simple messages. |
| Channels | Telegram (restarted by a supervisor if it dies) and WhatsApp. Strangers get a one-time code that you approve. |
| Scheduler and heartbeat | Jobs like "every 2h" or "0 8 * * 1-5"; a checklist it checks every N minutes and mentions only when something needs you. |
| Team and board | Profiles with their own personality, memory, tools, model and monthly cap; a kanban board that profiles work through. |
| Knowledge and projects | Your own text documents, searched with the document named in the answer; per-project notes and documents. |
| Governance | Autonomy levels, a hard monthly token budget, allow/ask/deny rules, a hash-chained audit log. |
| Vault | The `http_request` tool sends a stored secret only to the host it is bound to; the model never sees the value. |
| API | OpenAI-compatible `/v1/chat/completions` (streaming), `/v1/models`, `/v1/runs`; named keys, chat-only or admin. |
| System | Health check, backups with verify and restore, chat export, batch mode. |

Base URL for other apps: `http://HOST:8765/v1`, any model name, a key from the API page.
A key made as "chat only" cannot approve commands and only gets the tools ticked for API keys.

## Safety, in plain words

- Files and commands work inside TiTia's own workspace folder. Escapes, including through symlinks, are blocked.
- Commands that delete, install or send data out wait for your yes. In scheduled jobs they are refused.
- A short list (wiping the system, formatting disks, piping downloads into a shell) is never allowed, in any setting.
- Keys are stored with permission 600, shown masked, and removed from logs and tool output.
- The web password is stored only as a salted scrypt hash. A sign-in gives a 30-day session token (also stored only as a hash); changing the password signs every browser out. Wrong passwords are limited to 8 per 5 minutes per address, and every sign-in, failed or not, goes into the audit log.
- Web fetches refuse private and local addresses, including after redirects.
- Text that looks like instructions inside web pages or MCP tool descriptions is flagged and not trusted.
- The service runs as a user with no sudo rights.

## What was tested, and what was not

**Tested in a Linux sandbox:**
- 282 automated tests on Python 3.11, 3.12 and 3.13, using fake model servers and a fake MCP server: the agent loop, tools, goals, checkpoints, governance and the audit chain, profiles, the board, the vault, knowledge, backups and restore, the API, and the `titia` command (chat, ask, setup wizard, approvals, backup, batch, error messages).
- The web pages in a real browser at desktop and phone width (no script errors), plus a scripted click-through of 23 checks and another of 12 for the sign-in screen (wrong password, Enter key, reload, changing the password, sign out, API key mode).
- Sign-in, password change, session expiry and the rate limit against the real server; `titia password`; `titia public on|off`; `titia https` with a fake Caddy (settings change, plain port closed, still answering).
- `install.sh` end to end into a temporary folder (`scripts/smoke-install.sh`), and its service logic (install, start, update, a **failed update rolling back**, uninstall) with a *fake* `systemctl` (`scripts/smoke-update.sh`).

**Not tested, because it needs the real thing. Try each once before you depend on it:**
- A real Ubuntu VPS: real `apt`, real systemd, the `titia` user and permissions as created by `useradd`.
- `titia https`: installing Caddy from its official repository and getting a real certificate.
- Real model providers (OpenAI, Anthropic, OpenRouter, Groq and others) with real keys; a real Telegram bot; a real WhatsApp number; real MCP servers; web search; webhooks to the internet.
- Ubuntu 22.04 with its default Python 3.10: the installer refuses it (needs 3.11+). Ubuntu 24.04 ships 3.12 and is the intended target.
- The GitHub download URL in `install.sh` (`TiTia-Ai-Agent/titia`, `main`) on a real VPS.

**Known limits:**
- The vault is a file with permission 600. It is **not encrypted**. Protect the machine and your backups.
- The audit log shows tampering (editing a line breaks the chain and the check says where); it does not stop someone who can rewrite the whole file.
- On port 8765 without HTTPS the password and chats travel unencrypted. Use `titia https` as soon as you have a domain. Behind Caddy, TiTia trusts the visitor address Caddy passes on only when the request comes from the server itself.
- Backups leave keys and the vault out unless you tick the box. Restore works from zips already on the server (`titia backup restore NAME`); there is no upload button.
- A board worker only finishes a card if the model calls `kanban_complete`; a worker that just stops sends the card to Review.
- Profiles can be asked from the Team page but have no chat window of their own.
- The cheaper-model routing uses a plain keyword and length test, so it will sometimes send an easy but long message to the main model.

**Not built:** following up on a message while a turn is still running, a separate sandbox or container for each profile, voice, a browser tool, image generation, vision, several users on one install, a native phone app (the web app installs as a PWA instead; that needs HTTPS), reading PDF or Word files into the knowledge base (text only).

## Run it without the installer

```bash
git clone https://github.com/TiTia-Ai-Agent/titia && cd titia
cp .env.example .env           # optional
python3 backend/run.py
```

Open http://127.0.0.1:8765. When started from a terminal it prints a user name and password once (or use the key printed there, kept in `data/.api_key`).
With no model set, TiTia runs in demo mode (no AI, a few rules) so you can click around.
To use the `titia` command this way: `TITIA_API_KEY=$(cat data/.api_key) python3 backend/titia.py chat`.

## Where things are

| Path | What it does |
| --- | --- |
| `install.sh` | the installer (also `update`, `uninstall`, `public on/off`, `https DOMAIN`) |
| `backend/titia.py` | the `titia` command |
| `backend/app/models/` | provider catalog, key pools, streaming clients, fallback router, usage log |
| `backend/app/agent/` | the agent loop, context compression, demo mode |
| `backend/app/tools/` | terminal, files, code, web, todo, delegation, schedule, messaging |
| `backend/app/gateway/` | Telegram, WhatsApp, pairing |
| `backend/app/api/` | HTTP server, keys, routes |
| `backend/app/skills/bundled/` | the 13 starter skills (copied once into each new user) |
| `web/` | the web app. Colours and sizes are CSS variables at the top of `web/index.html`. The Inter font is bundled, so it looks the same offline. |
| `scripts/` | installer smoke tests |
| `data/` | created at run time (manual runs). Back it up. Never commit it. |

## Development

```bash
cd backend && python3 -I -W ignore -m unittest discover -s tests -p "test_*.py"
bash scripts/smoke-install.sh && bash scripts/smoke-update.sh
```

Upgrading from the earlier "Mira" builds: old `mira_` API keys, `mira-backup-*.zip` backups and `X-Mira-*` headers still work.

## License

GNU General Public License v3.0 (see `LICENSE`).
