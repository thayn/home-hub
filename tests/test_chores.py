from collections import Counter
from datetime import date, datetime, timedelta

import pytest
from home_hub.chores import ChoreEngine, ChoreError, Roster, connect

MON = date(2026, 12, 7)  # a Monday
KIDS = ("alex", "sam", "jo")
ROSTER = Roster(kids=KIDS, parents=("dad", "mom"))
EVERY_DAY = "0123456"


@pytest.fixture
def eng():
    clock = {"today": MON}
    e = ChoreEngine(connect(":memory:"), ROSTER, today=lambda: clock["today"])
    e.clock = clock  # tests move time by setting e.clock["today"]
    return e


def mine(e, kid, day=MON):
    return {c["name"]: c for c in e.kid_day(kid, day)["chores"]}


# ------------------------------------------------------------------ setup rules


def test_money_only_for_pool(eng):
    with pytest.raises(ChoreError, match="Money"):
        eng.add_chore("Dishes", frequency="recurring", assignment="fixed", person="alex",
                      weekdays=EVERY_DAY, amount=300, pay_type="money")
    eng.add_chore("Wash car", frequency="recurring", assignment="pool", weekdays="5",
                  amount=500, pay_type="money")


def test_shared_needs_two_kids_and_recurring(eng):
    with pytest.raises(ChoreError, match="two kids"):
        eng.add_chore("Dishes", frequency="recurring", assignment="shared",
                      members=["alex"], weekdays=EVERY_DAY, amount=3)
    with pytest.raises(ChoreError, match="one-time"):
        eng.add_chore("Leaves", frequency="one_time", assignment="shared",
                      members=["alex", "sam"], due_date=MON, amount=5)


def test_recurring_needs_days(eng):
    with pytest.raises(ChoreError, match="day"):
        eng.add_chore("Dishes", frequency="recurring", assignment="fixed", person="alex", amount=1)


# --------------------------------------------------------------------- planning


def test_fixed_recurring_only_on_its_weekdays(eng):
    eng.add_chore("Recycling", frequency="recurring", assignment="fixed", person="sam",
                  weekdays="3", amount=2)  # Thursdays
    for i in range(7):
        eng.plan_day(MON + timedelta(i))
    days = [r["day"] for r in eng.db.execute("SELECT day FROM assignments")]
    assert days == [(MON + timedelta(3)).isoformat()]


def test_plan_is_idempotent(eng):
    eng.add_chore("Dishes", frequency="recurring", assignment="shared",
                  members=list(KIDS), weekdays=EVERY_DAY, amount=3)
    eng.plan_day(MON)
    eng.plan_day(MON)
    assert eng.db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 1


def test_one_time_lands_on_its_date(eng):
    eng.add_chore("Rake leaves", frequency="one_time", assignment="fixed", person="jo",
                  due_date=MON + timedelta(2), amount=5)
    eng.plan_day(MON)
    eng.plan_day(MON + timedelta(2))
    assert "Rake leaves" not in mine(eng, "jo", MON)
    assert "Rake leaves" in mine(eng, "jo", MON + timedelta(2))


def who_had(e, name):
    return [r["person"] for r in e.db.execute(
        "SELECT a.person FROM assignments a JOIN chores c ON c.id = a.chore_id"
        " WHERE c.name = ? ORDER BY a.day", (name,))]


def test_shared_chore_rotates_in_household_order(eng):
    eng.add_chore("Dishes", frequency="recurring", assignment="shared",
                  members=["jo", "alex", "sam"], weekdays=EVERY_DAY, amount=3)
    for i in range(7):
        eng.plan_day(MON + timedelta(i))
    assert who_had(eng, "Dishes") == ["alex", "sam", "jo", "alex", "sam", "jo", "alex"]


