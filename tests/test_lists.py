import json
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from home_hub import config
from home_hub.household import load_household

HA = "http://ha.test:8123"
EXAMPLE = Path(__file__).resolve().parents[1] / "household.example.toml"
GET = f"{HA}/api/services/todo/get_items"
ADD = f"{HA}/api/services/todo/add_item"
UPD = f"{HA}/api/services/todo/update_item"


def make_client(monkeypatch) -> TestClient:
    monkeypatch.setenv("HA_URL", HA)
    monkeypatch.setenv("HA_TOKEN", "test-token")
    monkeypatch.setenv("HOUSEHOLD_FILE", str(EXAMPLE))
    config.get_settings.cache_clear()
    from home_hub.main import app

    return TestClient(app)


def items_response(entity_id, items):
    return httpx.Response(
        200, json={"changed_states": [], "service_response": {entity_id: {"items": items}}}
    )


def test_lists_parsed_with_slug_and_default():
    hh = load_household(EXAMPLE)
    assert list(hh.lists) == ["grocery", "costco"]
    assert hh.lists["grocery"].default and not hh.lists["costco"].default


def test_two_defaults_rejected(tmp_path):
    p = tmp_path / "h.toml"
    p.write_text('[[lists]]\nname="A"\nentity_id="todo.a"\ndefault=true\n'
                 '[[lists]]\nname="B"\nentity_id="todo.b"\ndefault=true\n')
    with pytest.raises(ValueError, match="default"):
        load_household(p)


@respx.mock
def test_items_open_first(monkeypatch):
    route = respx.post(GET).mock(return_value=items_response("todo.grocery", [
        {"uid": "1", "summary": "Bananas", "status": "completed"},
        {"uid": "2", "summary": "Milk", "status": "needs_action"},
    ]))
    with make_client(monkeypatch) as c:
        body = c.get("/api/lists/grocery/items").json()
    assert [i["name"] for i in body["items"]] == ["Milk", "Bananas"]
    assert body["items"][1]["done"] is True
    sent = json.loads(route.calls[0].request.content)
    assert sent["entity_id"] == "todo.grocery"
    assert "return_response" in str(route.calls[0].request.url)


@respx.mock
def test_unlisted_list_never_reaches_ha(monkeypatch):
    route = respx.post(GET)
    with make_client(monkeypatch) as c:
        assert c.get("/api/lists/christmas-gifts/items").status_code == 404
        assert c.post("/api/lists/christmas-gifts/items", json={"name": "x"}).status_code == 404
        assert c.patch("/api/lists/christmas-gifts/items/1", json={"done": True}).status_code == 404
    assert not route.called


@respx.mock
def test_add_and_check_off(monkeypatch):
    add = respx.post(ADD).mock(return_value=httpx.Response(200, json=[]))
    upd = respx.post(UPD).mock(return_value=httpx.Response(200, json=[]))
    with make_client(monkeypatch) as c:
        assert c.post("/api/lists/costco/items", json={"name": "  Paper towels "}).status_code == 201
        assert c.patch("/api/lists/costco/items/abc", json={"done": True}).status_code == 200
    assert json.loads(add.calls[0].request.content) == {"entity_id": "todo.costco", "item": "Paper towels"}
    assert json.loads(upd.calls[0].request.content) == {
        "entity_id": "todo.costco", "item": "abc", "status": "completed"}


@respx.mock
def test_blank_item_rejected(monkeypatch):
    add = respx.post(ADD)
    with make_client(monkeypatch) as c:
        assert c.post("/api/lists/grocery/items", json={"name": "   "}).status_code == 422
    assert not add.called


@respx.mock
def test_list_overview_counts_open_and_survives_errors(monkeypatch):
    def handler(request):
        eid = json.loads(request.content)["entity_id"]
        if eid == "todo.costco":
            return httpx.Response(500)
        return items_response(eid, [{"uid": "1", "summary": "Milk", "status": "needs_action"},
                                    {"uid": "2", "summary": "Eggs", "status": "completed"}])
    respx.post(GET).mock(side_effect=handler)
    with make_client(monkeypatch) as c:
        lists = c.get("/api/lists").json()["lists"]
    assert lists == [
        {"id": "grocery", "name": "Grocery", "default": True, "open": 1},
        {"id": "costco", "name": "Costco", "default": False, "open": None},
    ]


