"""Step 4: review page. The CRM changes only when a person clicks Approve."""
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

import requests
from flask import Flask, abort, redirect, render_template_string, request

import crm

DATA = Path(os.environ.get("DATA_DIR", Path(__file__).with_name("data")))
app = Flask(__name__)
LOCK = threading.Lock()  # one decision at a time, so a double-click cannot create two accounts
FORM_KEY = secrets.token_hex(16)  # stops other websites from submitting this form


class Refused(Exception):
    pass


def read(name, default):
    path = DATA / name
    return json.loads(path.read_text()) if path.exists() else default


def save_decision(pid, record):
    decisions = read("decisions.json", {})
    decisions[pid] = {**decisions.get(pid, {}), **record, "at": datetime.now(timezone.utc).isoformat()}
    temp = DATA / "decisions.tmp"
    temp.write_text(json.dumps(decisions, indent=2))
    temp.replace(DATA / "decisions.json")


def decided(decisions, pid):
    return decisions.get(pid, {}).get("decision") in ("approved", "rejected")


def find_existing(fields):
    """Reuse an account a half-finished earlier attempt already created."""
    for a in crm.get_all("accounts", "account_id"):
        if a["created_by_candidate"] and all(a[k] == fields[k] for k in ("name", "parent_id", "billing_street")):
            return a["account_id"]


