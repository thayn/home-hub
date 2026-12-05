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


def test_full_loop_over_http(monkeypatch):
    with make_client(monkeypatch) as c:
        # Kids can't create chores; parents can.
        bad = {"actor": "alex", "name": "Dishes", "frequency": "recurring",
               "assignment": "fixed", "person": "alex", "weekdays": "0123456", "amount": 3}
        assert c.post("/api/chores", json=bad).status_code == 403
        assert c.post("/api/chores", json={**bad, "actor": "dad"}).status_code == 201
        pool = {"actor": "mom", "name": "Wash car", "frequency": "recurring", "assignment": "pool",
                "pay_type": "money", "amount": 500, "weekdays": "0123456"}
        assert c.post("/api/chores", json=pool).status_code == 201

        day = c.get("/api/chores/day/alex").json()
        assert day["pool_locked"] and day["chores_left"] == 1
        dishes = day["chores"][0]["id"]
        car = day["pool"][0]["id"]

        r = c.post(f"/api/chores/assignments/{car}/claim", json={"person": "alex"})
        assert r.status_code == 409 and "1 to go" in r.json()["detail"]

        assert c.post(f"/api/chores/assignments/{dishes}/done", json={"person": "alex"}).status_code == 200
        assert c.post(f"/api/chores/assignments/{car}/claim", json={"person": "alex"}).status_code == 200
        assert c.post(f"/api/chores/assignments/{car}/done", json={"person": "alex"}).status_code == 200

        q = c.get("/api/chores/approvals").json()
        assert {x["name"] for x in q["chores"]} == {"Dishes", "Wash car"}

        assert c.post(f"/api/chores/assignments/{dishes}/approve", json={"person": "sam"}).status_code == 403
        for a in (dishes, car):
            assert c.post(f"/api/chores/assignments/{a}/approve", json={"person": "dad"}).status_code == 200
        bal = c.get("/api/chores/balances").json()["alex"]
        assert bal["points"] == 3 and bal["money_cents"] == 500


def test_validation_errors_are_friendly(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.post("/api/chores", json={"actor": "dad", "name": "Dishes", "frequency": "recurring",
                                        "assignment": "fixed", "person": "alex", "amount": 3,
                                        "pay_type": "money", "weekdays": "0"})
        assert r.status_code == 409 and "Money" in r.json()["detail"]
        assert c.get("/api/chores/day/nobody").status_code == 404


def test_rewards_over_http(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.post("/api/chores/rewards", json={"actor": "mom", "name": "Pick the movie",
                                                "cost": 20, "available_to": ["alex", "sam"]})
        rid = r.json()["id"]
        assert [x["name"] for x in c.get("/api/chores/rewards?person=sam").json()["rewards"]] == ["Pick the movie"]
        r = c.post(f"/api/chores/rewards/{rid}/redeem", json={"person": "sam"})
        assert r.status_code == 409 and "Not enough" in r.json()["detail"]
