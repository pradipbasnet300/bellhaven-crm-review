"""Step 1: collect every Bellhaven location from the website.

Follows every internal link instead of only the directory pages, because a new
community can be announced on the home page before it is added to the directory.
"""
import json
import re
import time
from collections import deque
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

SITE = "https://analyst-assessment-production.up.railway.app"
OUT = Path("data/locations.json")
SKIP = ("/api", "/workspace", "/crm")
DETAIL = re.compile(r"^/communities/[^/]+$")
ADDRESS = re.compile(r"^(?P<city>.+),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5}(?:-\d{4})?)$")


def parse_location(soup, url):
    fields = {dt.get_text(strip=True): dt.find_next_sibling("dd") for dt in soup.select("dl.detail dt")}
    lines = list(fields["Address"].stripped_strings)
    match = ADDRESS.match(lines[-1])
    if len(lines) < 2 or not match:
        raise ValueError(f"Could not read the address on {url}: {lines}")
    care = [b.get_text(strip=True) for b in fields["Care Offerings"].select(".badge")]
    if not care:
        raise ValueError(f"No care offerings on {url}")
    return {"name": soup.h1.get_text(strip=True), "address": ", ".join(lines[:-1]),
            **match.groupdict(), "care_offerings": care,
            "administrator": fields["Administrator"].get_text(strip=True) if "Administrator" in fields else "",
            "phone": fields["Phone"].get_text(strip=True) if "Phone" in fields else "", "url": url}


def scrape():
    queue, seen, locations, listed = deque([SITE + "/"]), {SITE + "/"}, [], set()
    while queue:
        url = queue.popleft()
        response = requests.get(url, timeout=20)
        response.raise_for_status()  # stop rather than save a partial list
        soup = BeautifulSoup(response.text, "html.parser")
        path = urlparse(url).path
        if DETAIL.match(path):
            locations.append(parse_location(soup, url))
        for a in soup.select("a[href]"):
            link = urldefrag(urljoin(url, a["href"])).url
            parts = urlparse(link)
            if parts.netloc != urlparse(SITE).netloc or parts.path.startswith(SKIP):
                continue
            if path == "/communities" and DETAIL.match(parts.path):
                listed.add(link)
            if link not in seen:
                seen.add(link)
                queue.append(link)
        time.sleep(0.1)
    for loc in locations:
        loc["in_directory"] = loc["url"] in listed
    return sorted(locations, key=lambda x: x["name"])


if __name__ == "__main__":
    found = scrape()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(found, indent=2))
    print(f"Saved {len(found)} locations to {OUT}")
    for loc in found:
        if not loc["in_directory"]:
            print(f"Not in the directory: {loc['name']} ({loc['city']}, {loc['state']})")
