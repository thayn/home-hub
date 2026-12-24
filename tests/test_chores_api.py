from pathlib import Path

from fastapi.testclient import TestClient
from home_hub import config

EXAMPLE = Path(__file__).resolve().parents[1] / "household.example.toml"


def make_client(monkeypatch) -> TestClient:
    monkeypatch.setenv("HA_URL", "http://ha.test:8123")
    monkeypatch.setenv("HOUSEHOLD_FILE", str(EXAMPLE))
    monkeypatch.setenv("DB_FILE", ":memory:")
    config.get_settings.cache_clear()
    from home_hub.main import app

    return TestClient(app)


Z = [0, 1, 2, 4, 6, 7, 8]


def unlock(c, person="dad"):
    c.app.state.lock.set_pattern(person, Z)  # first-time setup is CLI-only
    r = c.post("/api/auth/unlock", json={"person": person, "pattern": Z})
    assert r.status_code == 200
    return {"X-Hub-Session": r.json()["token"]}


def test_full_loop_over_http(monkeypatch):
    with make_client(monkeypatch) as c:
        dishes_body = {"name": "Dishes", "frequency": "recurring", "assignment": "fixed",
                       "person": "alex", "weekdays": "0123456", "amount": 3}
        # Without an unlocked parent session: refused, and the UI should show the pattern pad.
        assert c.post("/api/chores", json=dishes_body).status_code == 401
        dad = unlock(c)
        assert c.post("/api/chores", json=dishes_body, headers=dad).status_code == 201
        pool = {"name": "Wash car", "frequency": "one_time", "assignment": "pool",
                "pay_type": "money", "amount": 500}
        assert c.post("/api/chores", json=pool, headers=dad).status_code == 201

        day = c.get("/api/chores/day/alex").json()
        assert day["pool_locked"] and day["chores_left"] == 1
        dishes = day["chores"][0]["id"]
        car = day["pool"][0]["id"]

        r = c.post(f"/api/chores/assignments/{car}/claim", json={"person": "alex"})
        assert r.status_code == 409 and "1 to go" in r.json()["detail"]

        assert c.post(f"/api/chores/assignments/{dishes}/done", json={"person": "alex"}).status_code == 200
        r = c.post(f"/api/chores/assignments/{car}/claim", json={"person": "alex"})
        assert r.status_code == 409 and "approves" in r.json()["detail"]  # waiting for a parent

        assert c.post(f"/api/chores/assignments/{dishes}/approve").status_code == 401
        bogus = {"X-Hub-Session": "made-up"}
        assert c.post(f"/api/chores/assignments/{dishes}/approve", headers=bogus).status_code == 401
        assert c.post(f"/api/chores/assignments/{dishes}/approve", headers=dad).status_code == 200

        assert c.post(f"/api/chores/assignments/{car}/claim", json={"person": "alex"}).status_code == 200
        assert c.post(f"/api/chores/assignments/{car}/done", json={"person": "alex"}).status_code == 200
        q = c.get("/api/chores/approvals").json()
        assert {x["name"] for x in q["chores"]} == {"Wash car"}
        assert c.post(f"/api/chores/assignments/{car}/approve", headers=dad).status_code == 200
        bal = c.get("/api/chores/balances").json()["alex"]  # viewing needs no pattern
        assert bal["points"] == 3 and bal["money_cents"] == 500
        assert c.get("/api/chores/pool").json()["pool"][0]["state"] == "library"


def test_validation_errors_are_friendly(monkeypatch):
    with make_client(monkeypatch) as c:
        dad = unlock(c)
        r = c.post("/api/chores", headers=dad, json={"name": "Dishes", "frequency": "recurring",
                                        "assignment": "fixed", "person": "alex", "amount": 3,
                                        "pay_type": "money", "weekdays": "0"})
        assert r.status_code == 409 and "Money" in r.json()["detail"]
        assert c.get("/api/chores/day/nobody").status_code == 404


def test_rewards_over_http(monkeypatch):
    with make_client(monkeypatch) as c:
        mom = unlock(c, "mom")
        r = c.post("/api/chores/rewards", headers=mom, json={"name": "Pick the movie",
                                                             "cost": 20, "available_to": ["alex", "sam"]})
        rid = r.json()["id"]
        assert [x["name"] for x in c.get("/api/chores/rewards?person=sam").json()["rewards"]] == ["Pick the movie"]
        r = c.post(f"/api/chores/rewards/{rid}/redeem", json={"person": "sam"})
        assert r.status_code == 409 and "Not enough" in r.json()["detail"]


def test_auth_routes(monkeypatch):
    with make_client(monkeypatch) as c:
        ps = {p["id"]: p["has_pattern"] for p in c.get("/api/auth/parents").json()["parents"]}
        assert ps == {"dad": False, "mom": False}
        r = c.post("/api/auth/unlock", json={"person": "dad", "pattern": Z})
        assert r.status_code == 401 and "No pattern" in r.json()["detail"]
        dad = unlock(c)
        assert c.get("/api/auth/session", headers=dad).json() == {"person": "dad"}
        assert c.put("/api/auth/pattern", json={"pattern": [2, 4, 6, 7]}, headers=dad).status_code == 200
        assert c.get("/api/auth/session", headers=dad).json() == {"person": None}  # change ends sessions
        assert c.post("/api/auth/unlock", json={"person": "alex", "pattern": Z}).status_code == 401


def test_week_is_open_but_moving_needs_a_parent(monkeypatch):
    with make_client(monkeypatch) as c:
        dad = unlock(c)
        assert c.post("/api/chores", headers=dad, json={
            "name": "Trash", "frequency": "recurring", "assignment": "fixed", "person": "alex",
            "weekdays": "0123456", "amount": 2}).status_code == 201
        w = c.get("/api/chores/week").json()
        assert len(w["days"]) == 7 and w["kids"] == ["alex", "sam"]
        today = w["days"][0]
        aid = today["kids"]["alex"]["chores"][0]["id"]
        tomorrow = w["days"][1]["date"]
        body = {"person": "sam", "day": tomorrow}
        assert c.post(f"/api/chores/assignments/{aid}/move", json=body).status_code == 401
        assert c.post(f"/api/chores/assignments/{aid}/move", json=body, headers=dad).status_code == 200
        w = c.get("/api/chores/week").json()
        assert [x["name"] for x in w["days"][1]["kids"]["sam"]["chores"]] == ["Trash"]
        bad = c.post(f"/api/chores/assignments/{aid}/move", json={"person": "dad", "day": tomorrow},
                     headers=dad)
        assert bad.status_code == 409


def test_parent_can_remove_an_extra_from_the_library(monkeypatch):
    with make_client(monkeypatch) as c:
        dad = unlock(c)
        r = c.post("/api/chores", headers=dad, json={
            "name": "Wash car", "frequency": "one_time", "assignment": "pool",
            "amount": 500, "pay_type": "money"})
        assert r.status_code == 201, r.text
        cid = r.json()["id"]
        assert [x["name"] for x in c.get("/api/chores/pool").json()["pool"]] == ["Wash car"]
        assert c.delete(f"/api/chores/{cid}").status_code == 401  # needs a parent
        assert c.delete(f"/api/chores/{cid}", headers=dad).status_code == 200
        assert c.get("/api/chores/pool").json()["pool"] == []