def test_several_shared_chores_stay_spread_out(eng):
    for name in ("Dishes", "Trash", "Table"):
        eng.add_chore(name, frequency="recurring", assignment="shared",
                      members=list(KIDS), weekdays=EVERY_DAY, amount=2)
    for i in range(9):
        eng.plan_day(MON + timedelta(i))
    for i in range(9):
        day = (MON + timedelta(i)).isoformat()
        kids = [r["person"] for r in eng.db.execute(
            "SELECT person FROM assignments WHERE day = ?", (day,))]
        assert sorted(kids) == sorted(KIDS)  # one each, every day
    assert Counter(who_had(eng, "Dishes")) == {"alex": 3, "sam": 3, "jo": 3}


def test_rotation_only_counts_days_the_chore_is_due(eng):
    eng.add_chore("Mow", frequency="recurring", assignment="shared",
                  members=["alex", "sam"], weekdays="5", amount=5)  # Saturdays
    for i in range(21):
        eng.plan_day(MON + timedelta(i))
    assert who_had(eng, "Mow") == ["alex", "sam", "alex"]


def test_away_kid_is_skipped_and_rotation_continues(eng):
    eng.add_chore("Dishes", frequency="recurring", assignment="shared",
                  members=list(KIDS), weekdays=EVERY_DAY, amount=3)
    eng.set_away("sam", MON + timedelta(1))
    for i in range(4):
        eng.plan_day(MON + timedelta(i))
    assert who_had(eng, "Dishes") == ["alex", "jo", "alex", "sam"]


def test_removed_member_restarts_cleanly(eng):
    cid = eng.add_chore("Dishes", frequency="recurring", assignment="shared",
                        members=["alex", "sam"], weekdays=EVERY_DAY, amount=3)
    eng.plan_day(MON)
    eng.db.execute("UPDATE rotation SET last = 'gone' WHERE chore_id = ?", (cid,))
    eng.plan_day(MON + timedelta(1))
    assert who_had(eng, "Dishes")[1] in ("alex", "sam")


def test_plan_is_reproducible(eng):
    def run():
        e = ChoreEngine(connect(":memory:"), ROSTER, today=lambda: MON)
        e.add_chore("Dishes", frequency="recurring", assignment="shared",
                    members=list(KIDS), weekdays=EVERY_DAY, amount=3)
        for i in range(5):
            e.plan_day(MON + timedelta(i))
        return who_had(e, "Dishes")
    assert run() == run()


def test_away_kid_skipped(eng):
    eng.add_chore("Dishes", frequency="recurring", assignment="shared",
                  members=["alex", "sam"], weekdays=EVERY_DAY, amount=3)
    eng.add_chore("Bed", frequency="recurring", assignment="fixed", person="alex",
                  weekdays=EVERY_DAY, amount=1)
    eng.set_away("alex", MON)
    eng.plan_day(MON)
    assert mine(eng, "alex") == {}
    assert "Dishes" in mine(eng, "sam")


def test_chore_added_midday_appears_today(eng):
    eng.refresh(MON)
    eng.add_chore("Extra: garage", frequency="recurring", assignment="pool",
                  weekdays=EVERY_DAY, amount=8)
    assert [p["name"] for p in eng.kid_day("alex", MON)["pool"]] == ["Extra: garage"]


def test_past_days_expire(eng):
    eng.add_chore("Bed", frequency="recurring", assignment="fixed", person="alex",
                  weekdays=EVERY_DAY, amount=1)
    eng.refresh(MON)
    eng.refresh(MON + timedelta(1))
    status = eng.db.execute("SELECT status FROM assignments WHERE day = ?", (MON.isoformat(),)).fetchone()[0]
    assert status == "expired"


# --------------------------------------------------------------- pool + approval


def setup_day(eng):
    eng.add_chore("Dishes", frequency="recurring", assignment="fixed", person="alex",
                  weekdays=EVERY_DAY, amount=3)
    eng.add_chore("Room", frequency="recurring", assignment="fixed", person="alex",
                  weekdays=EVERY_DAY, amount=2)
    car = eng.add_chore("Wash car", frequency="one_time", assignment="pool",
                        amount=500, pay_type="money")
    eng.add_chore("Garage", frequency="one_time", assignment="pool", amount=8)
    eng.refresh(MON)
    return car


