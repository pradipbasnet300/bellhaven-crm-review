"""Step 2: download every CRM account and contact. This only reads data."""
import json
from pathlib import Path

from crm import get_all

if __name__ == "__main__":
    Path("data").mkdir(exist_ok=True)
    for name, key in (("accounts", "account_id"), ("contacts", "contact_id")):
        rows = get_all(name, key)
        Path(f"data/{name}.json").write_text(json.dumps(rows, indent=2))
        print(f"Saved {len(rows)} {name} to data/{name}.json")
