"""Step 3: compare the website with the CRM and propose changes.

This file only reads the saved data and writes data/proposals.json.
It never changes the CRM.
"""
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

PARENT_NAME = "Bellhaven Senior Living (Parent Account)"
CARE_TYPE = {"Assisted Living": "Assisted Living", "Memory Support": "Memory Care",
             "Short-Term Rehabilitation & Nursing": "Skilled Nursing"}
WORDS = {"north": "n", "south": "s", "east": "e", "west": "w", "northwest": "nw", "northeast": "ne",
         "southwest": "sw", "southeast": "se", "street": "st", "avenue": "ave", "road": "rd",
         "drive": "dr", "lane": "ln", "boulevard": "blvd", "pike": "pk", "court": "ct", "place": "pl"}


def words(text):
    return re.sub(r"[^a-z0-9 ]", " ", (text or "").lower().replace("&", " and ")).split()


def street_key(text):
    return " ".join(WORDS.get(w, w) for w in words(text))


def name_key(text):
    return " ".join(w for w in words(text) if w != "the")


def digits(text):
    return re.sub(r"\D", "", text or "")


def describe(a):
    return (f"{a['name']} [{a['account_id']}], {a['billing_street']}, {a['billing_city']}, {a['billing_state']} "
            f"{a['billing_zip']}, parent: {a['parent_name'] or 'none'}, revenue {a['lifetime_revenue']}, "
            f"AR {a['outstanding_ar']}")


def is_open(a):
    """Accounts already resolved as a duplicate or an ownership change are finished."""
    return not a["duplicate_of_account"] and not a["chow_current_account"]


def same_place(a, street, city, state, zip_code):
    return (a["billing_state"] == state and street_key(a["billing_street"]) == street_key(street)
            and (a["billing_zip"] == zip_code or a["billing_city"].lower() == city.lower()))


def needs_billing_hold(a):
    """The SOP: revenue history AND unpaid AR means the parent must not change."""
    return a["lifetime_revenue"] > 0 and a["outstanding_ar"] > 0


def proposal(kind, title, actions, evidence, confidence="High", depends_on=None):
    # The ID covers what would change, not names or old values that may drift, so
    # a decision still counts when the pipeline runs again.
    core = [[a["op"], a.get("account_id"), a.get("changes") or
             {k: v for k, v in a["fields"].items() if k != "phone"}] for a in actions]
    key = json.dumps([kind, core], sort_keys=True)
    return {"id": hashlib.sha256(key.encode()).hexdigest()[:12], "kind": kind, "title": title,
            "confidence": confidence, "actions": actions, "evidence": evidence, "depends_on": depends_on}


def update(a, **changes):
    return {"op": "update", "account_id": a["account_id"], "account_name": a["name"],
            "before": {k: a[k] for k in changes}, "changes": changes}