def test_pool_locked_until_assigned_chores_approved(eng):
    setup_day(eng)
    day = eng.kid_day("alex", MON)
    assert day["pool_locked"] and day["chores_left"] == 2
    car = next(p for p in day["pool"] if p["name"] == "Wash car")
    with pytest.raises(ChoreError, match="2 to go"):
        eng.claim(car["id"], "alex", MON)
    chores = mine(eng, "alex")
    for c in chores.values():
        eng.mark_done(c["id"], "alex", MON)
    # Checked off but not approved: still locked, and the kid is told why.
    day = eng.kid_day("alex", MON)
    assert day["pool_locked"] and day["chores_todo"] == 0 and day["chores_waiting"] == 2
    with pytest.raises(ChoreError, match="approves"):
        eng.claim(car["id"], "alex", MON)
    eng.approve(chores["Dishes"]["id"], "dad")
    assert eng.kid_day("alex", MON)["chores_left"] == 1
    eng.approve(chores["Room"]["id"], "mom")
    assert not eng.kid_day("alex", MON)["pool_locked"]
    eng.claim(car["id"], "alex", MON)
    assert "Wash car" in mine(eng, "alex")


def test_kid_with_no_chores_can_claim(eng):
    setup_day(eng)
    garage = next(p for p in eng.kid_day("sam", MON)["pool"] if p["name"] == "Garage")
    eng.claim(garage["id"], "sam", MON)


def test_one_open_claim_at_a_time_and_no_double_claim(eng):
    setup_day(eng)
    pool = {p["name"]: p["id"] for p in eng.kid_day("sam", MON)["pool"]}
    eng.claim(pool["Garage"], "sam", MON)
    with pytest.raises(ChoreError, match="already claimed"):
        eng.claim(pool["Wash car"], "sam", MON)
    with pytest.raises(ChoreError, match="Someone already"):
        eng.claim(pool["Garage"], "jo", MON)
    eng.mark_done(pool["Garage"], "sam", MON)
    eng.claim(pool["Wash car"], "sam", MON)  # finished the first, so allowed


def test_approve_pays_ledger_reject_reopens(eng):
    car = setup_day(eng)
    chores = mine(eng, "alex")
    for c in chores.values():
        eng.mark_done(c["id"], "alex", MON)
    assert eng.balances("alex")["pending_points"] == 5
    with pytest.raises(ChoreError, match="parent"):
        eng.approve(chores["Dishes"]["id"], "alex")
    eng.approve(chores["Dishes"]["id"], "dad")
    eng.reject(chores["Room"]["id"], "mom")
    b = eng.balances("alex")
    assert b["points"] == 3 and b["pending_points"] == 0
    assert mine(eng, "alex")["Room"]["status"] == "open"
    # Pool unlocks again only after the redo is checked off and approved.
    assert eng.kid_day("alex", MON)["pool_locked"]
    eng.mark_done(chores["Room"]["id"], "alex", MON)
    assert eng.kid_day("alex", MON)["pool_locked"]
    eng.approve(chores["Room"]["id"], "dad")
    pool_car = eng.db.execute("SELECT id FROM assignments WHERE chore_id = ?", (car,)).fetchone()[0]
    eng.claim(pool_car, "alex", MON)
    eng.mark_done(pool_car, "alex", MON)
    eng.approve(pool_car, "mom")
    assert eng.balances("alex")["money_cents"] == 500


def test_cannot_check_off_someone_elses_or_old_chore(eng):
    setup_day(eng)
    dishes = mine(eng, "alex")["Dishes"]
    with pytest.raises(ChoreError, match="someone else"):
        eng.mark_done(dishes["id"], "sam", MON)
    with pytest.raises(ChoreError, match="today"):
        eng.mark_done(dishes["id"], "alex", MON + timedelta(1))


def test_undo_before_approval(eng):
    setup_day(eng)
    dishes = mine(eng, "alex")["Dishes"]
    eng.mark_done(dishes["id"], "alex", MON)
    eng.undo_done(dishes["id"], "alex")
    assert mine(eng, "alex")["Dishes"]["status"] == "open"


