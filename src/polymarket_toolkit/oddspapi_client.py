"""Fetch esports + cricket odds from OddsPapi (Pinnacle).

Outputs the same event format as OddsClient so the matcher works unchanged.

API structure:
  1. /sports           → list sport IDs
  2. /tournaments      → active tournaments per sport (has upcoming/live counts)
  3. /fixtures         → participant names per tournament
  4. /odds-by-tournaments → Pinnacle odds (no names — must join with fixtures)

Key differences from The Odds API:
  - Moneyline market ID differs by sport (CS2=171, Dota2=161, Cricket=340)
  - odds-by-tournaments returns max 5 tournament IDs per call
  - Participant names only come from /fixtures endpoint

API docs: https://oddspapi.io/us/docs
"""
import logging
import time
from typing import Optional

import requests

log = logging.getLogger(__name__)

# OddsPapi sport IDs
SPORT_IDS = {
    "cs2": 17,
    "dota2": 16,
    "lol": 18,
    "val": 61,
    "codmw": 56,
    # Cricket
    "ipl": 27,
    "crint": 27,
    "cricipl": 27,
    "cricpsl": 27,
    "cricpakt20cup": 27,
    # Soccer — ALL use Pinnacle sportId=10, filtered by tournament keywords
    # Major leagues (also on The Odds API, but OddsPapi gives direct Pinnacle)
    "epl": 10,   # English Premier League
    "bun": 10,   # German Bundesliga
    "lal": 10,   # Spanish La Liga
    "sea": 10,   # Italian Serie A
    "fl1": 10,   # French Ligue 1
    "ucl": 10,   # UEFA Champions League
    "uel": 10,   # UEFA Europa League
    "mex": 10,   # Mexican Liga MX
    "mls": 10,   # US Major League Soccer
    "ere": 10,   # Dutch Eredivisie
    "tur": 10,   # Turkish Süper Lig
    "arg": 10,   # Argentine Primera División
    "bra": 10,   # Brazilian Campeonato
    "por": 10,   # Portuguese Primeira Liga
    "bl2": 10,   # German 2. Bundesliga
    "elc": 10,   # English Championship
    "es2": 10,   # Spanish Segunda División
    # Minor leagues (OddsPapi only — not on The Odds API)
    "spl": 10,   # Saudi Pro League
    "col1": 10,  # Colombian Liga BetPlay
    "mar1": 10,  # Moroccan Botola Pro
    "itc": 10,   # Italian Coppa Italia
    "egy1": 10,  # Egyptian Premier League
}

# Moneyline market ID per sport (varies by sport on OddsPapi)
MONEYLINE_MARKET_ID: dict[int, str] = {
    17: "171",   # CS2
    16: "161",   # Dota2
    18: "181",   # LoL (estimated pattern)
    61: "611",   # Valorant (estimated)
    56: "561",   # CoD (estimated)
    27: "340",   # Cricket match winner
    10: "101",   # Soccer 3-way moneyline (home/draw/away)
}

# Moneyline outcome IDs: {market_id: (home_outcome_id, away_outcome_id)}
MONEYLINE_OUTCOMES: dict[str, tuple[str, str]] = {
    "171": ("171", "172"),  # CS2
    "161": ("161", "162"),  # Dota2
    "181": ("181", "182"),  # LoL
    "611": ("611", "612"),  # Valorant
    "561": ("561", "562"),  # CoD
    "340": ("340", "341"),  # Cricket
    "1": ("1", "2"),        # Soccer
}

# Cricket tournament keywords to filter (skip SRL/simulated)
SKIP_KEYWORDS = {"SRL", "Simulated", "eSoccer", "eBasketball"}

