"""Step 5: the daily run. Collects both lists, then refreshes the review queue.

It never writes to the CRM. Nothing is saved unless every step works, and
decisions already made in the review page are never proposed again.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

from crm import get_all
from match import build
from scrape import scrape

DATA = Path(__file__).with_name("data")


def read(name, default):
    path = DATA / name
    return json.loads(path.read_text()) if path.exists() else default


def check_size(label, new, old):
    """A sudden drop usually means a broken page, not dozens of closures."""
    if not new or len(new) < 0.8 * len(old):
        sys.exit(f"Stopped: {label} fell from {len(old)} to {len(new)}. Nothing was saved.")


def main():
    DATA.mkdir(exist_ok=True)
    locations = scrape()
    accounts, contacts = get_all("accounts", "account_id"), get_all("contacts", "contact_id")
    check_size("website locations", locations, read("locations.json", []))
    check_size("CRM accounts", accounts, read("accounts.json", []))
    proposals, confirmed = build(locations, accounts, contacts)

    results = {"locations": locations, "accounts": accounts, "contacts": contacts,
               "proposals": {"proposals": proposals, "confirmed": confirmed}}
    for name, value in results.items():
        temp = DATA / f"{name}.tmp"
        temp.write_text(json.dumps(value, indent=2))
        temp.replace(DATA / f"{name}.json")

    decisions = read("decisions.json", {})
    waiting = [p for p in proposals if p["id"] not in decisions]
    print(f"{datetime.now():%Y-%m-%d %H:%M} | {len(locations)} locations | {len(accounts)} accounts | "
          f"{len(confirmed)} correct | {len(waiting)} waiting for review")


if __name__ == "__main__":
    main()
