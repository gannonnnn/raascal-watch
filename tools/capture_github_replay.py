"""Capture the November GitHub case from first-party public sources.

Run with --output PATH. A failed or truncated fetch leaves the previous file intact.
Public traded prices and sizes are retained without account or profile fields.
"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

EVENT = "https://gamma-api.polymarket.com/events/slug/longest-github-critical-incident-in-november-2026"
INCIDENT = "https://www.githubstatus.com/api/v2/incidents/hnf21m9jkl3c.json"
API = "https://data-api.polymarket.com/v2"
MARKET = "6598314"


def epoch(when):
    return int(datetime.fromisoformat(when).timestamp())


def fetch(url, sources):
    req = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "RaaScal-Watch/incident-research",
        },
    )
    with urlopen(req, timeout=30) as response:
        body = response.read()
    sources.append(
        {
            "url": url,
            "sha256": sha256(body).hexdigest(),
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    )
    return json.loads(body)


def pages(endpoint, params, sources):
    rows, seen = [], set()
    for _ in range(100):
        page = fetch(f"{API}/{endpoint}?{urlencode(params)}", sources)
        data, pagination = page["data"], page["pagination"]
        if not isinstance(data, list) or not isinstance(pagination["has_more"], bool):
            raise ValueError(f"Malformed page from {endpoint}")
        rows.extend(data)
        cursor = pagination["next_cursor"]
        if cursor is None and not pagination["has_more"]:
            return rows
        if not cursor or cursor in seen or not pagination["has_more"]:
            raise ValueError(f"Inconsistent pagination at {endpoint}")
        seen.add(cursor)
        params = {**params, "cursor": cursor}
    raise ValueError(f"Page cap reached at {endpoint}")


def capture():
    sources = []
    event = fetch(EVENT, sources)
    incident = fetch(INCIDENT, sources)["incident"]
    m = next(m for m in event["markets"] if m["id"] == MARKET)
    if (
        event["id"] != "1303590"
        or incident["id"] != "hnf21m9jkl3c"
        or m["groupItemTitle"] != "1-3 hours"
    ):
        raise ValueError("Unexpected event, incident or child market")
    outcomes = json.loads(m["outcomes"])
    ids = dict(zip(outcomes, json.loads(m["clobTokenIds"]), strict=True))
    if set(ids) != {"Yes", "No"} or len(set(ids.values())) != 2:
        raise ValueError("Unexpected token orientation")
    updates = sorted(incident["incident_updates"], key=lambda item: item["created_at"])
    resolved = next(row for row in reversed(updates) if row["status"] == "resolved")
    clocks = {
        "onset": "2026-11-10T15:00:00Z",  # Approximate, from the revised provider narrative.
        "notice": updates[0]["created_at"],
        "resolved": resolved["created_at"],
        "revision": resolved["updated_at"],
        "official_start": incident["started_at"],
    }
    if "15:00" not in resolved["body"] or epoch(m["acceptingOrdersTimestamp"]) >= epoch(
        clocks["onset"]
    ):
        raise ValueError("Re-review the reported onset or market opening")
    fills = pages(
        "trades", {"condition": m["conditionId"], "limit": 1000}, sources
    )  # default taker-only
    if any(
        r["condition_id"] != m["conditionId"] or ids.get(r["outcome"]) != r["token_id"]
        for r in fills
    ):
        raise ValueError("Trade response contained another market or outcome")
    windows = {}
    for name, day, first, last in [("incident", 10, 9, 12), ("reference", 3, 3, 4)]:
        start = epoch(f"2026-11-{day:02d}T14:00:00Z")
        end = start + 5 * 3600
        points = pages(
            "prices-history",
            {
                "token_id": ids["Yes"],
                "start": epoch(f"2026-11-{first:02d}T00:00:00Z"),
                "end": epoch(f"2026-11-{last:02d}T00:00:00Z"),
                "bucket_seconds": 300,
            },
            sources,
        )
        prices = []
        for r in points:
            if start <= r["timestamp"] < end and r["resolution_seconds"] > 0:
                if r["resolution_seconds"] != 300 or not 0 <= r["price"] <= 1:
                    raise ValueError("Unexpected price or bucket width")
                prices.append(
                    {
                        key: r[key]
                        for key in ("timestamp", "price", "resolution_seconds")
                    }
                )
        if len({r["timestamp"] for r in prices}) != len(prices):
            raise ValueError("Duplicate price buckets")
        trades = []
        seen = set()
        for row in fills:
            if start <= row["timestamp"] < end:
                # Transaction hashes can contain several fills. Ambiguous identical
                # taker rows need review before publishing any count.
                identity = tuple(
                    row[k]
                    for k in (
                        "transaction_hash",
                        "proxy_wallet",
                        "token_id",
                        "timestamp",
                        "side",
                        "size",
                        "price",
                    )
                )
                if identity in seen:
                    raise ValueError("Ambiguous duplicate taker row")
                seen.add(identity)
                trades.append(
                    {
                        k: row[k]
                        for k in (
                            "timestamp",
                            "outcome",
                            "side",
                            "price",
                            "size",
                            "transaction_hash",
                        )
                    }
                )
        windows[name] = {
            "start": start,
            "end": end,
            "prices": sorted(prices, key=lambda r: r["timestamp"]),
            "trades": sorted(trades, key=lambda r: r["timestamp"]),
            "trade_walk_complete": True,
        }
    return {
        "venue": "Polymarket International",
        "event_id": event["id"],
        "market_id": MARKET,
        "market_url": "https://polymarket.com/event/" + event["slug"],
        "question": m["question"],
        "condition_id": m["conditionId"],
        "yes_token": ids["Yes"],
        "no_token": ids["No"],
        "opened": m["acceptingOrdersTimestamp"],
        "rule_hash": sha256(m["description"].encode()).hexdigest(),
        "incident_id": incident["id"],
        "incident_url": incident["shortlink"],
        "impact_at_capture": incident["impact"],
        "clocks": clocks,
        "windows": windows,
        "sources": sources,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    payload = capture()
    with tempfile.NamedTemporaryFile(
        mode="w", dir=args.output.parent, delete=False
    ) as tmp:
        json.dump(payload, tmp, indent=2, ensure_ascii=False, allow_nan=False)
        tmp.write("\n")
    Path(tmp.name).replace(args.output)
