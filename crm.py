"""Small client for the CRM API. The token comes from .env, never from the code."""
import os
from pathlib import Path

import requests

BASE = os.environ.get("CRM_BASE", "https://analyst-assessment-production.up.railway.app/api/v1")


def load_token():
    env = Path(__file__).with_name(".env")
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("CRM_TOKEN="):
                return line.split("=", 1)[1].strip()
    token = os.environ.get("CRM_TOKEN")
    if not token:
        raise SystemExit("CRM_TOKEN is missing. Add it to the .env file.")
    return token


def get(path, **params):
    response = requests.get(f"{BASE}/{path}", params=params, timeout=20,
                            headers={"Authorization": f"Bearer {load_token()}"})
    response.raise_for_status()
    return response.json()


def get_all(path, key):
    """Read every page, stopping when a page brings nothing new."""
    records, page = {}, 1
    while True:
        before = len(records)
        records.update({r[key]: r for r in get(path, page=page, page_size=50)["data"]})
        if len(records) == before:
            return list(records.values())
        page += 1


def send(method, path, body):
    response = requests.request(method, f"{BASE}/{path}", json=body, timeout=20,
                                headers={"Authorization": f"Bearer {load_token()}"})
    response.raise_for_status()
    result = response.json()
    return result.get("data", result)


def get_account(account_id):
    result = get(f"accounts/{account_id}")
    return result.get("data", result)
