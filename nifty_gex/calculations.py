"""Deterministic option-chain calculations used by the Streamlit application.

This module deliberately contains no Streamlit, network, credential, or clock access.
Keeping the numerical pipeline pure makes trading-semantic regressions testable.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import norm


def calculate_gamma(
    spot: float,
    strike: float,
    time_to_expiry: float,
    risk_free_rate: float,
    volatility: float,
) -> float:
    """Return Black-Scholes gamma using the command centre's existing formula."""
    if time_to_expiry <= 0.00001 or spot <= 0 or volatility <= 0:
        return 0.0

    d1 = (
        np.log(spot / strike)
        + (risk_free_rate + 0.5 * volatility**2) * time_to_expiry
    ) / (volatility * np.sqrt(time_to_expiry))
    return float(norm.pdf(d1) / (spot * volatility * np.sqrt(time_to_expiry)))


def get_hvl(frame: pd.DataFrame, spot: float) -> float:
    """Return the cumulative-GEX sign-flip strike nearest to spot.

    If no sign flip can be identified, the existing behavior is to use spot.
    The ``sign`` column is retained on the returned frame for compatibility with
    the original in-place implementation.
    """
    try:
        frame["sign"] = np.sign(frame["Cum_GEX"])
        sign_change = frame["sign"].diff()
        flips = frame[sign_change.ne(0) & sign_change.notna()]
        if not flips.empty:
            candidates = flips["Strike"]
            nearest_position = (candidates - spot).abs().argsort().iloc[0]
            return float(candidates.iloc[nearest_position])
    except (KeyError, TypeError, ValueError):
        pass
    return spot


def analyze_option_chain(
    chain: Mapping[str, Mapping[str, Any]],
    spot: float,
    time_to_expiry: float,
    risk_free_rate: float,
    fallback_iv: float,
    strike_window: float = 0.08,
) -> tuple[pd.DataFrame, float, float, float, float, float]:
    """Aggregate an option chain into GEX levels without I/O or global state.

    The formulas, IV fallback behavior, strike filter, and wall definitions are
    intentionally identical to the original monolithic implementation.
    """
    rows: list[dict[str, float]] = []

    for strike_text, strike_data in chain.items():
        try:
            strike = float(strike_text)
            if abs(strike - spot) > spot * strike_window:
                continue

            call = strike_data.get("ce", {})
            put = strike_data.get("pe", {})
            call_iv = call.get("implied_volatility", 0)
            put_iv = put.get("implied_volatility", 0)
            final_call_iv = call_iv if call_iv > 0 else fallback_iv
            final_put_iv = put_iv if put_iv > 0 else fallback_iv
            final_call_iv = final_call_iv / 100 if final_call_iv > 1 else final_call_iv
            final_put_iv = final_put_iv / 100 if final_put_iv > 1 else final_put_iv

            call_gamma = calculate_gamma(
                spot, strike, time_to_expiry, risk_free_rate, final_call_iv
            )
            put_gamma = calculate_gamma(
                spot, strike, time_to_expiry, risk_free_rate, final_put_iv
            )
            call_gex = call_gamma * call.get("oi", 0) * spot / 1e6
            put_gex = put_gamma * put.get("oi", 0) * spot / 1e6 * -1
            rows.append({"Strike": strike, "Net_GEX": call_gex + put_gex})
        except (AttributeError, TypeError, ValueError, ZeroDivisionError):
            continue

    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame, 0.0, 0.0, spot, 0.0, 0.0

    frame = frame.sort_values("Strike")
    frame["Cum_GEX"] = frame["Net_GEX"].cumsum()
    resistance = float(frame.loc[frame["Net_GEX"].idxmax()]["Strike"])
    support = float(frame.loc[frame["Net_GEX"].idxmin()]["Strike"])
    hvl = get_hvl(frame, spot)
    net_gex = float(frame["Net_GEX"].sum())
    absolute_gex = float(frame["Net_GEX"].abs().sum())
    return frame, resistance, support, hvl, net_gex, absolute_gex