def test_approvals_queue(eng):
    setup_day(eng)
    eng.mark_done(mine(eng, "alex")["Dishes"]["id"], "alex", MON)
    q = eng.approvals()
    assert [c["name"] for c in q["chores"]] == ["Dishes"] and q["rewards"] == []


# ---------------------------------------------------------------------- rewards


def earn(eng, kid, points):
    cid = eng.add_chore(f"Earn {points}", frequency="one_time", assignment="fixed",
                        person=kid, due_date=MON, amount=points)
    eng.plan_day(MON)
    aid = eng.db.execute("SELECT id FROM assignments WHERE chore_id = ?", (cid,)).fetchone()[0]
    eng.mark_done(aid, kid, MON)
    eng.approve(aid, "dad")


def test_redeem_holds_points_until_approved(eng):
    eng.refresh(MON)
    movie = eng.add_reward("Pick the movie", 20, ["alex", "sam"])
    with pytest.raises(ChoreError, match="Not enough"):
        eng.redeem(movie, "alex")
    earn(eng, "alex", 25)
    rid = eng.redeem(movie, "alex")
    assert eng.balances("alex")["spendable_points"] == 5
    with pytest.raises(ChoreError, match="Not enough"):
        eng.redeem(movie, "alex")  # held points can't be spent twice
    eng.decide_redemption(rid, "mom", approve=True)
    b = eng.balances("alex")
    assert b["points"] == 5 and b["spendable_points"] == 5


def test_rejected_redemption_releases_hold(eng):
    eng.refresh(MON)
    movie = eng.add_reward("Pick the movie", 20, ["alex"])
    earn(eng, "alex", 20)
    rid = eng.redeem(movie, "alex")
    eng.decide_redemption(rid, "dad", approve=False)
    assert eng.balances("alex")["spendable_points"] == 20


def test_reward_only_for_listed_kids(eng):
    late = eng.add_reward("Stay up late", 10, ["jo"])
    earn(eng, "alex", 50)
    with pytest.raises(ChoreError, match="isn't available"):
        eng.redeem(late, "alex")
    assert [r["name"] for r in eng.rewards("jo")] == ["Stay up late"]
    assert eng.rewards("alex") == []


def test_pay_out_money(eng):
    car = setup_day(eng)
    for c in mine(eng, "alex").values():
        eng.mark_done(c["id"], "alex", MON)
        eng.approve(c["id"], "mom")
    aid = eng.db.execute("SELECT id FROM assignments WHERE chore_id = ?", (car,)).fetchone()[0]
    eng.claim(aid, "alex", MON)
    eng.mark_done(aid, "alex", MON)
    eng.approve(aid, "dad")
    with pytest.raises(ChoreError):
        eng.pay_out("alex", 600, "dad")
    eng.pay_out("alex", 500, "dad")
    assert eng.balances("alex")["money_cents"] == 0


def test_deactivate_removes_future_open_assignments(eng):
    cid = eng.add_chore("Dishes", frequency="recurring", assignment="fixed", person="alex",
                        weekdays=EVERY_DAY, amount=3)
    eng.refresh(MON)  # plans today + tomorrow
    eng.deactivate_chore(cid)
    # Unchecked copies for today and tomorrow both go (today's used to linger: bug).
    assert eng.db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 0
    assert eng.chores() == []


# ------------------------------------------------------- pool chores as a library


def test_pool_chore_stays_up_until_done(eng):
    eng.add_chore("Wash car", frequency="one_time", assignment="pool", amount=500, pay_type="money")
    for i in range(5):
        eng.refresh(MON + timedelta(i))
    assert [p["name"] for p in eng.kid_day("sam", MON + timedelta(4))["pool"]] == ["Wash car"]
    assert eng.pool_library()[0]["state"] == "posted"


