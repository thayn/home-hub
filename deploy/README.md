# Deploying on the mini PC (Proxmox)

The service runs in its own Debian LXC container, next to the Home Assistant VM.

> **Already set up?** Sections 1–4 are first-time setup only. To deploy a new
> version, skip to **Updating** below.

## 1. Create the container

In Proxmox: **Create CT**

- Template: Debian 12 (download it under *local → CT Templates* if needed)
- Hostname: `home-hub`
- Disk 8 GB · 2 cores · 1024 MB RAM (raise later for Whisper/agents)
- Network: DHCP, then reserve its address on the router — the panel points at it
  (currently `192.168.68.88`, CT 100 on node `hub`)
- Unprivileged: yes

## 2. Install

As root:

```bash
apt update && apt install -y python3 python3-venv git openssh-client
adduser --disabled-password --gecos "" hub
su - hub
```

As `hub` — the repo is private, so give the container a **read-only deploy key**:

```bash
ssh-keygen -t ed25519 -C "home-hub container" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub
```

Add that public key on GitHub → repo **Settings → Deploy keys** (write access
off). Tip: Proxmox's **xterm.js** console supports copy/paste; noVNC doesn't.

```bash
git clone git@github.com:thayn/home-hub.git
cd home-hub
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
cp .env.example .env && nano .env      # HA_TOKEN, check HA_URL
cp household.example.toml household.toml && nano household.toml   # family, calendars
```

Create the HA token in Home Assistant → your profile → **Security** →
*Long-lived access tokens*. Type it into `.env` on the container; never paste it
into chat, docs or commits.

## 3. Test, then run as a service

```bash
uvicorn home_hub.main:app --host 0.0.0.0 --port 8000
# browse to http://<container-ip>:8000/api/health → "home_assistant": true
```

Ctrl+C, then install the systemd unit:

`/etc/systemd/system/home-hub.service` (as root):

```ini
[Unit]
Description=home-hub service
After=network-online.target

[Service]
User=hub
WorkingDirectory=/home/hub/home-hub
ExecStart=/home/hub/home-hub/.venv/bin/uvicorn home_hub.main:app --host 0.0.0.0 --port 8000
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload && systemctl enable --now home-hub
curl http://localhost:8000/api/health
```

## 4. Point the panel at it

Fully Kiosk → Start URL → `http://<container-ip>:8000/`

## Parent patterns (one-time setup)

Adding, changing and approving chores and rewards needs a parent's 9-dot
pattern. Set each parent's from the container (not from the kitchen screen, so a
kid can't claim an unset one):

```bash
su - hub
cd home-hub && .venv/bin/python -m home_hub.set_pattern dad   # then: mom
```

Enter the pattern as keypad numbers (1 2 3 / 4 5 6 / 7 8 9), e.g. `1-5-9-6`. It
works on the hub immediately. A parent can change their own later from the hub.

## Assistant (optional)

The "Ask" box on Home uses Claude. It stays hidden, and everything else keeps
working, until the hub has an API key.

1. In the Claude Console, create a key named `home-hub-agent` and set a monthly
   spend limit for it.
2. Type it straight into the container's `.env` — never paste it into chat,
   docs or a commit:

   ```bash
   # Proxmox → node hub → Shell → pct enter 100
   nano /home/hub/home-hub/.env      # ANTHROPIC_API_KEY=sk-ant-api…
   systemctl restart home-hub
   ```

The assistant can read the calendar, the hub's lists and the kids' chores, and
it can *propose* adding items to a list. Nothing changes until someone taps
Confirm. Token use is logged in the hub database (`GET /api/agent/usage`).

## Recipes

The Recipes page works on its own for browsing and searching saved cards.
Finding new ones (and reading recipes from blog posts) uses the same API key as
the assistant.

To bring in a WordPress food blog (one time; safe to re-run, it skips what it has
already checked). Try a few posts first, then the rest:

```bash
# Proxmox → node hub → Shell → pct enter 100
su - hub -c 'cd home-hub && .venv/bin/python -m home_hub.import_recipes https://www.moonlitkitchen.com --limit 10'
su - hub -c 'cd home-hub && .venv/bin/python -m home_hub.import_recipes https://www.moonlitkitchen.com'
```

Recipe pictures are stored next to the database in `data/recipes/`, so the
nightly container backup covers them too.

## Voice: timing speech-to-text (optional)

1. On the panel, open `/mictest.html`, record a few clips, and tap **Save clip on
   the hub** for each. (The page needs https in Fully Kiosk; for this test, Chrome with
   `chrome://flags` → *Insecure origins treated as secure* → `http://192.168.68.88:8000` works.)
2. In the container:

   ```bash
   su - hub -c "cd home-hub && .venv/bin/pip install -q -e '.[voice]'"
   su - hub -c 'cd home-hub && .venv/bin/python -m home_hub.voice_bench'
   ```

   The first run downloads the models (about 700 MB in total). If it prints
   `Killed`, give the container more memory (Proxmox → 100 → Resources → Memory)
   or try only the smaller models: `--models tiny.en base.en`.

## Voice in the Ask box (optional)

With the voice extra installed (see above), the hub loads a small speech model
(`VOICE_MODEL`, default `tiny.en`) at startup and the Ask box shows a mic button.
Tap it, speak, and pause; the audio is turned into text on the hub and never leaves
it. To switch models, set `VOICE_MODEL=base.en` in `.env` and restart; `VOICE_MODEL=`
(empty) turns voice off. Browsers only offer the mic on https pages, so the mic
button stays hidden in Fully Kiosk until the hub is served over https.

## Adding calendar events

The hub adds events through Home Assistant and only offers calendars that Home
Assistant says it can write to (Calendar → ＋ Add shows where an event will go).
An event for one person goes on their own calendar when it's writable; otherwise on
the family calendar with their `#tag` in the title, so the hub still shows it as theirs.

- **Google Calendar:** Home Assistant → Settings → Devices & services → Google
  Calendar → Configure: calendar access must be **read/write**.
- **Microsoft 365 (MS365 Calendar):** Configure the integration and turn on
  **Enable update** (`enable_update`), then sign in again when asked so it gets
  write permission.

## Updating

```bash
# Proxmox → node hub → Shell → pct enter 100
su - hub -c 'cd home-hub && git pull && .venv/bin/pip install -q -e .'
systemctl restart home-hub
```

## Backups

The SQLite database (coming with chores) will be the only copy of points and
money balances: include the container in a nightly Proxmox backup job.