@respx.mock
def test_delete_item(monkeypatch):
    rm = respx.post(f"{HA}/api/services/todo/remove_item").mock(return_value=httpx.Response(200, json=[]))
    with make_client(monkeypatch) as c:
        assert c.delete("/api/lists/grocery/items/abc").status_code == 200
        assert c.delete("/api/lists/christmas-gifts/items/abc").status_code == 404  # allowlist
    assert len(rm.calls) == 1
    assert json.loads(rm.calls[0].request.content) == {"entity_id": "todo.grocery", "item": "abc"}


RM = f"{HA}/api/services/todo/remove_item"


def _items_for(request):
    body = json.loads(request.content)
    if body["entity_id"] == "todo.grocery":
        return items_response("todo.grocery", [{"uid": "u1", "summary": "Paper towels", "status": "needs_action"}])
    return items_response(body["entity_id"], [])


@respx.mock
def test_move_item_adds_then_removes(monkeypatch):
    respx.post(GET).mock(side_effect=_items_for)
    calls = []
    add = respx.post(ADD).mock(side_effect=lambda r: calls.append(("add", json.loads(r.content)))
                               or httpx.Response(200, json=[]))
    rm = respx.post(RM).mock(side_effect=lambda r: calls.append(("rm", json.loads(r.content)))
                             or httpx.Response(200, json=[]))
    with make_client(monkeypatch) as c:
        r = c.post("/api/lists/grocery/items/u1/move", json={"to": "costco"})
        assert r.status_code == 200 and r.json()["name"] == "Paper towels"
    assert calls == [("add", {"entity_id": "todo.costco", "item": "Paper towels"}),
                     ("rm", {"entity_id": "todo.grocery", "item": "u1"})]
    assert add.called and rm.called


@respx.mock
def test_move_failure_never_loses_the_item(monkeypatch):
    respx.post(GET).mock(side_effect=_items_for)
    respx.post(ADD).mock(return_value=httpx.Response(500))
    rm = respx.post(RM)
    with make_client(monkeypatch) as c:
        assert c.post("/api/lists/grocery/items/u1/move", json={"to": "costco"}).status_code == 502
        assert c.post("/api/lists/grocery/items/gone/move", json={"to": "costco"}).status_code == 404
        assert c.post("/api/lists/grocery/items/u1/move", json={"to": "grocery"}).status_code == 422
        assert c.post("/api/lists/grocery/items/u1/move", json={"to": "gifts"}).status_code == 404
    assert not rm.called


@respx.mock
def test_bulk_add_dedupes_and_reports(monkeypatch):
    added = []
    respx.post(ADD).mock(side_effect=lambda r: added.append(json.loads(r.content)["item"])
                         or httpx.Response(200, json=[]))
    with make_client(monkeypatch) as c:
        r = c.post("/api/lists/grocery/items/bulk", json={"names": ["Onion", " Onion ", "Beef", ""]})
        assert r.status_code == 201 and r.json()["added"] == 2
        assert c.post("/api/lists/gifts/items/bulk", json={"names": ["x"]}).status_code == 404
        assert c.post("/api/lists/grocery/items/bulk", json={"names": []}).status_code == 422
    assert added == ["Onion", "Beef"]


@respx.mock
def test_week_shopping_endpoint_checks_the_default_list(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_FILE", str(tmp_path / "hub.sqlite"))
    respx.post(GET).mock(return_value=items_response("todo.grocery", [
        {"uid": "1", "summary": "Onion", "status": "needs_action"}]))
    with make_client(monkeypatch) as c:
        body = c.get("/api/meals/shopping").json()
        assert body["list"] == {"id": "grocery", "name": "Grocery"} and body["items"] == []
