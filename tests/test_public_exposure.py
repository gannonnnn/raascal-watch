from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import httpx

from raascal_watch.exposure import fetch_public_exposure
from raascal_watch.models import MarketRecord

CONDITION_ID = "0x" + "b" * 64
WALLET = "0x" + "c" * 40


def polymarket_record() -> MarketRecord:
    return MarketRecord(
        source="polymarket",
        external_id="poly-exposure",
        title="Will the metric cross a threshold?",
        probability=0.45,
        raw={
            "market": {
                "conditionId": CONDITION_ID,
                "outcomes": '["Yes", "No"]',
            }
        },
    )


def test_polymarket_exposure_parses_v2_and_preserves_both_position_books() -> None:
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        path, params = request.url.path, request.url.params
        paths.append(path)
        assert params["condition"] == CONDITION_ID and "offset" not in params
        if path == "/v2/positions":
            assert params["sort_by"] == "TOTAL_PNL"
            row = {
                "token_id": "yes-token",
                "condition_id": CONDITION_ID,
                "avg_price": 0.18,
                "total_pnl": 320,
                "current_size": 1000,
                "outcome": "Yes",
                "outcome_index": 0,
                "verified": True,
                "name": "Public Researcher",
                "status": params["status"],
            }
            data = [row]
        elif path == "/v2/holders":
            data = [
                {
                    "token_id": "yes-token",
                    "holders": [
                        {
                            "proxy_wallet": WALLET,
                            "amount": 1000,
                            "outcome_index": 0,
                            "name": "Private Name",
                            "display_username_public": False,
                        }
                    ],
                }
            ]
        elif path == "/v2/oi":
            data = [{"condition_id": CONDITION_ID, "value": 12345.67}]
        elif path == "/v2/trades":
            assert params["taker_only"] == "true"
            data = [
                {
                    "condition_id": CONDITION_ID,
                    "side": "BUY",
                    "size": 25,
                    "price": 0.2,
                    "timestamp": 1700000000,
                    "outcome_index": 1,
                    "transaction_hash": "0xtrade",
                }
            ]
        else:
            raise AssertionError(path)
        return httpx.Response(200, json={"data": data})

    result = capture(handler)
    assert len(paths) == 5
    assert result["visibility"] == "wallet_level"
    assert result["open_interest"] == 12345.67
    positions = result["position_groups"][0]["positions"]
    assert [p["status"] for p in positions] == ["OPEN", "CLOSED"]
    assert positions[0]["average_price"] == 0.18 and positions[0]["total_pnl"] == 320
    assert positions[0]["size"] == 1000 and positions[0]["verified_profile"]
    holder = result["holder_groups"][0]["holders"][0]
    assert holder["amount"] == 1000 and holder["display_name"] != "Private Name"
    assert result["recent_trades"][0]["outcome"] == "No"


def capture(handler):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await fetch_public_exposure(
                polymarket_record(),
                client=client,
                polymarket_data_api_url="https://data.test",
            )

    return asyncio.run(run())


def test_failed_positions_and_malformed_trades_preserve_holder_sample():
    def handler(request):
        if request.url.path == "/v2/positions":
            return httpx.Response(401)
        if request.url.path == "/v2/holders":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "token_id": "yes",
                            "holders": [{"amount": 55, "outcome_index": 0}],
                        }
                    ]
                },
            )
        if request.url.path == "/v2/trades":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"data": []})

    result = capture(handler)
    assert "401" in result["positions_error"]
    assert "envelope" in result["trades_error"]
    assert result["holder_groups"][0]["holders"][0]["amount"] == 55


def test_kalshi_exposure_is_aggregate_and_does_not_claim_public_identity() -> None:
    market = MarketRecord(
        source="kalshi",
        external_id="KXTEST-YES",
        title="Will the event occur?",
        probability=0.5,
        open_interest=1000,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/markets/trades")
        return httpx.Response(
            200,
            json={
                "trades": [
                    {
                        "trade_id": "trade-1",
                        "count": 50,
                        "yes_price": 44,
                        "no_price": 56,
                        "created_time": datetime.now(timezone.utc).isoformat(),
                    }
                ]
            },
        )

    async def run() -> dict:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await fetch_public_exposure(
                market,
                client=client,
                polymarket_data_api_url="https://data.test",
                kalshi_base_url="https://kalshi.test/trade-api/v2",
            )

    result = asyncio.run(run())
    assert result["visibility"] == "aggregate_only"
    assert result["position_groups"] == []
    assert result["recent_trades"][0]["display_name"] == "Participant not public"
    assert result["recent_trades"][0]["yes_price"] == 0.44
    assert result["recent_trades"][0]["no_price"] == 0.56
    assert "does not publicly attribute" in result["detail"]


def test_polymarket_partial_endpoint_failure_keeps_trade_snapshot_useful() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v2/trades":
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "proxy_wallet": WALLET,
                        "side": "SELL",
                        "condition_id": CONDITION_ID,
                        "size": 10,
                        "price": 0.72,
                        "timestamp": 1700000000,
                        "outcome": "No",
                        "outcome_index": 1,
                    }
                ]
            },
        )

    async def run() -> dict:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await fetch_public_exposure(
                polymarket_record(),
                client=client,
                polymarket_data_api_url="https://data.test",
            )

    result = asyncio.run(run())
    assert result["position_groups"] == []
    assert result["holder_groups"] == []
    assert result["recent_trades"][0]["side"] == "SELL"
    assert "503" in result["positions_error"]
    assert "503" in result["holders_error"]
    assert "503" in result["open_interest_error"]
    assert result["trades_error"] is None


def test_transport_failure_across_all_feeds_surfaces_error():
    import pytest
    from raascal_watch.exposure import PublicExposureError

    def disconnected(request):
        raise httpx.ConnectTimeout("timeout")

    with pytest.raises(PublicExposureError, match="All public feeds failed"):
        capture(disconnected)