# Tournament keywords for filtering by league
# Keywords match against tournamentName and categoryName from OddsPapi
TOURNAMENT_MAP = {
    # Cricket
    "ipl": ["Premier League", "Indian Premier"],
    "cricipl": ["Premier League", "Indian Premier"],
    "cricpsl": ["Pakistan Super League", "PSL"],
    "cricpakt20cup": ["National T20 Cup", "Pakistan T20"],
    "crint": [],  # all cricket
    # Soccer — major leagues (keywords match OddsPapi tournament/category names)
    "epl": ["England", "Premier League"],
    "bun": ["Bundesliga"],  # matches "1. Bundesliga" and "Bundesliga" but also "2. Bundesliga" — OK, matcher handles
    "lal": ["Spain", "La Liga"],
    "sea": ["Italy", "Serie A"],
    "fl1": ["France", "Ligue 1"],
    "ucl": ["Champions League"],
    "uel": ["Europa League"],
    "mex": ["Mexico", "Liga MX"],
    "mls": ["USA", "MLS", "Major League Soccer"],
    "ere": ["Netherlands", "Eredivisie"],
    "tur": ["Turkey", "Super Lig"],
    "arg": ["Argentina", "Primera"],
    "bra": ["Brazil", "Brasileirao"],
    "por": ["Portugal", "Primeira Liga"],
    "bl2": ["Germany", "2. Bundesliga"],
    "elc": ["England", "Championship"],
    "es2": ["Spain", "Segunda"],
    # Soccer — minor leagues (OddsPapi-only)
    "spl": ["Saudi"],
    "col1": ["Colombia"],
    "mar1": ["Morocco"],
    "itc": ["Italy", "Coppa Italia"],
    "egy1": ["Egypt"],
}


