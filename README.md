# polymarket-toolkit

Building blocks for prediction-market research bots on [Polymarket](https://polymarket.com).
Five focused, independent modules — pick the ones you need.

```
pip install polymarket-toolkit
```

## What's in the box

| Module | What it does |
| --- | --- |
| `matcher` | Fuzzy-match Polymarket markets to external sportsbook odds. Sport-aware abbreviations (NBA / NHL / NFL / CBB / 60+ soccer leagues), tennis surname matching with truncation handling, h2h / spread / totals support, slug date extraction, market-type classification. |
| `edge_validator` | Statistical validation of claimed edges: binomial test against win rate, one-sample t-test against expected return, Wald-Wolfowitz runs test for streak independence. Quick gut-check for whether a strategy has a real edge or is overfit. |
| `trade_journal` | Crash-safe append-only JSONL trade journal. Atomic writes, structured fields for entries/exits/merges/redemptions, replay-friendly. |
| `trade_analytics` | Sharpe ratio, max drawdown (with bulk-resolve grouping), Brier score, calibration plots. Works on the `trade_journal` output format. |
| `oddspapi_client` | HTTP client for the [OddsPapi](https://oddspapi.io) odds API. Rate-limited, fixture-name caching, batch tournament fetching. Bring your own API key. |

Each module is self-contained — `import polymarket_toolkit.matcher` doesn't pull in the others.

## Quick examples

### Match a Polymarket market to bookmaker odds

```python
from polymarket_toolkit.matcher import match_markets

pm_markets = [
    {
        "sport": "epl",
        "slug": "epl-ars-mun-2026-03-01-ars",
        "question": "Will Arsenal win?",
        "outcomes": ["Yes", "No"],
        "prices": [0.50, 0.50],
        "end_date": "2026-03-01T17:00:00Z",
    },
]

odds_events = [
    {
        "home_team": "Arsenal",
        "away_team": "Manchester United",
        "commence_time": "2026-03-01T15:00:00Z",
        "outcomes": {
            "Arsenal": {"fair_prob": 0.55, "decimal_odds": 1.75},
            "Manchester United": {"fair_prob": 0.25, "decimal_odds": 3.80},
            "Draw": {"fair_prob": 0.20, "decimal_odds": 4.50},
        },
    },
]

edges = match_markets(pm_markets, odds_events)
for e in edges:
    print(f"{e['slug']}: pm_price={e['pm_price']:.2f} fair={e['fair_prob']:.2f} edge={e['edge_pct']:.1f}%")
```

### Validate an edge claim is real, not noise

```python
from polymarket_toolkit.edge_validator import binomial_edge_test, runs_test

# 47 wins out of 80 trades, claimed edge implies 55% win rate
result = binomial_edge_test(wins=47, total=80, expected_p=0.55)
print(f"p-value: {result['p_value']:.3f}")
print(f"Real edge?  {result['significant']}")

# Are wins clustered (lucky streaks) or independent?
sequence = "WLWWLLWLWLWWWLLWLW"
streak = runs_test([1 if c == "W" else 0 for c in sequence])
print(f"Streak p-value: {streak['p_value']:.3f}")
```

### Log a trade to a crash-safe journal

```python
from polymarket_toolkit.trade_journal import TradeJournal

journal = TradeJournal("./journal.jsonl")
journal.log_entry(
    token_id="0x123...",
    slug="epl-ars-mun-2026-03-01-ars",
    side="BUY",
    price=0.50,
    shares=10.0,
    edge_pct=8.5,
)
```

### Compute Sharpe / drawdown from a journal

```python
from polymarket_toolkit.trade_analytics import compute_sharpe, compute_max_drawdown

trades = list(journal.read_all())
sharpe = compute_sharpe(trades, periods_per_year=365)
mdd = compute_max_drawdown(trades)
print(f"Sharpe: {sharpe:.2f}, Max DD: ${mdd:.2f}")
```

### Pull bookmaker odds via OddsPapi

```python
import os
from polymarket_toolkit.oddspapi_client import OddsPapiClient

client = OddsPapiClient(api_key=os.environ["ODDSPAPI_API_KEY"])
soccer = client.get_all_soccer_odds(["epl", "bun", "ucl"])
```

## Running the tests

```
pip install -e ".[dev]"
pytest -v
```

## License

MIT — see [LICENSE](LICENSE).

## Disclaimer

For research and educational use. Trading prediction markets carries financial risk; nothing here is investment advice.