def build(locations, accounts, contacts):
    parent = next(a for a in accounts if a["name"] == PARENT_NAME)["account_id"]
    facilities = [a for a in accounts if "(Parent Account)" not in a["name"] and is_open(a)]
    chow_targets = {a["chow_current_account"] for a in accounts if a["chow_current_account"]}
    people = {}
    for c in contacts:
        people.setdefault(c["account_id"], []).append(c["name"])
    proposals, confirmed, used = [], [], set()

    for loc in locations:
        where = (loc["address"], loc["city"], loc["state"], loc["zip"])
        site = f"Website: {loc['name']}, {loc['address']}, {loc['city']}, {loc['state']} {loc['zip']} ({loc['url']})"
        found = [a for a in facilities if same_place(a, *where)]
        how = "Same street address, city or ZIP, and state"
        if not found:
            found = [a for a in facilities if name_key(a["name"]) == name_key(loc["name"])
                     and a["billing_city"].lower() == loc["city"].lower() and a["billing_state"] == loc["state"]]
            how = "Same name, city and state (street address differs)"

        new = {"name": loc["name"], "parent_id": parent, "billing_street": loc["address"],
               "billing_city": loc["city"], "billing_state": loc["state"], "billing_zip": loc["zip"],
               "care_type": CARE_TYPE[loc["care_offerings"][0]], "phone": loc["phone"], "status": "Active"}

        if not found:
            shared = set(name_key(loc["name"]).split()) - {"bellhaven", "of", "at"}
            near = [a for a in facilities if
                    (a["billing_city"].lower() == loc["city"].lower() and a["billing_state"] == loc["state"])
                    or name_key(a["name"]) == name_key(loc["name"])
                    or (shared and shared <= set(name_key(a["name"]).split()))]
            evidence = [site, "No CRM account has this address, or this name in this city."]
            evidence += [f"Looked at and ruled out (different address): {describe(a)}" for a in near]
            proposals.append(proposal("Create account", f"Create {loc['name']}",
                                      [{"op": "create", "fields": new}], evidence,
                                      "Medium" if near else "High"))
            continue

        def signals(a):
            return {"the old account points to it": a["account_id"] in chow_targets,
                    "already under Bellhaven": a["parent_id"] == parent,
                    "website administrator is a CRM contact": loc["administrator"] in people.get(a["account_id"], []),
                    "same phone": bool(digits(a["phone"])) and digits(a["phone"]) == digits(loc["phone"]),
                    "same name": name_key(a["name"]) == name_key(loc["name"]),
                    "has revenue history": a["lifetime_revenue"] > 0,
                    "has contacts": bool(people.get(a["account_id"]))}

        ranked = sorted(found, key=lambda a: ([not v for v in signals(a).values()], a["account_id"]))
        keep, extras = ranked[0], ranked[1:]
        used.update(a["account_id"] for a in found)
        reasons = [k for k, v in signals(keep).items() if v]
        tie = bool(extras) and signals(keep) == signals(extras[0])
        evidence = [site, f"CRM: {describe(keep)}", f"Match: {how}"]
        if reasons:
            evidence.append("Supporting signs: " + ", ".join(reasons))
        if extras:
            evidence += [f"Also at this address: {describe(a)}" for a in extras]
        if tie:
            evidence.append("Nothing in the data separates these accounts, so the one to keep is a judgment call.")
        confidence = "Medium" if tie else "High"

        changes, main = {}, None
        if name_key(keep["name"]) != name_key(loc["name"]):
            changes["name"] = loc["name"]
        if keep["billing_zip"] != loc["zip"]:
            changes["billing_zip"] = loc["zip"]
        if street_key(keep["billing_street"]) != street_key(loc["address"]):
            evidence.append("Billing address left alone: a PO box can be a valid billing address.")

        if keep["parent_id"] != parent and needs_billing_hold(keep):
            evidence.append(f"Billing SOP: revenue {keep['lifetime_revenue']} and AR {keep['outstanding_ar']}, "
                            "so the old account keeps its parent.")
            main = proposal("Ownership change (billing SOP)", f"New Bellhaven account for {loc['name']}",
                                      [{"op": "create", "fields": new},
                                       update(keep, chow_current_account="$NEW_ACCOUNT_ID")], evidence, confidence)
        else:
            if keep["parent_id"] != parent:
                changes["parent_id"] = parent
                evidence.append(f"Billing SOP checked: revenue {keep['lifetime_revenue']}, AR "
                                f"{keep['outstanding_ar']}, so the parent can be changed directly.")
            if changes:
                kind = "Fix parent" if "parent_id" in changes else "Update details"
                main = proposal(kind, f"{keep['name']} → {loc['name']}" if "name" in changes
                                          else f"{kind}: {loc['name']}", [update(keep, **changes)], evidence, confidence)
            else:
                confirmed.append({"location": loc["name"], "account_id": keep["account_id"], "evidence": evidence})

        if main:
            proposals.append(main)
        for a in extras:
            note = f"Duplicate of {keep['account_id']} ({loc['name']}): same address, {loc['address']}, {loc['city']}."
            proposals.append(proposal("Duplicate", f"{a['name']} duplicates {loc['name']}",
                                      [update(a, duplicate_of_account=keep["account_id"], status="Inactive", note=note)],
                                      [site, f"Keep: {describe(keep)}", f"Duplicate: {describe(a)}",
                                       "Why this one is kept: " + (", ".join(reasons) or "judgment call")], confidence,
                                      main["id"] if main else None))

    for a in facilities:
        if a["parent_id"] != parent or a["account_id"] in used or a["status"] != "Active":
            continue
        other = [b for b in facilities if b["account_id"] != a["account_id"] and b["parent_id"] not in ("", parent)
                 and same_place(b, a["billing_street"], a["billing_city"], a["billing_state"], a["billing_zip"])]
        evidence = [f"CRM: {describe(a)}", "No location on the Bellhaven website has this address or name."]
        if len(other) == 1:
            b = other[0]
            evidence.append(f"Same address under another operator: {describe(b)}")
            if needs_billing_hold(a):
                evidence.append("Billing SOP: revenue and unpaid AR, so the old account keeps its parent. The new "
                                "operator's account already exists, so link to it instead of creating another.")
                actions = [update(a, chow_current_account=b["account_id"])]
            else:
                actions = [update(a, duplicate_of_account=b["account_id"], status="Inactive",
                                  note=f"No longer a Bellhaven community. Now {b['name']} ({b['account_id']}).")]
            proposals.append(proposal("Left Bellhaven", f"{a['name']} is now {b['name']}", actions, evidence))
        else:
            evidence.append("There is no sign of a new owner, so a person should confirm whether it closed or was sold.")
            proposals.append(proposal("Not on website", f"Review {a['name']}",
                                      [update(a, status="Needs Review",
                                              note="Not listed on the Bellhaven website. Confirm whether it closed or was sold.")],
                                      evidence, "Medium"))
    return proposals, confirmed


if __name__ == "__main__":
    load = lambda n: json.loads(Path(f"data/{n}.json").read_text())
    proposals, confirmed = build(load("locations"), load("accounts"), load("contacts"))
    Path("data/proposals.json").write_text(json.dumps({"proposals": proposals, "confirmed": confirmed}, indent=2))
    print(f"Already correct: {len(confirmed)}")
    print(f"Proposed changes: {len(proposals)}")
    for kind, count in Counter(p["kind"] for p in proposals).most_common():
        print(f"  {kind}: {count}")
