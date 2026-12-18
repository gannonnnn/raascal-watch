import asyncio
import base64
from dataclasses import replace
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path

from fastapi.testclient import TestClient

from raascal_watch import __version__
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
    assert hashlib.sha256(CASE_FILE.read_bytes()).hexdigest() == (
        "458b4ffd946cedc9a573dd5165c84228e8cbe71be181ba77e466e45ca06fdbf4"
    )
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
            assert ('href="/incident-replay?case=github"' in page.text) == (
                c["external_id"] == case["market_id"]
            )
        assert len(db.list_contract_groups(view="active")["contracts"]) == 2
        page = client.get("/incident-replay?download=true")
        assert page.is_success and "attachment;" in page.headers["content-disposition"]
        assert (
            "Download the observations" in page.text
            and "Save offline replay" not in page.text
        )


class ReplayPage(HTMLParser):
    """Inspect the selected case and the dependencies of an offline export."""

    def __init__(self, html):
        super().__init__()
        self.active_case = None
        self.panels = {}
        self.asset_urls = []
        self.evidence_uri = None
        self.feed(html)

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "body":
            self.active_case = attrs.get("data-active-case")
        if tag == "section" and "case-panel" in attrs.get("class", "").split():
            self.panels[attrs["id"]] = "hidden" not in attrs
        if tag in {"script", "img", "iframe", "audio", "video", "source"} and attrs.get("src"):
            self.asset_urls.append(attrs["src"])
        if tag == "link" and "stylesheet" in attrs.get("rel", ""):
            self.asset_urls.append(attrs.get("href", ""))
        if tag == "a" and attrs.get("download") == "github-november-evidence.json":
            self.evidence_uri = attrs.get("href")


def test_talk_cases_select_without_database_and_reject_unknown_case():
    import raascal_watch.app as app_module

    client = TestClient(app_module.app)
    try:
        default = client.get("/incident-replay")
        assert default.status_code == 200
        assert default.headers["cache-control"] == "no-store"
        assert f"v{__version__}" in default.text
        default_page = ReplayPage(default.text)
        assert default_page.active_case == "story"
        assert default_page.panels == {
            "case-story": True,
            "case-hyperliquid": False,
            "case-impact": False,
            "case-security": False,
            "case-github": False,
        }
        for key in ("hyperliquid", "impact", "security", "github"):
            response = client.get("/incident-replay", params={"case": key})
            assert response.status_code == 200
            page = ReplayPage(response.text)
            assert page.active_case == key
            assert [panel for panel, visible in page.panels.items() if visible] == [f"case-{key}"]
        assert client.get("/incident-replay?case=unknown").status_code == 422
    finally:
        client.close()


def test_offline_export_keeps_every_case_and_unchanged_evidence():
    import raascal_watch.app as app_module

    client = TestClient(app_module.app)
    try:
        response = client.get("/incident-replay", params={"case": "security", "download": "true"})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-disposition"] == (
            f'attachment; filename="RaaScal_Watch_Incident_Replay_v{__version__}.html"'
        )
        page = ReplayPage(response.text)
        assert page.active_case == "security"
        assert set(page.panels) == {
            "case-story", "case-hyperliquid", "case-impact", "case-security", "case-github"
        }
        assert not page.asset_urls
        assert page.evidence_uri is not None
        assert base64.b64decode(page.evidence_uri.split(",", 1)[1]) == CASE_FILE.read_bytes()
        assert "Save offline replay" not in response.text
    finally:
        client.close()