def test_unfinished_claim_returns_to_pool_next_day(eng):
    eng.add_chore("Garage", frequency="recurring", assignment="pool", amount=8)
    eng.refresh(MON)
    aid = eng.kid_day("sam", MON)["pool"][0]["id"]
    eng.claim(aid, "sam", MON)
    assert eng.pool_library()[0] == {**eng.pool_library()[0], "state": "claimed", "person": "sam"}
    assert eng.kid_day("jo", MON)["pool"] == []
    tue = MON + timedelta(1)
    eng.clock["today"] = tue
    eng.refresh(tue)
    assert [p["id"] for p in eng.kid_day("jo", tue)["pool"]] == [aid]  # back up for grabs
    assert "Garage" not in mine(eng, "sam", tue)
    eng.claim(aid, "jo", tue)


def test_finished_pool_chore_returns_to_library_until_reposted(eng):
    cid = eng.add_chore("Wash car", frequency="one_time", assignment="pool", amount=500,
                        pay_type="money")
    eng.refresh(MON)
    aid = eng.kid_day("sam", MON)["pool"][0]["id"]
    eng.claim(aid, "sam", MON)
    eng.mark_done(aid, "sam", MON)
    assert eng.pool_library()[0]["state"] == "waiting"
    with pytest.raises(ChoreError, match="already up"):
        eng.post_pool_chore(cid)  # still out (awaiting approval)
    eng.approve(aid, "mom")
    lib = eng.pool_library()[0]
    assert lib["state"] == "library" and lib["last_done"]
    later = MON + timedelta(10)
    eng.clock["today"] = later
    eng.refresh(later)
    assert eng.kid_day("jo", later)["pool"] == []  # not claimable until re-posted
    eng.post_pool_chore(cid)
    assert [p["name"] for p in eng.kid_day("jo", later)["pool"]] == ["Wash car"]


def test_take_down_only_unclaimed_extra(eng):
    cid = eng.add_chore("Garage", frequency="recurring", assignment="pool", amount=8)
    eng.refresh(MON)
    eng.unpost_pool_chore(cid)
    assert eng.pool_library()[0]["state"] == "library"
    eng.post_pool_chore(cid)
    aid = eng.kid_day("sam", MON)["pool"][0]["id"]
    eng.claim(aid, "sam", MON)
    with pytest.raises(ChoreError, match="unclaimed"):
        eng.unpost_pool_chore(cid)


def test_pool_chores_are_never_scheduled(eng):
    eng.add_chore("Garage", frequency="recurring", assignment="pool", weekdays=EVERY_DAY, amount=8)
    for i in range(7):
        eng.refresh(MON + timedelta(i))
    assert eng.db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 1  # the one posting


def test_evening_claim_released_next_morning_with_household_clock():
    # Household clock at 9pm Monday (the server may be on UTC; that must not matter).
    t = {"now": datetime(2020, 3, 2, 21, 0)}  # in the past, so the real clock would disagree
    e = ChoreEngine(connect(":memory:"), ROSTER, now=lambda: t["now"])
    e.add_chore("Garage", frequency="one_time", assignment="pool", amount=8)
    e.refresh(e.today())
    aid = e.kid_day("sam", e.today())["pool"][0]["id"]
    e.claim(aid, "sam", e.today())
    t["now"] = datetime(2020, 3, 3, 7, 0)  # next morning, household time
    e.refresh(e.today())
    assert [p["id"] for p in e.kid_day("jo", e.today())["pool"]] == [aid]


# ------------------------------------------------------------------- reward goal


def test_goal_suggests_until_chosen_then_tracks(eng):
    eng.refresh(MON)
    late = eng.add_reward("Stay up late", 25, ["alex"])
    movie = eng.add_reward("Pick the movie", 60, ["alex"])
    g = eng.goal("alex")
    assert g["name"] == "Stay up late" and not g["chosen"] and g["have"] == 0
    eng.set_goal("alex", movie)
    earn(eng, "alex", 30)
    g = eng.goal("alex")
    assert (g["name"], g["chosen"], g["have"], g["cost"], g["ready"]) == ("Pick the movie", True, 30, 60, False)
    eng.set_goal("alex", late)
    assert eng.goal("alex")["ready"]


