import math

import pytest

from nifty_gex.calculations import analyze_option_chain, calculate_gamma


def test_calculate_gamma_matches_formula() -> None:
    spot = 100.0
    strike = 100.0
    time_to_expiry = 0.25
    risk_free_rate = 0.05
    volatility = 0.20

    d1 = (
        math.log(spot / strike)
        + (risk_free_rate + 0.5 * volatility**2) * time_to_expiry
    ) / (volatility * math.sqrt(time_to_expiry))
    expected = (
        math.exp(-(d1**2) / 2)
        / math.sqrt(2 * math.pi)
        / (spot * volatility * math.sqrt(time_to_expiry))
    )

    assert calculate_gamma(
        spot, strike, time_to_expiry, risk_free_rate, volatility
    ) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("spot", "time_to_expiry", "volatility"),
    [(0.0, 0.25, 0.20), (100.0, 0.00001, 0.20), (100.0, 0.25, 0.0)],
)
def test_calculate_gamma_rejects_invalid_inputs(
    spot: float, time_to_expiry: float, volatility: float
) -> None:
    assert calculate_gamma(spot, 100.0, time_to_expiry, 0.05, volatility) == 0.0


def test_analyze_option_chain_preserves_gex_wall_and_flip_semantics() -> None:
    chain = {
        "90": {
            "ce": {"implied_volatility": 20.0, "oi": 400},
            "pe": {"implied_volatility": 20.0, "oi": 0},
        },
        "100": {
            "ce": {"implied_volatility": 20.0, "oi": 0},
            "pe": {"implied_volatility": 20.0, "oi": 500},
        },
        "110": {
            "ce": {"implied_volatility": 20.0, "oi": 300},
            "pe": {"implied_volatility": 20.0, "oi": 0},
        },
    }

    frame, resistance, support, hvl, net_gex, absolute_gex = analyze_option_chain(
        chain=chain,
        spot=100.0,
        time_to_expiry=0.25,
        risk_free_rate=0.05,
        fallback_iv=15.0,
        strike_window=0.20,
    )

    expected_atm_put_gex = (
        calculate_gamma(100.0, 100.0, 0.25, 0.05, 0.20) * 500 * 100 / 1e6 * -1
    )
    assert frame["Strike"].tolist() == [90.0, 100.0, 110.0]
    assert frame.loc[frame["Strike"] == 100.0, "Net_GEX"].item() == pytest.approx(
        expected_atm_put_gex
    )
    assert resistance == 110.0
    assert support == 100.0
    assert hvl == 100.0
    assert net_gex == pytest.approx(frame["Net_GEX"].sum())
    assert absolute_gex == pytest.approx(frame["Net_GEX"].abs().sum())


def test_analyze_option_chain_uses_percent_fallback_iv_and_strike_window() -> None:
    chain = {
        "100": {
            "ce": {"implied_volatility": 0, "oi": 10},
            "pe": {"implied_volatility": 0, "oi": 0},
        },
        "120": {
            "ce": {"implied_volatility": 20, "oi": 1000},
            "pe": {"implied_volatility": 20, "oi": 0},
        },
    }

    frame, *_ = analyze_option_chain(
        chain=chain,
        spot=100.0,
        time_to_expiry=0.25,
        risk_free_rate=0.05,
        fallback_iv=15.0,
    )

    expected = calculate_gamma(100.0, 100.0, 0.25, 0.05, 0.15) * 10 * 100 / 1e6
    assert frame["Strike"].tolist() == [100.0]
    assert frame["Net_GEX"].item() == pytest.approx(expected)


def test_analyze_empty_chain_returns_neutral_levels() -> None:
    frame, resistance, support, hvl, net_gex, absolute_gex = analyze_option_chain(
        chain={},
        spot=25_000.0,
        time_to_expiry=0.25,
        risk_free_rate=0.071,
        fallback_iv=15.0,
    )

    assert frame.empty
    assert (resistance, support, hvl, net_gex, absolute_gex) == (
        0.0,
        0.0,
        25_000.0,
        0.0,
        0.0,
    )
