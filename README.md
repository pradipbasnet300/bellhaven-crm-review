# Bellhaven CRM matching pipeline

Compares the Bellhaven Senior Living website with the CRM, proposes corrections with evidence, and writes a change only after a person approves it.

## How it works

| File | What it does |
|---|---|
| `scrape.py` | Collects all 35 locations by following every internal link. The directory lists only 34; Findlay is linked only from the home page. |
| `crm.py`, `fetch_crm.py` | Read accounts and contacts from the CRM API |
| `match.py` | Matches locations to accounts and writes proposals. It never changes the CRM. |
| `app.py` | Review page with evidence and Approve / Reject buttons |
| `run_daily.py` | Runs the whole read and match process |
| `schedule.cron` | Daily schedule, 7:00 AM |
| `test_pipeline.py` | Tests that use a fake CRM |

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest
echo "CRM_TOKEN=your_token_here" > .env
.venv/bin/python run_daily.py
.venv/bin/python app.py        # then open http://localhost:5055
.venv/bin/python -m pytest -q
```

Do not commit `.env` or the `data` folder.

## Matching rules

1. Same street address (after standardizing words such as Road and Rd), same state, and same city or ZIP.
2. If no address matches: same name, city and state.
3. When several accounts share an address, keep the one an ownership change points to, then prefer the Bellhaven parent, the website's administrator, phone, name, revenue history and contacts, in that order.

## Billing rule

An account with revenue history and unpaid AR never changes parent. The app creates a new account under the correct parent and sets `chow_current_account` on the old one. The rule is checked when matching and again just before writing.

## Safe re-runs

- Each proposal has an ID based on the change itself, so decided items are not proposed again.
- Decisions are stored in `data/decisions.json`. Keep that file between runs.
- A retry reuses an account that an earlier failed attempt created.
- The daily run stops without saving if either list suddenly shrinks by more than 20%.

## Known limits

- Kettering had three accounts with nothing to separate them. The choice of which to keep is a judgment call.
- Alliance and Coldwater are not on the website and have no sign of a new owner, so they are marked Needs Review.

Built with Claude, which wrote the code. Pradip Basnet reviewed the evidence and decided each change.
