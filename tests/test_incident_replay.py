import asyncio
import base64
from dataclasses import replace
import json
from pathlib import Path

from fastapi.testclient import TestClient

from raascal_watch.collectors import PolymarketCollector
from raascal_watch.db import Database
from raascal_watch.replay import (
    CASE_FILE,
    build_replay,
    compare_window,
    has_incident_replay,
)
from raascal_watch.scanner import Scanner
from raascal_watch.settings import get_settings


def test_replay_preserves_source_identity_and_observed_result():
    replay = build_replay()
    case = replay["case"]
    assert json.loads(base64.b64decode(replay["data_uri"].split(",")[1])) == case
    assert has_incident_replay("polymarket", case["market_id"])
    assert not has_incident_replay("kalshi", case["market_id"])
    assert not has_incident_replay("polymarket", case["event_id"])
    frames = {v["key"]: v for v in replay["views"]}
    assert frames["notice"]["change"] == "0 pp"
    assert frames["reference"]["change"] == "0 pp"
    assert frames["resolved"]["change"] == "+20 pp"
    assert [(p["range"], p["value"]) for p in frames["resolved"]["pair"]] == [
        ("17:50–17:55", "26¢"),
        ("18:00–18:05", "46¢"),
    ]
    assert frames["resolved"]["next_reading"] == {
        "value": "38.5¢",
        "range": "18:05–18:10",
    }
    assert [
        (t["time"], t["value"], t["size"]) for t in frames["resolved"]["fills"]
    ] == [("17:57:31", "29¢", 20)]
    assert frames["notice"]["fills"] == [] and frames["notice"]["complete"]
    assert len(case["windows"]["incident"]["prices"]) == 60


def test_replay_rejects_stale_straddling_settlement_and_preopening_samples():
    window = {
        "prices": [
            {"timestamp": t, "price": p, "resolution_seconds": width}
            for t, p, width in [
                (0, 0.2, 300),
                (1000, 0.4, 300),
                (1180, 1, 0),
                (1300, 0.7, 300),
            ]
        ],
        "start": -1000,
        "end": 5000,
        "trade_walk_complete": False,
        "trades": [],
    }
    result = compare_window(window, 1200, -1000)
    assert (
        result["delta"] is None and result["before"] is None and not result["complete"]
    )
    assert result["after"]["price"] == 0.7
    assert compare_window(window, 1200, 1400)["after"] is None
    window["prices"].append({"timestamp": 600, "price": 0.4, "resolution_seconds": 300})
    assert compare_window(window, 1200, -1000)["delta"] == 30


def test_replay_reachable_from_empty_dashboard_and_exact_field_note(
    tmp_path, monkeypatch
):
    import raascal_watch.app as app_module

    case = json.loads(CASE_FILE.read_bytes())
    settings = replace(
        get_settings(),
        db_path=tmp_path / "test.db",
        run_scan_on_startup=False,
        watchlist_path=Path(__file__).resolve().parents[1] / "config/watchlist.yaml",
    )
    db = Database(settings.db_path)
    scanner = Scanner(settings, db, collectors=[])
    monkeypatch.setattr(app_module, "settings", settings)
    monkeypatch.setattr(app_module, "database", db)
    monkeypatch.setattr(app_module, "scanner", scanner)
    with TestClient(app_module.app) as client:
        assert 'href="/incident-replay"' in client.get("/").text
        event = {
            "id": case["event_id"],
            "title": "Longest GitHub critical incident in November 2026?",
            "markets": [
                {"id": case["market_id"], "question": case["question"]},
                {"id": "another-bracket", "question": "Another duration?"},
            ],
        }
        asyncio.run(
            scanner.scan_records("polymarket", PolymarketCollector.parse_event(event))
        )
        for c in db.list_contract_groups(view="active")["contracts"]:
            page = client.get(f"/field-note/{c['market_id']}")
            assert page.is_success
            assert ('href="/incident-replay"' in page.text) == (
                c["external_id"] == case["market_id"]
            )
        assert len(db.list_contract_groups(view="active")["contracts"]) == 2
        page = client.get("/incident-replay?download=true")
        assert page.is_success and "attachment;" in page.headers["content-disposition"]
        assert (
            "Download the observations" in page.text
            and "Save offline replay" not in page.text
        )
