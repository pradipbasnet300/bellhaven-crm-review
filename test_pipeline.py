"""Uses a fake in-memory CRM. No test touches the real one."""
import copy
import json
from pathlib import Path

import pytest

import app as review
import crm
from match import PARENT_NAME, build

FIX = Path("tests")


@pytest.fixture
def world(tmp_path, monkeypatch):
    load = lambda n: json.loads((FIX / f"{n}.json").read_text())
    db = {a["account_id"]: a for a in load("accounts")}
    locations, contacts, writes = load("locations"), load("contacts"), []

    def send(method, path, body):
        writes.append((method, path, body))
        if method == "POST":
            new = {**{k: "" for k in next(iter(db.values()))}, "lifetime_revenue": 0, "outstanding_ar": 0,
                   **body, "account_id": f"NEW{len(db)}", "parent_name": PARENT_NAME, "created_by_candidate": True}
            db[new["account_id"]] = new
            return new
        db[path.split("/")[1]].update(body)
        return db[path.split("/")[1]]

    monkeypatch.setattr(crm, "send", send)
    monkeypatch.setattr(crm, "get_account", lambda i: copy.deepcopy(db[i]))
    monkeypatch.setattr(crm, "get_all", lambda *a: copy.deepcopy(list(db.values())))
    monkeypatch.setattr(review, "DATA", tmp_path)

    def run():
        proposals, confirmed = build(locations, copy.deepcopy(list(db.values())), contacts)
        (tmp_path / "proposals.json").write_text(json.dumps({"proposals": proposals}))
        return proposals, confirmed

    client = review.app.test_client()
    decide = lambda p, d: client.post(f"/decide/{p['id']}", data={"decision": d, "key": review.FORM_KEY})
    return dict(db=db, run=run, decide=decide, writes=writes, client=client, tmp=tmp_path)


def test_approve_all_then_rerun_finds_nothing(world):
    old = copy.deepcopy(world["db"])
    for p in world["run"]()[0]:
        assert world["decide"](p, "approved").status_code == 302, p["title"]
    proposals, confirmed = world["run"]()
    assert proposals == [] and len(confirmed) == 35
    for before in old.values():  # billing SOP: these accounts keep their parent
        if before["lifetime_revenue"] > 0 and before["outstanding_ar"] > 0:
            after = world["db"][before["account_id"]]
            assert {k for k in before if before[k] != after[k]} <= {"chow_current_account"}


def test_reject_writes_nothing_and_stays_decided(world):
    for p in world["run"]()[0]:
        world["decide"](p, "rejected")
    assert world["writes"] == []
    world["run"]()
    assert b"Nothing left to review" in world["client"].get("/").data


def test_approving_twice_creates_one_account(world):
    p = next(p for p in world["run"]()[0] if p["kind"] == "Create account")
    world["decide"](p, "approved"); world["decide"](p, "approved")
    assert len([w for w in world["writes"] if w[0] == "POST"]) == 1


def test_retry_after_failed_link_reuses_the_new_account(world, monkeypatch):
    p = next(p for p in world["run"]()[0] if "SOP" in p["kind"])
    good, failed = crm.send, []

    def flaky(method, path, body):
        if method == "PATCH" and not failed:
            failed.append(1)
            raise review.requests.ConnectionError("offline")
        return good(method, path, body)

    monkeypatch.setattr(crm, "send", flaky)
    assert world["decide"](p, "approved").status_code == 502
    assert world["decide"](p, "approved").status_code == 302
    assert len([w for w in world["writes"] if w[0] == "POST"]) == 1


def test_stops_if_billing_changed_since_the_run(world):
    p = next(p for p in world["run"]()[0] if "Lima" in p["title"])
    world["db"][p["actions"][0]["account_id"]]["outstanding_ar"] = 500
    assert world["decide"](p, "approved").status_code == 409 and world["writes"] == []


def test_duplicate_waits_for_the_account_it_depends_on(world):
    p = next(p for p in world["run"]()[0] if p["depends_on"])
    assert world["decide"](p, "approved").status_code == 409 and world["writes"] == []


def test_other_websites_cannot_submit(world):
    p = world["run"]()[0][0]
    assert world["client"].post(f"/decide/{p['id']}", data={"decision": "approved"}).status_code == 403


def test_daily_run_stops_if_the_website_breaks(tmp_path, monkeypatch):
    import run_daily
    (tmp_path / "locations.json").write_text(json.dumps([{}] * 35))
    monkeypatch.setattr(run_daily, "DATA", tmp_path)
    monkeypatch.setattr(run_daily, "scrape", lambda: [{}] * 3)
    monkeypatch.setattr(run_daily, "get_all", lambda *a: [{}])
    with pytest.raises(SystemExit):
        run_daily.main()
    assert not (tmp_path / "proposals.json").exists()


def test_double_click_creates_one_account(world, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    good = crm.send

    def slow(*args):
        time.sleep(0.2)
        return good(*args)

    monkeypatch.setattr(crm, "send", slow)
    p = next(p for p in world["run"]()[0] if "Tiffin" in p["title"])
    click = lambda _: review.app.test_client().post(
        f"/decide/{p['id']}", data={"decision": "approved", "key": review.FORM_KEY})
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(click, range(2)))
    assert len([w for w in world["writes"] if w[0] == "POST"]) == 1