def test_goal_counts_waiting_and_rejects_unavailable(eng):
    eng.refresh(MON)
    movie = eng.add_reward("Pick the movie", 60, ["alex"])
    only_jo = eng.add_reward("Jo's treat", 10, ["jo"])
    with pytest.raises(ChoreError, match="isn't available"):
        eng.set_goal("alex", only_jo)
    eng.set_goal("alex", movie)
    cid = eng.add_chore("Dishes", frequency="one_time", assignment="fixed", person="alex",
                        due_date=MON, amount=4)
    eng.plan_day(MON)
    aid = eng.db.execute("SELECT id FROM assignments WHERE chore_id = ?", (cid,)).fetchone()[0]
    eng.mark_done(aid, "alex", MON)
    assert eng.goal("alex")["waiting"] == 4 and eng.goal("alex")["have"] == 0
    eng.set_goal("alex", None)
    assert not eng.goal("alex")["chosen"]


def test_no_rewards_no_goal(eng):
    assert eng.goal("alex") is None


# ------------------------------------------------------ assigned to several kids


def test_assigned_to_several_kids_gives_each_their_own_copy(eng):
    eng.add_chore("Make bed", frequency="recurring", assignment="fixed",
                  members=["alex", "jo"], weekdays=EVERY_DAY, amount=1)
    eng.refresh(MON)
    assert "Make bed" in mine(eng, "alex") and "Make bed" in mine(eng, "jo")
    assert "Make bed" not in mine(eng, "sam")
    # Each copy is independent: one kid checking off doesn't touch the other's.
    eng.mark_done(mine(eng, "alex")["Make bed"]["id"], "alex", MON)
    assert mine(eng, "jo")["Make bed"]["status"] == "open"
    assert eng.kid_day("jo", MON)["chores_left"] == 1


def test_assigned_copies_are_idempotent_and_skip_away_kids(eng):
    eng.add_chore("Make bed", frequency="recurring", assignment="fixed",
                  members=list(KIDS), weekdays=EVERY_DAY, amount=1)
    eng.set_away("sam", MON + timedelta(1))
    for _ in range(2):
        eng.refresh(MON)
    n = eng.db.execute("SELECT COUNT(*) FROM assignments WHERE day = ?", (MON.isoformat(),)).fetchone()[0]
    assert n == 3
    tue = (MON + timedelta(1)).isoformat()
    who = {r[0] for r in eng.db.execute("SELECT person FROM assignments WHERE day = ?", (tue,))}
    assert who == {"alex", "jo"}


def test_assign_needs_a_kid_and_person_still_works(eng):
    with pytest.raises(ChoreError, match="at least one kid"):
        eng.add_chore("Bed", frequency="recurring", assignment="fixed", members=[],
                      weekdays=EVERY_DAY, amount=1)
    cid = eng.add_chore("Bed", frequency="recurring", assignment="fixed", person="sam",
                        weekdays=EVERY_DAY, amount=1)
    assert next(c for c in eng.chores() if c["id"] == cid)["members"] == ["sam"]


def test_legacy_single_person_fixed_chore_still_planned(eng):
    # Rows saved before multi-kid assign stored the kid in chores.person only.
    eng.db.execute(
        "INSERT INTO chores (name, frequency, assignment, pay_type, amount, weekdays, person, created_at)"
        " VALUES ('Old chore', 'recurring', 'fixed', 'points', 2, '0123456', 'jo', '2026-12-01T00:00:00')")
    eng.refresh(MON)
    assert "Old chore" in mine(eng, "jo")
    assert next(c for c in eng.chores() if c["name"] == "Old chore")["members"] == ["jo"]


# ------------------------------------------------------------- removing chores


