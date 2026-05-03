"""polymarket-toolkit: building blocks for prediction-market research bots.

Modules:
    matcher          - Fuzzy-match Polymarket markets to external sportsbook odds
    edge_validator   - Statistical validation of edge claims (binomial, t-test, runs test)
    trade_journal    - Crash-safe JSONL trade journal with append-only writes
    trade_analytics  - Sharpe / drawdown / Brier score / calibration metrics
    oddspapi_client  - HTTP client for the OddsPapi sportsbook odds API

Each module is independent and can be imported on its own.
"""

__version__ = "0.1.0"
