"""Source-aware public exposure and trade snapshots.

The module deliberately distinguishes *visibility* from *evidence*. Polymarket
publishes wallet-level holder and trade data for public markets. Kalshi's public
market endpoints publish aggregate trades without public participant identity.
Neither surface proves who a trader is, why they traded, whether they possessed
nonpublic information, or whether they influenced an outcome.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import httpx

from .incentive import polymarket_condition_id, polymarket_outcomes
from .models import MarketRecord


class PublicExposureError(RuntimeError):
    pass


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _price(value: Any) -> float | None:
    """Normalize either dollar prices (0-1) or legacy cent prices (0-100)."""
    parsed = _float(value)
    if parsed is None:
        return None
    if parsed > 1:
        parsed /= 100.0
    return max(0.0, min(1.0, parsed))


def _iso_from_epoch(value: Any) -> str | None:
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _kalshi_price(dollar_value: Any, cent_value: Any) -> float | None:
    dollars = _float(dollar_value)
    if dollars is not None:
        return dollars
    cents = _float(cent_value)
    if cents is None:
        return None
    return cents / 100.0 if cents > 1 else cents


def _display_name(holder: dict[str, Any], *, require_public_flag: bool = True) -> str:
    wallet = str(holder.get("proxy_wallet") or holder.get("wallet") or "").strip()
    may_show_name = (
        not require_public_flag
        or bool(holder.get("display_username_public", False))
        or bool(holder.get("verified", False))
    )
    if may_show_name:
        for key in ("name", "pseudonym"):
            value = holder.get(key)
            if value and str(value).strip():
                return str(value).strip()
    if len(wallet) > 14:
        return f"{wallet[:7]}…{wallet[-5:]}"
    return wallet or "Public wallet"


def _wallet(holder: dict[str, Any]) -> str:
    return str(holder.get("proxy_wallet") or holder.get("wallet") or "").strip()


def _outcome_label(outcomes: list[str], index: int | None) -> str:
    if isinstance(index, int) and 0 <= index < len(outcomes):
        return outcomes[index]
    return "Unlabeled outcome"


async def _get_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any],
) -> Any:
    try:
        response = await client.get(url, params=params)
    except httpx.RequestError as exc:
        raise PublicExposureError(
            f"Public exposure source unavailable ({type(exc).__name__})"
        ) from exc
    if response.is_error:
        detail = " ".join(response.text.strip().split())[:500]
        raise PublicExposureError(
            f"HTTP {response.status_code} from public exposure source"
            + (f": {detail}" if detail else "")
        )
    try:
        return response.json()
    except ValueError as exc:
        raise PublicExposureError(
            "Public exposure source returned invalid JSON"
        ) from exc


async def _get_list(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any],
) -> list[Any]:
    payload = await _get_json(client, url, params=params)
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise PublicExposureError("Polymarket v2 returned an unexpected data envelope")
    return rows


async def _kalshi_trades(
    market: MarketRecord,
    *,
    client: httpx.AsyncClient,
    base_urls: list[str],
    trade_limit: int,
) -> tuple[list[dict[str, Any]], str | None]:
    last_error: PublicExposureError | None = None
    for base in dict.fromkeys(item.rstrip("/") for item in base_urls if item):
        endpoint = f"{base}/markets/trades"
        try:
            payload = await _get_json(
                client,
                endpoint,
                params={
                    "ticker": market.external_id,
                    "limit": max(1, min(trade_limit, 100)),
                },
            )
            if not isinstance(payload, dict):
                raise PublicExposureError(
                    "Kalshi trade source returned an unexpected shape"
                )
            raw_trades = payload.get("trades")
            if not isinstance(raw_trades, list):
                raw_trades = []
            trades: list[dict[str, Any]] = []
            for item in raw_trades:
                if not isinstance(item, dict):
                    continue
                count = _float(item.get("count_fp") or item.get("count"))
                trades.append(
                    {
                        "trade_id": str(item.get("trade_id") or ""),
                        "wallet": None,
                        "display_name": "Participant not public",
                        "side": None,
                        "outcome": "YES / NO prices",
                        "size": count,
                        "price": _kalshi_price(
                            item.get("yes_price_dollars"), item.get("yes_price")
                        ),
                        "yes_price": _kalshi_price(
                            item.get("yes_price_dollars"), item.get("yes_price")
                        ),
                        "no_price": _kalshi_price(
                            item.get("no_price_dollars"), item.get("no_price")
                        ),
                        "timestamp": str(item.get("created_time") or ""),
                        "transaction_hash": None,
                        "is_block_trade": bool(item.get("is_block_trade", False)),
                    }
                )
            return trades, endpoint
        except PublicExposureError as exc:
            last_error = exc
            continue
    if last_error:
        raise last_error
    return [], None


async def fetch_public_exposure(
    market: MarketRecord,
    *,
    client: httpx.AsyncClient,
    polymarket_data_api_url: str,
    kalshi_base_url: str | None = None,
    kalshi_fallback_base_url: str | None = None,
    holder_limit: int = 5,
    trade_limit: int = 12,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    source = market.source.strip().lower()

    if source == "kalshi":
        trades, endpoint = await _kalshi_trades(
            market,
            client=client,
            base_urls=[kalshi_base_url or "", kalshi_fallback_base_url or ""],
            trade_limit=trade_limit,
        )
        return {
            "source": source,
            "captured_at": now,
            "visibility": "aggregate_only",
            "visibility_label": "Aggregate trade visibility only",
            "condition_id": None,
            "open_interest": market.open_interest,
            "position_groups": [],
            "holder_groups": [],
            "recent_trades": trades,
            "source_endpoint": endpoint,
            "detail": (
                "Kalshi's public market-data surface can show prices, volume, open interest, "
                "and executed trades, but it does not publicly attribute positions or gains "
                "to individual customer accounts."
            ),
            "caveat": (
                "Participant-level attribution generally requires the account holder, the "
                "exchange, or an authorized regulator. Aggregate trade timing is a review clue, not proof."
            ),
        }

    if source != "polymarket":
        return {
            "source": source,
            "captured_at": now,
            "visibility": "unknown",
            "visibility_label": "Participant visibility not mapped",
            "condition_id": None,
            "open_interest": market.open_interest,
            "position_groups": [],
            "holder_groups": [],
            "recent_trades": [],
            "source_endpoint": None,
            "detail": "RaaScal Watch has not mapped public participant visibility for this source.",
            "caveat": "Do not infer participant identity or profit from aggregate market data.",
        }

    condition_id = polymarket_condition_id(market.raw or {})
    if not condition_id:
        raise PublicExposureError(
            "This Polymarket record does not contain the condition ID required for holder lookup."
        )

    condition_id = condition_id.lower()
    base = polymarket_data_api_url.rstrip("/")
    if not base.endswith("/v2"):
        base += "/v2"
    limit = max(1, min(holder_limit, 20))

    async def sample(path: str, **params: Any) -> tuple[list, str | None]:
        # This panel intentionally requests a bounded first page per feed.
        try:
            return await _get_list(
                client, f"{base}/{path}", params={"condition": condition_id, **params}
            ), None
        except PublicExposureError as exc:
            return [], str(exc)

    statuses = ("OPEN", "CLOSED")
    (
        open_sample,
        closed_sample,
        holders_sample,
        oi_sample,
        trades_sample,
    ) = await asyncio.gather(
        *(
            sample(
                "positions",
                status=status,
                sort_by="TOTAL_PNL",
                sort_direction="DESC",
                limit=limit,
            )
            for status in statuses
        ),
        sample("holders", limit=limit, min_balance=1),
        sample("oi"),
        sample("trades", taker_only="true", limit=max(1, min(trade_limit, 100))),
    )
    by_token: dict[str, dict[str, Any]] = {}
    position_errors = []
    for status, (rows, error) in zip(
        statuses, (open_sample, closed_sample), strict=True
    ):
        if error:
            position_errors.append(f"{status}: {error}")
        for row in rows:
            if str(row.get("condition_id")).lower() != condition_id:
                continue
            token = row.get("token_id", "")
            outcome = row.get("outcome") or "Unlabeled outcome"
            group = by_token.setdefault(
                token, {"token": token, "outcome": outcome, "positions": []}
            )
            group["positions"].append(
                {
                    "wallet": _wallet(row),
                    "display_name": _display_name(row, require_public_flag=False),
                    "verified_profile": bool(row.get("verified")),
                    "asset": token,
                    "condition_id": condition_id,
                    "average_price": _float(row.get("avg_price")),
                    "size": _float(row.get("current_size")),
                    "current_price": _float(row.get("current_price")),
                    "current_value": _float(row.get("current_value")),
                    "cash_pnl": None,
                    "total_bought": None,
                    "realized_pnl": _float(row.get("realized_pnl")),
                    "total_pnl": _float(row.get("total_pnl")),
                    "status": row.get("status"),
                    "outcome": outcome,
                    "outcome_index": row.get("outcome_index"),
                }
            )

    outcomes = polymarket_outcomes(market.raw or {})
    holders_payload, holders_error = holders_sample
    holder_groups = []
    for group in holders_payload:
        holders = []
        group_rows = group.get("holders")
        if not isinstance(group_rows, list) or not all(
            isinstance(row, dict) for row in group_rows
        ):
            holders_error = "Polymarket returned an unreadable holder group"
            continue
        for row in group_rows:
            index = row.get("outcome_index")
            outcome = _outcome_label(outcomes, index)
            amount = _float(row.get("amount"))
            holders.append(
                {
                    "wallet": _wallet(row),
                    "display_name": _display_name(row),
                    "amount": amount,
                    "max_settlement_value": amount,
                    "outcome": outcome,
                    "outcome_index": index,
                    "display_username_public": bool(row.get("display_username_public")),
                }
            )
        if holders:
            holder_groups.append(
                {
                    "token": group.get("token_id"),
                    "outcome": holders[0]["outcome"],
                    "holders": holders,
                }
            )

    oi_payload, open_interest_error = oi_sample
    open_interest = next(
        (
            _float(row.get("value"))
            for row in oi_payload
            if str(row.get("condition_id")).lower() == condition_id
        ),
        None,
    )

    trades_payload, trades_error = trades_sample
    recent_trades = []
    for row in trades_payload:
        if str(row.get("condition_id")).lower() != condition_id:
            continue
        outcome_index = row.get("outcome_index")
        recent_trades.append(
            {
                "trade_id": str(row.get("transaction_hash") or ""),
                "wallet": _wallet(row),
                "display_name": _display_name(row),
                "side": row.get("side"),
                "outcome": row.get("outcome")
                or _outcome_label(outcomes, outcome_index),
                "outcome_index": outcome_index,
                "size": _float(row.get("size")),
                "price": _float(row.get("price")),
                "timestamp": _iso_from_epoch(row.get("timestamp")),
                "transaction_hash": row.get("transaction_hash"),
                "is_block_trade": False,
            }
        )
    recent_trades.sort(key=lambda item: item.get("timestamp") or "", reverse=True)
    if (
        len(position_errors) == 2
        and holders_error
        and not holder_groups
        and open_interest_error
        and trades_error
    ):
        raise PublicExposureError(f"All public feeds failed. {trades_error}")

    return {
        "source": source,
        "captured_at": now,
        "visibility": "wallet_level",
        "visibility_label": "Public wallet-level exposure and trade visibility",
        "condition_id": condition_id,
        "open_interest": open_interest,
        "position_groups": list(by_token.values()),
        "holder_groups": holder_groups,
        "recent_trades": recent_trades,
        "source_endpoint": base,
        "positions_error": " / ".join(position_errors) or None,
        "holders_error": holders_error,
        "open_interest_error": open_interest_error,
        "trades_error": trades_error,
        "detail": (
            "This snapshot samples open and closed positions, top holders, and recent taker-side trades by public "
            "wallet. When available, the position surface includes size, average entry price, "
            "and realized or total P&L, making exposure and timing more observable than on a "
            "private account system."
        ),
        "caveat": (
            "A wallet can be pseudonymous, positions can change before settlement, and a "
            "profitable position does not prove real-world identity, nonpublic access, influence, or misconduct."
        ),
    }