def apply(p):
    """Check the live CRM first, then write. Returns what was written."""
    for action in p["actions"]:
        if action["op"] != "update":
            continue
        live = crm.get_account(action["account_id"])
        for field, old in action["before"].items():
            if live[field] != old:
                raise Refused(f"{live['name']} changed since the last run ({field}). Run the pipeline again.")
        if "parent_id" in action["changes"] and live["lifetime_revenue"] > 0 and live["outstanding_ar"] > 0:
            raise Refused("Billing SOP: this account has revenue and unpaid AR, so its parent can't be changed.")
    new_id, log = None, []
    for action in p["actions"]:
        if action["op"] == "create":
            new_id = find_existing(action["fields"])
            if not new_id:
                new_id = crm.send("POST", "accounts", action["fields"]).get("account_id") or find_existing(action["fields"])
            if not new_id:
                raise Refused("The account was sent but its ID could not be found. Check the CRM browser.")
            log.append(f"Created account {new_id}")
        else:
            changes = {k: new_id if v == "$NEW_ACCOUNT_ID" else v for k, v in action["changes"].items()}
            crm.send("PATCH", f"accounts/{action['account_id']}", changes)
            live = crm.get_account(action["account_id"])
            wrong = [k for k, v in changes.items() if live[k] != v]
            if wrong:
                raise Refused(f"The CRM did not save: {', '.join(wrong)}")
            log.append(f"Updated {action['account_id']}: {', '.join(changes)}")
    return log


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Bellhaven review</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{font:16px/1.5 system-ui,sans-serif;max-width:880px;margin:0 auto;padding:24px 16px;color:#1c2430;background:#f5f6f8}
h1{margin:0 0 4px}h2{font-size:18px;margin:0 0 8px}.card{background:#fff;border:1px solid #d5dae1;border-radius:8px;padding:16px;margin:16px 0}
.tag{font-size:13px;color:#46536a}table{border-collapse:collapse;width:100%;margin:8px 0}td,th{border-bottom:1px solid #e4e8ee;padding:6px 8px;text-align:left;overflow-wrap:anywhere}
li{overflow-wrap:anywhere}button{font:inherit;padding:8px 18px;border-radius:6px;border:1px solid #1c2430;background:#fff;cursor:pointer;margin-right:8px}
.yes{background:#17603a;border-color:#17603a;color:#fff}button:disabled{opacity:.45;cursor:not-allowed}.msg{padding:12px 16px;border-radius:8px;background:#fff3cd;border:1px solid #d9b84a}
</style><h1>Bellhaven CRM review</h1>
<p>{{ pending|length }} waiting · {{ counts.approved }} approved · {{ counts.rejected }} rejected</p>
{% if message %}<p class="msg" role="status">{{ message }}</p>{% endif %}
{% if not pending %}<p>Nothing left to review.</p>{% endif %}
{% for p in pending %}<section class="card" id="{{ p.id }}"><h2>{{ p.title }}</h2>
<div class="tag">{{ p.kind }} · {{ p.confidence }} confidence</div>
{% for a in p.actions %}<table><tr><th>{{ 'New account' if a.op == 'create' else a.account_name }}</th><th>Now</th><th>After</th></tr>
{% for k, v in (a.fields if a.op == 'create' else a.changes).items() %}<tr><td>{{ k }}</td>
<td>{{ '' if a.op == 'create' else names.get(a.before[k], a.before[k]) or '(empty)' }}</td>
<td><b>{{ 'the new account' if v == '$NEW_ACCOUNT_ID' else names.get(v, v) }}</b></td></tr>{% endfor %}</table>{% endfor %}
<details open><summary>Evidence</summary><ul>{% for e in p.evidence %}<li>{{ e }}</li>{% endfor %}</ul></details>
{% if p.blocked %}<p class="tag">{{ p.blocked }}</p>{% endif %}
<form method="post" action="/decide/{{ p.id }}" onsubmit="if(this.sent)return false;this.sent=true"><input type="hidden" name="key" value="{{ key }}">
<button class="yes" name="decision" value="approved" {{ 'disabled' if p.blocked }}>Approve</button>
<button name="decision" value="rejected">Reject</button></form></section>{% endfor %}
{% if done %}<h2>Decided</h2><ul>{% for d in done %}<li><b>{{ d.decision }}</b>: {{ d.title }}{% if d.log %} ({{ d.log|join('; ') }}){% endif %}</li>{% endfor %}</ul>{% endif %}
"""


def blocked(p, proposals, decisions):
    first = p.get("depends_on")
    if first and decisions.get(first, {}).get("decision") != "approved" and any(q["id"] == first for q in proposals):
        title = next(q["title"] for q in proposals if q["id"] == first)
        return f"Approve this first: {title}"


def page(message="", status=200):
    proposals, decisions = read("proposals.json", {"proposals": []})["proposals"], read("decisions.json", {})
    pending = [{**p, "blocked": blocked(p, proposals, decisions)} for p in proposals if not decided(decisions, p["id"])]
    done = sorted((d for i, d in decisions.items() if decided(decisions, i)), key=lambda d: d["at"], reverse=True)
    counts = {k: sum(d["decision"] == k for d in done) for k in ("approved", "rejected")}
    names = {a["account_id"]: f"{a['name']} ({a['account_id']})" for a in read("accounts.json", [])}
    return render_template_string(PAGE, pending=pending, done=done, counts=counts, names=names,
                                  key=FORM_KEY, message=message), status


@app.get("/")
def index():
    return page()


@app.post("/decide/<pid>")
def decide(pid):
    with LOCK:
        return decide_once(pid)


def decide_once(pid):
    if not secrets.compare_digest(request.form.get("key", ""), FORM_KEY):
        abort(403)
    choice = request.form.get("decision")
    proposals, decisions = read("proposals.json", {"proposals": []})["proposals"], read("decisions.json", {})
    p = next((q for q in proposals if q["id"] == pid), None)
    if not p or choice not in ("approved", "rejected"):
        abort(400)
    if decided(decisions, pid):
        return redirect("/")
    log = []
    if choice == "approved":
        reason = blocked(p, proposals, decisions)
        if reason:
            return page(reason, 409)
        try:
            log = apply(p)
        except Refused as error:
            return page(f"Not applied: {error}", 409)
        except requests.RequestException as error:
            return page(f"The CRM did not accept this. It is still waiting, so you can try again. ({error})", 502)
    save_decision(pid, {"decision": choice, "title": p["title"], "kind": p["kind"], "log": log})
    return redirect("/")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5055)
