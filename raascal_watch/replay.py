"""Build the offline replay from the same immutable case used by the web view."""

import base64
from datetime import datetime, timezone
from importlib.resources import files
import json

CASE_FILE = files("raascal_watch").joinpath("cases", "github-november.json")


def has_incident_replay(source, external_id):
    return source == "polymarket" and str(external_id) == "6598314"


def utc_time(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%H:%M:%S")


def cents(price):
    return f"{100 * price:.1f}".removesuffix(".0") + "¢"


def compare_window(window, anchor, opened):
    """Compare wholly pre/post buckets within one native bucket of the anchor.

    A point with resolution zero can be an on-chain payout. Exclude all such
    points here. A quote bucket crossing the anchor contributes to neither side.
    """
    start, end = anchor - 1800, anchor + 1800
    prices = [
        r
        for r in window["prices"]
        if r["resolution_seconds"] > 0
        and r["timestamp"] >= max(opened, window["start"], start)
        and r["timestamp"] + r["resolution_seconds"] <= min(end, window["end"])
    ]
    before = max(
        (r for r in prices if r["timestamp"] + r["resolution_seconds"] <= anchor),
        key=lambda r: r["timestamp"],
        default=None,
    )
    after = min(
        (r for r in prices if r["timestamp"] >= anchor),
        key=lambda r: r["timestamp"],
        default=None,
    )
    if (
        before
        and anchor - (before["timestamp"] + before["resolution_seconds"])
        > before["resolution_seconds"]
    ):
        before = None
    if after and after["timestamp"] - anchor > after["resolution_seconds"]:
        after = None
    delta = None
    if before and after and before["resolution_seconds"] == after["resolution_seconds"]:
        delta = round((after["price"] - before["price"]) * 100, 2)
    trades = [r for r in window["trades"] if max(start, opened) <= r["timestamp"] < end]
    complete = (
        window["trade_walk_complete"]
        and max(opened, window["start"]) <= start
        and window["end"] >= end
    )
    return dict(
        before=before,
        after=after,
        delta=delta,
        prices=prices,
        trades=trades,
        complete=complete,
    )


def build_replay():
    raw = CASE_FILE.read_bytes()
    case = json.loads(raw)
    clocks = {
        k: datetime.fromisoformat(v).timestamp() for k, v in case["clocks"].items()
    }
    opened = datetime.fromisoformat(case["opened"]).timestamp()
    frames = [
        (
            "onset",
            "Impact begins",
            "Retrospective estimate",
            "GitHub later placed the start of customer impact at about 15:00 UTC. The earliest independent report of user-visible symptoms is unknown.",
        ),
        (
            "notice",
            "First notice",
            "First public provider update",
            "GitHub opened its status incident about 71 minutes after the reported onset. Someone seeing a failure firsthand could have learned of it before this update.",
        ),
        (
            "resolved",
            "Resolution",
            "Provider marks incident resolved",
            "The official status interval lasted about 1 hour 44 minutes. That duration is relevant to the 1–3 hour bracket. The contract covers the longest qualifying incident across the entire month.",
        ),
        (
            "reference",
            "Prior week",
            "Same weekday and UTC time",
            "November 3 uses the same child market and the first-notice clock, one week earlier. The contract was younger. Background news and accumulated monthly incidents can differ.",
        ),
    ]
    views = []
    for key, title, kicker, detail in frames:
        reference = key == "reference"
        t = clocks["notice"] - 7 * 86400 if reference else clocks[key]
        window = case["windows"]["reference" if reference else "incident"]
        result = compare_window(window, t, opened)
        delta = result["delta"]
        if delta is None:
            change = "Insufficient prices"
        elif delta == 0:
            change = "0 pp"
        else:
            change = f"{delta:+g} pp"

        def chart_x(timestamp, anchor=t):
            return round(57 + 625 * (timestamp - anchor + 1800) / 3600, 2)

        # All replay charts share the full 0–100 cent scale. Disjoint horizontal
        # strokes show the source intervals without interpolating missing prices.
        marks = [
            {
                "x": chart_x(r["timestamp"]),
                "end": chart_x(r["timestamp"] + r["resolution_seconds"]),
                "y": round(170 - 132 * r["price"], 2),
                "time": utc_time(r["timestamp"]),
                "value": cents(r["price"]),
            }
            for r in result["prices"]
        ]
        fills = [
            {
                **r,
                "time": utc_time(r["timestamp"]),
                "x": chart_x(r["timestamp"]),
                "y": round(170 - 132 * r["price"], 2),
                "value": cents(r["price"]),
            }
            for r in result["trades"]
        ]
        pair = []
        for label in ("before", "after"):
            row = result[label]
            if row:
                a, b = row["timestamp"], row["timestamp"] + row["resolution_seconds"]
                gap = t - b if label == "before" else a - t
                pair.append(
                    {
                        "label": label.capitalize(),
                        "value": cents(row["price"]),
                        "range": f"{utc_time(a)[:5]}–{utc_time(b)[:5]}",
                        "gap": f"{gap:.0f} s",
                    }
                )
            else:
                pair.append(
                    {
                        "label": label.capitalize(),
                        "value": "Unavailable",
                        "range": "—",
                        "gap": "—",
                    }
                )
        views.append(
            dict(
                key=key,
                title=title,
                kicker=kicker,
                detail=detail,
                day="Nov 3" if reference else "Nov 10",
                time=utc_time(t),
                change=change,
                marks=marks,
                fills=fills,
                pair=pair,
                complete=result["complete"],
                ticks=[
                    (chart_x(t + offset), utc_time(t + offset)[:5])
                    for offset in (-1800, -900, 0, 900, 1800)
                ],
            )
        )
    return {
        "case": case,
        "views": views,
        "data_uri": "data:application/json;base64,"
        + base64.b64encode(raw).decode("ascii"),
    }