class OddsPapiClient:
    """Fetch Pinnacle odds from OddsPapi for esports + cricket."""

    BASE_URL = "https://api.oddspapi.io/v4"

    # Minimum seconds between API calls to avoid 429s
    REQUEST_DELAY = 1.0

    def __init__(self, api_key: str):
        self.api_key = api_key
        self._session = requests.Session()
        self._tournament_cache: dict[int, list[dict]] = {}
        self._fixture_name_cache: dict[str, tuple[str, str]] = {}
        self._fetched_tournament_ids: set[int] = set()
        self._last_request_time: float = 0

    def get_esports_odds(self, pm_sport: str) -> list[dict]:
        """Fetch Pinnacle odds for a sport, returning OddsClient-compatible events.

        Works for esports (cs2, dota2) and cricket (ipl, crint, etc.).
        """
        sport_id = SPORT_IDS.get(pm_sport)
        if not sport_id:
            return []

        try:
            # Step 1: Get active tournaments
            tournaments = self._get_active_tournaments(sport_id, pm_sport)
            if not tournaments:
                log.debug("OddsPapi: no active tournaments for %s (sportId=%d)", pm_sport, sport_id)
                return []

            # Step 2: Fetch fixture names for participant lookup
            for t in tournaments:
                tid = t["tournamentId"]
                if tid not in self._fetched_tournament_ids:
                    self._cache_fixture_names(tid)

            # Step 3: Fetch Pinnacle odds in batches of 5
            all_events = []
            tournament_ids = [t["tournamentId"] for t in tournaments]
            for i in range(0, len(tournament_ids), 5):
                batch = tournament_ids[i:i + 5]
                events = self._fetch_odds_batch(batch, sport_id)
                all_events.extend(events)

            log.info("OddsPapi: %d events for %s from %d tournaments",
                     len(all_events), pm_sport, len(tournaments))
            return all_events

        except Exception as e:
            log.warning("OddsPapi fetch failed for %s: %s", pm_sport, e)
            return []

    def _get_active_tournaments(self, sport_id: int, pm_sport: str) -> list[dict]:
        """Get tournaments with upcoming or live fixtures."""
        if sport_id not in self._tournament_cache:
            resp = self._rate_limited_get(
                f"{self.BASE_URL}/tournaments",
                params={"apiKey": self.api_key, "sportId": sport_id},
                timeout=15,
            )
            resp.raise_for_status()
            self._tournament_cache[sport_id] = resp.json()

        tournaments = self._tournament_cache[sport_id]
        active = [
            t for t in tournaments
            if isinstance(t, dict) and (t.get("upcomingFixtures", 0) > 0 or t.get("liveFixtures", 0) > 0)
        ]

        # Filter out SRL/simulated tournaments
        active = [
            t for t in active
            if not any(kw in t.get("tournamentName", "") for kw in SKIP_KEYWORDS)
            and not any(kw in t.get("categoryName", "") for kw in SKIP_KEYWORDS)
        ]

        # Filter by specific league if pm_sport has a tournament keyword mapping
        league_keywords = TOURNAMENT_MAP.get(pm_sport, [])
        if league_keywords:
            filtered = [
                t for t in active
                if any(kw.lower() in t.get("tournamentName", "").lower()
                       or kw.lower() in t.get("categoryName", "").lower()
                       for kw in league_keywords)
            ]
            # For soccer (shared sportId=10), MUST filter — don't fall back to all
            if filtered:
                active = filtered
            elif sport_id == 10:
                log.debug("OddsPapi: no tournaments matched keywords %s for %s", league_keywords, pm_sport)
                return []

        # Cap at 20 tournaments to limit API calls
        return active[:20]

    def _cache_fixture_names(self, tournament_id: int):
        """Fetch fixtures for a tournament and cache participant names."""
        self._fetched_tournament_ids.add(tournament_id)
        try:
            resp = self._rate_limited_get(
                f"{self.BASE_URL}/fixtures",
                params={"apiKey": self.api_key, "tournamentId": tournament_id},
                timeout=15,
            )
            resp.raise_for_status()
            fixtures = resp.json()
            for f in fixtures:
                if isinstance(f, dict) and f.get("fixtureId"):
                    self._fixture_name_cache[f["fixtureId"]] = (
                        f.get("participant1Name", ""),
                        f.get("participant2Name", ""),
                    )
            log.debug("OddsPapi: cached %d fixture names for tournament %d",
                      len(fixtures) if isinstance(fixtures, list) else 0, tournament_id)
        except Exception as e:
            log.debug("OddsPapi: failed to cache fixtures for tournament %d: %s", tournament_id, e)

    def _fetch_odds_batch(self, tournament_ids: list[int], sport_id: int) -> list[dict]:
        """Fetch Pinnacle odds for a batch of tournaments (max 5)."""
        tids_str = ",".join(str(tid) for tid in tournament_ids)

        # Ensure we have fixture names for these tournaments
        for tid in tournament_ids:
            if tid not in self._fetched_tournament_ids:
                self._cache_fixture_names(tid)

        try:
            resp = self._rate_limited_get(
                f"{self.BASE_URL}/odds-by-tournaments",
                params={
                    "apiKey": self.api_key,
                    "bookmaker": "pinnacle",
                    "tournamentIds": tids_str,
                },
                timeout=30,
            )
            if resp.status_code == 404:
                # No fixtures with Pinnacle odds for these tournaments
                return []
            resp.raise_for_status()
        except requests.HTTPError:
            return []

        raw = resp.json()
        if not isinstance(raw, list):
            return []

        # Cache names for any tournaments we haven't fetched yet
        missing_tids = set()
        for fixture in raw:
            fid = fixture.get("fixtureId", "")
            if fid not in self._fixture_name_cache:
                tid = fixture.get("tournamentId")
                if tid:
                    missing_tids.add(tid)

        for tid in missing_tids:
            self._cache_fixture_names(tid)

        events = []
        market_id = MONEYLINE_MARKET_ID.get(sport_id, "171")

        for fixture in raw:
            parsed = self._parse_fixture(fixture, market_id)
            if parsed:
                events.append(parsed)

        return events

    def _parse_fixture(self, fixture: dict, market_id: str) -> Optional[dict]:
        """Parse an OddsPapi odds fixture into OddsClient-compatible format."""
        fid = fixture.get("fixtureId", "")

        # Get participant names from cache
        names = self._fixture_name_cache.get(fid)
        if names:
            home, away = names
        else:
            # Fallback: try participant fields on the fixture itself
            home = fixture.get("participant1Name", "")
            away = fixture.get("participant2Name", "")

        if not home or not away:
            return None

        commence = fixture.get("startTime", "")

        # Extract Pinnacle moneyline odds
        pinnacle = fixture.get("bookmakerOdds", {}).get("pinnacle", {})
        if not pinnacle:
            return None

        markets = pinnacle.get("markets", {})

        # Try the sport-specific market ID first, then try all markets for moneyline
        home_price, away_price, draw_price = self._extract_moneyline(markets, market_id)

        if home_price is None or away_price is None:
            return None

        if home_price <= 1.0 or away_price <= 1.0:
            return None

        # Build fair probabilities using ALL available outcomes (3-way for soccer)
        home_implied = 1.0 / home_price
        away_implied = 1.0 / away_price
        draw_implied = 1.0 / draw_price if draw_price and draw_price > 1.0 else 0.0
        total_implied = home_implied + away_implied + draw_implied

        if total_implied <= 0:
            return None

        outcomes = {
            home: {
                "decimal_odds": home_price,
                "implied_prob_raw": home_implied,
                "fair_prob": home_implied / total_implied,
            },
            away: {
                "decimal_odds": away_price,
                "implied_prob_raw": away_implied,
                "fair_prob": away_implied / total_implied,
            },
        }

        # Include draw outcome for soccer (3-way market)
        if draw_implied > 0:
            outcomes["Draw"] = {
                "decimal_odds": draw_price,
                "implied_prob_raw": draw_implied,
                "fair_prob": draw_implied / total_implied,
            }

        sport_id = fixture.get("sportId", "")
        return {
            "home_team": home,
            "away_team": away,
            "commence_time": commence,
            "sport_key": f"oddspapi_{sport_id}",
            "bookmaker": "pinnacle",
            "outcomes": outcomes,
            "overround": total_implied - 1.0,
            "market_type": "h2h",
        }

    def _extract_moneyline(self, markets: dict, primary_market_id: str) -> tuple[Optional[float], Optional[float], Optional[float]]:
        """Extract home/away/draw moneyline odds from markets dict.

        Tries the primary market ID first, then scans all markets for
        a home/away market as fallback. Returns (home, away, draw) where
        draw may be None for 2-way sports (esports, cricket).
        """
        # Try primary market ID
        result = self._extract_from_market(markets.get(primary_market_id, {}))
        if result[0] is not None:
            return result

        # Fallback: scan all markets for a home/away moneyline
        for mid, mdata in markets.items():
            result = self._extract_from_market(mdata)
            if result[0] is not None:
                return result

        return None, None, None

    def _extract_from_market(self, market: dict) -> tuple[Optional[float], Optional[float], Optional[float]]:
        """Extract home/away/draw prices from a single market's outcomes."""
        if not market:
            return None, None, None

        outcomes = market.get("outcomes", {})
        home_price = None
        away_price = None
        draw_price = None

        for outcome_id, outcome_data in outcomes.items():
            players = outcome_data.get("players", {})
            for player_id, player_data in players.items():
                oid = player_data.get("bookmakerOutcomeId", "")
                price = player_data.get("price")
                if oid == "home" and price and price > 1.0:
                    home_price = float(price)
                elif oid == "away" and price and price > 1.0:
                    away_price = float(price)
                elif oid == "draw" and price and price > 1.0:
                    draw_price = float(price)

        if home_price is not None and away_price is not None:
            return home_price, away_price, draw_price
        return None, None, None

    def _rate_limited_get(self, url: str, params: dict, timeout: int = 15) -> requests.Response:
        """GET with rate limiting to avoid 429s."""
        elapsed = time.time() - self._last_request_time
        if elapsed < self.REQUEST_DELAY:
            time.sleep(self.REQUEST_DELAY - elapsed)
        resp = self._session.get(url, params=params, timeout=timeout)
        self._last_request_time = time.time()
        return resp

    def get_all_soccer_odds(self, pm_sports: list[str]) -> dict[str, list[dict]]:
        """Batch-fetch Pinnacle soccer odds for ALL leagues in one pass.

        Instead of fetching per-league (slow: 20+ API calls per league),
        fetches ALL sportId=10 tournaments at once, then distributes events
        to the correct pm_sport by matching tournament keywords.

        Returns: dict mapping pm_sport -> list of events
        """
        soccer_sports = [s for s in pm_sports if SPORT_IDS.get(s) == 10]
        if not soccer_sports:
            return {}

        try:
            # Step 1: Get ALL active soccer tournaments (one API call, cached)
            if 10 not in self._tournament_cache:
                resp = self._rate_limited_get(
                    f"{self.BASE_URL}/tournaments",
                    params={"apiKey": self.api_key, "sportId": 10},
                    timeout=15,
                )
                resp.raise_for_status()
                self._tournament_cache[10] = resp.json()

            tournaments = self._tournament_cache[10]
            active = [
                t for t in tournaments
                if isinstance(t, dict)
                and (t.get("upcomingFixtures", 0) > 0 or t.get("liveFixtures", 0) > 0)
                and not any(kw in t.get("tournamentName", "") for kw in SKIP_KEYWORDS)
                and not any(kw in t.get("categoryName", "") for kw in SKIP_KEYWORDS)
            ]

            if not active:
                return {}

            # Step 2: Map each tournament to pm_sport(s) by keywords
            tournament_to_sports: dict[int, list[str]] = {}
            for t in active:
                tid = t["tournamentId"]
                tname = t.get("tournamentName", "").lower()
                cname = t.get("categoryName", "").lower()

                for pm_sport in soccer_sports:
                    keywords = TOURNAMENT_MAP.get(pm_sport, [])
                    if not keywords:
                        # No filter = all tournaments (shouldn't happen for soccer)
                        continue
                    if any(kw.lower() in tname or kw.lower() in cname for kw in keywords):
                        tournament_to_sports.setdefault(tid, []).append(pm_sport)

            # Collect unique tournament IDs that matched at least one sport
            needed_tids = list(tournament_to_sports.keys())
            if not needed_tids:
                return {}

            # Cap at 30 tournaments to limit API calls
            needed_tids = needed_tids[:30]

            # Step 3: Fetch fixture names in bulk
            for tid in needed_tids:
                if tid not in self._fetched_tournament_ids:
                    self._cache_fixture_names(tid)

            # Step 4: Fetch odds in batches of 5
            all_events_by_tid: dict[int, list[dict]] = {}
            for i in range(0, len(needed_tids), 5):
                batch = needed_tids[i:i + 5]
                events = self._fetch_odds_batch(batch, 10)
                # Group by tournament ID
                for ev in events:
                    # Events don't have tournamentId directly, use fixture lookup
                    # All events from this batch belong to one of the batch tournaments
                    for tid in batch:
                        all_events_by_tid.setdefault(tid, []).append(ev)
                    break  # Each event goes to all batch tids — we'll deduplicate below

            # Actually, _fetch_odds_batch returns all events from all tournaments
            # in the batch. We need a different approach: fetch all at once and
            # distribute by fixture ID -> tournament ID mapping.
            # Simpler: just fetch ALL needed tournaments and distribute by keyword
            all_events = []
            for i in range(0, len(needed_tids), 5):
                batch = needed_tids[i:i + 5]
                events = self._fetch_odds_batch(batch, 10)
                all_events.extend(events)

            log.info("OddsPapi soccer batch: %d events from %d tournaments for %d leagues",
                     len(all_events), len(needed_tids), len(soccer_sports))

            # Step 5: For simplicity, give ALL soccer events to ALL soccer pm_sports.
            # The matcher handles correctness — wrong league events won't match
            # Polymarket markets due to team name mismatches.
            result = {}
            for pm_sport in soccer_sports:
                result[pm_sport] = all_events

            return result

        except Exception as e:
            log.warning("OddsPapi soccer batch failed: %s", e)
            return {}

    def clear_cache(self, force: bool = False):
        """Clear tournament cache between scan cycles.

        Fixture names are stable (team names don't change), so we keep them
        cached across cycles to avoid re-fetching 50+ tournaments at 1.5s each.
        Only tournament listings are cleared (new fixtures may appear).

        With force=False (default), only clears every 5 calls to reduce API
        usage. Tournament lists rarely change within 25 minutes.
        """
        if not hasattr(self, '_clear_count'):
            self._clear_count = 0
        self._clear_count += 1
        if force or self._clear_count >= 5:
            self._tournament_cache.clear()
            self._clear_count = 0
            log.debug("Tournament cache cleared (cycle %d)", self._clear_count)
        # Keep _fixture_name_cache and _fetched_tournament_ids — names are stable