def test_removed_chore_leaves_todays_kid_page(eng):
    cid = eng.add_chore("Dishes", frequency="recurring", assignment="fixed",
                        members=["alex", "jo"], weekdays=EVERY_DAY, amount=3)
    eng.refresh(MON)
    eng.mark_done(mine(eng, "jo")["Dishes"]["id"], "jo", MON)  # Jo already did it
    eng.deactivate_chore(cid)
    eng.refresh(MON)
    assert "Dishes" not in mine(eng, "alex")                    # unchecked copy gone
    assert mine(eng, "jo")["Dishes"]["status"] == "done"        # done copy kept…
    assert [c["name"] for c in eng.approvals()["chores"]] == ["Dishes"]  # …and approvable
    assert eng.kid_day("alex", MON)["chores_left"] == 0         # no longer blocks extras


def test_removed_extra_disappears_even_if_claimed(eng):
    cid = eng.add_chore("Garage", frequency="one_time", assignment="pool", amount=8)
    eng.refresh(MON)
    aid = eng.kid_day("sam", MON)["pool"][0]["id"]
    eng.claim(aid, "sam", MON)
    eng.deactivate_chore(cid)
    assert "Garage" not in mine(eng, "sam")
    assert eng.kid_day("jo", MON)["pool"] == []


def test_chores_removed_before_the_fix_are_cleaned_up(eng):
    cid = eng.add_chore("Dishes", frequency="recurring", assignment="fixed", person="alex",
                        weekdays=EVERY_DAY, amount=3)
    eng.refresh(MON)
    # Old behaviour: chore marked inactive but today's copy left behind.
    eng.db.execute("UPDATE chores SET active = 0 WHERE id = ?", (cid,))
    assert "Dishes" in mine(eng, "alex")
    eng.refresh(MON)
    assert "Dishes" not in mine(eng, "alex")


def test_past_history_of_removed_chore_kept(eng):
    cid = eng.add_chore("Dishes", frequency="recurring", assignment="fixed", person="alex",
                        weekdays=EVERY_DAY, amount=3)
    eng.refresh(MON)
    tue = MON + timedelta(1)
    eng.clock["today"] = tue
    eng.refresh(tue)
    eng.deactivate_chore(cid)
    statuses = [r[0] for r in eng.db.execute(
        "SELECT status FROM assignments WHERE chore_id = ? AND day = ?", (cid, MON.isoformat()))]
    assert statuses == ["expired"]


def test_kid_list_order_one_time_then_rotating_then_everyday_then_extras(eng):
    eng.add_chore("Brush teeth", frequency="recurring", assignment="fixed", members=["alex"],
                  weekdays=EVERY_DAY, amount=1)
    eng.add_chore("Dishes", frequency="recurring", assignment="shared", members=["alex", "sam"],
                  weekdays=EVERY_DAY, amount=3)
    eng.add_chore("Make bed", frequency="recurring", assignment="fixed", members=["alex"],
                  weekdays=EVERY_DAY, amount=1)
    eng.add_chore("Rake leaves", frequency="one_time", assignment="fixed", person="alex",
                  due_date=MON, amount=5)
    eng.add_chore("Wash car", frequency="on_demand", assignment="pool", amount=300, pay_type="money")
    eng.plan_day(MON)
    alex = eng.kid_day("alex", MON)["chores"]  # Dishes' first turn: alex (household order)
    for c in alex:  # extras unlock only once today's chores are approved
        eng.mark_done(c["id"], "alex", MON)
        eng.approve(c["id"], "dad")
    car = next(c for c in eng.kid_day("alex", MON)["pool"] if c["name"] == "Wash car")
    eng.claim(car["id"], "alex", MON)
    names = [c["name"] for c in eng.kid_day("alex", MON)["chores"]]
    assert names == ["Rake leaves", "Dishes", "Brush teeth", "Make bed", "Wash car"]


# ---------------------------------------------------------------- week chart


def week_names(e, start=MON, days=7):
    w = e.week(start, days)
    return {d["date"]: {k: [c["name"] for c in v["chores"]] for k, v in d["kids"].items()}
            for d in w["days"]}


