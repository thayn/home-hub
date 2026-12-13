# Docs

The design lives in the claude.ai project **Personal AI Assistant Home Screen**:

- `feature-spec.md` — features, architecture, family domain model, costs, priorities
- `kitchen-ui-notes.md` — kitchen UI decisions, chore model, voice UX
- UI mockups (Design canvas): https://claude.ai/artifact/YRNWTJxKKJAoC445z3Vbxc

## Roadmap (walking skeleton → P0)

1. [x] Repo scaffold: FastAPI app, HA client, `/api/today`, static UI
2. [ ] Deploy to a Proxmox LXC; panel's Fully Kiosk points at it
3. [x] Family domain model v0: people, groups, calendars + coverage, #hashtag
       attribution (`household.toml`; DB arrives with manual tags/chores)
4. [x] Home screen from the mockup: avatar row, today, next few days
5. [x] Lists: HA to-do entities (AnyList etc.), allowlisted in household.toml
       (Grocery, Costco, Walmart, Cash-n-Carry), Grocery default; Shopping card
6. [x] First agent loop: typed "what's on today?" → calendar tool → answer
7. [x] List agent: "add stuff for tacos to Costco" (proposes; a tap on Confirm adds)
8. [x] Chores engine (deterministic, SQLite): fixed / shared (rotates to the
       next kid each day it's due) + pool library (post / claim / re-post), pool locked until
       assigned chores are checked off, approvals, points + money ledger,
       rewards; parent pattern lock with 3-min sessions; HTTP API
   - [x] Chore chart: who has what each day (planned a week ahead). Read-only from Home
         and kid pages; in the parent area, drag chores between kids/days, mark kids away.
   - [x] Screens: kid view (chores, extras with lock, spending stars on rewards),
         approvals card on Home, parent setup (chores, extras library, rewards,
         balances/pay-outs), 9-dot pattern pad with 3-min session
   - [x] Full calendar page: month grid + selected-day list, week list,
         person filter, event details
   - [ ] Routines + streaks (morning routine in the kid mockup)
   - [x] Recipes: cards from recipe pages (page data, Claude for prose posts),
         saved-recipe search, "find a recipe" web search with 3–5 cards,
         one-time WordPress blog import
   - [x] Dinner plan: a recipe or a note per day, week page, "Tonight" card on
         Home (the plan, or an idea of the day from our recipes)
   - [x] The week's ingredients → Grocery (review, then one tap); assistant can
         plan dinners ("tacos on Tuesday") with Confirm
9. [ ] Voice: Whisper benchmark on the mini PC, then mic in the UI

- [x] Add calendar events: Calendar → ＋ Add (and Home → Today → ＋ Add), and the Ask box
      ("dentist for Isaac Thursday at 3" → Confirm). Writes via HA calendar.create_event.
