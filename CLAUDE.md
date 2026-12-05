# Working in home-hub

Family home-management hub. See `README.md` for architecture and `docs/README.md`
for the roadmap.

## Rules

- **Deterministic core, agents at the edges.** Scheduling, chore rotation,
  approvals and the points/money ledger are plain, tested code. Agents only turn
  natural language into calls on the same functions, confirm before writing,
  and the system must work with them switched off.
- **Home Assistant is the data plane** for integrations (calendars, AnyList).
  Talk to it via `home_hub/ha.py`; don't add direct third-party integrations
  without a reason recorded in the design notes.
- **The kitchen panel has 2 GB RAM.** `web/` stays framework-free: plain HTML,
  CSS and small vanilla JS. Use `textContent`, never `innerHTML`, for any text
  that comes from calendars, lists or users.
- **Family details** (names, calendars) live in `household.toml` (git-ignored);
  `household.example.toml` uses placeholder names and is what tests load.
- **Chore data** (assignments, ledger, rewards) lives in SQLite at `data/hub.sqlite`
  (git-ignored). Tunable chore rules are constants at the top of `chores.py`.
- **Parent actions need an unlocked session** (`X-Hub-Session`; 9-dot pattern,
  3-minute sliding timeout, `auth.py`). Take the parent from the session, never from
  the request body. Viewing never needs it.
- **Secrets** live only in `.env` (git-ignored). Never commit tokens or keys,
  and never write them into docs or tests.
- **Privacy:** only allowlisted AnyList lists ever reach the hub; excluded lists
  (e.g. gift lists) must not be fetched at all.
- Python 3.11+, type hints, `ruff` for lint, `pytest` for tests.
