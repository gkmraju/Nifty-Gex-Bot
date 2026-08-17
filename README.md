# Nifty GEX Command Centre

A Streamlit dashboard that reads the Dhan NIFTY 50 option chain, estimates gamma
exposure (GEX), highlights support/resistance and the hedge-volatility level
(HVL), and can send market alerts to Telegram.

> **Important:** This project is an analytical tool, not financial advice. Its
> calculations use model assumptions and live third-party data. Validate outputs
> independently before making trading decisions.

## What it does

- Selects the next two expirations plus the relevant monthly expiration.
- Calculates call and put gamma exposure inside an 8% spot-price window.
- Identifies the strongest positive/negative GEX strikes and the nearest
  cumulative-GEX sign flip.
- Displays live GEX and momentum charts in Streamlit.
- Sends optional Telegram breach, regime-change, and chart alerts.

## Project structure

```text
gex_teleport.py             Streamlit UI, Dhan access, alerts, and refresh loop
nifty_gex/calculations.py   Deterministic GEX calculations
tests/                      Numerical regression tests
```

The calculation module intentionally has no UI, network, credential, or clock
access. This keeps the numerical behavior testable while the live application
remains unchanged.

## Local setup

Python 3.11 is the supported development version.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
```

Create `.streamlit/secrets.toml` from `.streamlit/secrets.example.toml` and add
your Dhan client ID and Telegram settings. The real secrets file is ignored by
Git. For legacy local setups, `dhan_credentials.py` remains supported and is
also ignored.

Start the dashboard:

```bash
streamlit run gex_teleport.py
```

The dashboard asks for the current Dhan access token at runtime and stores it
only in the Streamlit session.

## Development checks

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m ruff check nifty_gex tests
python -m pytest
python -m compileall -q gex_teleport.py nifty_gex
```

Pull requests and pushes to `main` run the same checks in GitHub Actions.

## Current boundaries

- IV falls back to the at-the-money average, then to the configured 15% default.
- Call GEX is treated as positive and put GEX as negative, matching the existing
  command-centre model.
- The project does not place orders or manage positions.