def test_refresh_plans_a_week_ahead_and_week_shows_it(eng):
    eng.add_chore("Dishes", frequency="recurring", assignment="shared", members=list(KIDS),
                  weekdays=EVERY_DAY, amount=3)
    eng.add_chore("Bed", frequency="recurring", assignment="fixed", members=["alex"],
                  weekdays="01234", amount=1)  # weekdays only
    eng.refresh(MON)
    planned = {r["day"] for r in eng.db.execute("SELECT day FROM planned_days")}
    assert {(MON + timedelta(i)).isoformat() for i in range(7)} <= planned
    grid = week_names(eng)
    dishes = [next(k for k, v in grid[(MON + timedelta(i)).isoformat()].items() if "Dishes" in v)
              for i in range(7)]
    assert dishes == ["alex", "sam", "jo", "alex", "sam", "jo", "alex"]  # rotation, in order
    assert "Bed" in grid[MON.isoformat()]["alex"] and "Bed" not in grid[(MON + timedelta(5)).isoformat()]["alex"]


def test_week_beyond_planning_window_is_marked_unplanned(eng):
    w = eng.week(MON + timedelta(10), 7)
    assert [d["planned"] for d in w["days"]] == [True] * 4 + [False] * 3


def test_move_to_another_kid_and_day(eng):
    eng.add_chore("Trash", frequency="recurring", assignment="fixed", members=["alex"],
                  weekdays=EVERY_DAY, amount=2)
    eng.refresh(MON)
    tue = (MON + timedelta(1)).isoformat()
    aid = eng.db.execute("SELECT id FROM assignments WHERE person='alex' AND day=?", (tue,)).fetchone()["id"]
    eng.move(aid, "sam", MON + timedelta(2))
    grid = week_names(eng)
    assert grid[tue]["alex"] == [] and grid[(MON + timedelta(2)).isoformat()]["sam"] == ["Trash"]
    # alex already has Trash on Wednesday: moving another copy there is refused
    wed_alex = eng.db.execute("SELECT id FROM assignments WHERE person='alex' AND day=?",
                              ((MON + timedelta(3)).isoformat(),)).fetchone()["id"]
    with pytest.raises(ChoreError, match="already"):
        eng.move(wed_alex, "sam", MON + timedelta(2))


@pytest.mark.parametrize(("setup", "msg"), [
    ("done", "already done"), ("past", "today and later"), ("far", "too far"), ("parent", "kids"),
])
def test_move_refusals(eng, setup, msg):
    eng.add_chore("Trash", frequency="recurring", assignment="fixed", members=["alex"],
                  weekdays=EVERY_DAY, amount=2)
    eng.refresh(MON)
    aid = eng.db.execute("SELECT id FROM assignments WHERE person='alex' AND day=?",
                         (MON.isoformat(),)).fetchone()["id"]
    target, day = "sam", MON + timedelta(1)
    if setup == "done":
        eng.mark_done(aid, "alex", MON)
    elif setup == "past":
        day = MON - timedelta(1)
    elif setup == "far":
        day = MON + timedelta(30)
    else:
        target = "dad"
    with pytest.raises(ChoreError, match=msg):
        eng.move(aid, target, day)


def test_away_on_a_planned_day_hands_off_and_back_restores(eng):
    eng.add_chore("Dishes", frequency="recurring", assignment="shared", members=list(KIDS),
                  weekdays=EVERY_DAY, amount=3)
    eng.add_chore("Bed", frequency="recurring", assignment="fixed", members=["alex", "sam"],
                  weekdays=EVERY_DAY, amount=1)
    eng.refresh(MON)
    thu = MON + timedelta(3)  # alex has Dishes on Thursday (see rotation above)
    assert week_names(eng)[thu.isoformat()]["alex"] == ["Dishes", "Bed"]
    eng.set_away("alex", thu)
    day = week_names(eng)[thu.isoformat()]
    assert day["alex"] == [] and "Dishes" in day["sam"]  # next in line after alex
    assert eng.week(MON)["days"][3]["kids"]["alex"]["away"] is True
    eng.set_away("alex", thu, away=False)
    assert week_names(eng)[thu.isoformat()]["alex"] == ["Bed"]  # everyday chores come back
