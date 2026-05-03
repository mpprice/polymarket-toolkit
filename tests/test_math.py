"""Unit tests for core math: 3-way normalization, spread sign, totals interpolation, draw matching."""
import pytest

from polymarket_toolkit.matcher import _find_fair_prob, _find_spread_fair_prob, _find_total_fair_prob


# ---------------------------------------------------------------------------
# 1. Three-way normalization (OddsPapi soccer)
# ---------------------------------------------------------------------------

class TestThreeWayNormalization:
    """Verify that 3-way soccer fair probs include draw in denominator."""

    def _build_3way_outcomes(self, h_price, d_price, a_price):
        """Simulate what OddsPapiClient._parse_fixture produces."""
        hi, di, ai = 1/h_price, 1/d_price, 1/a_price
        total = hi + di + ai
        return {
            "Home FC": {"decimal_odds": h_price, "fair_prob": hi / total},
            "Away FC": {"decimal_odds": a_price, "fair_prob": ai / total},
            "Draw":    {"decimal_odds": d_price, "fair_prob": di / total},
        }

    def test_fair_probs_sum_to_one(self):
        outcomes = self._build_3way_outcomes(1.80, 3.50, 5.00)
        total = sum(d["fair_prob"] for d in outcomes.values())
        assert abs(total - 1.0) < 1e-9

    def test_favourite_not_inflated(self):
        """Old bug: 2-way norm gave favourite ~0.735, correct 3-way gives ~0.534."""
        outcomes = self._build_3way_outcomes(1.80, 3.50, 5.00)
        home_fair = outcomes["Home FC"]["fair_prob"]
        assert home_fair < 0.60, f"Favourite prob {home_fair:.3f} too high — likely 2-way bug"
        assert home_fair > 0.50, f"Favourite prob {home_fair:.3f} unexpectedly low"

    def test_draw_prob_reasonable(self):
        outcomes = self._build_3way_outcomes(1.80, 3.50, 5.00)
        draw_fair = outcomes["Draw"]["fair_prob"]
        assert 0.20 < draw_fair < 0.35

    def test_heavy_favourite_still_correct(self):
        """Home at 1.20 (heavy fav), Draw 6.0, Away 12.0."""
        outcomes = self._build_3way_outcomes(1.20, 6.00, 12.00)
        total = sum(d["fair_prob"] for d in outcomes.values())
        assert abs(total - 1.0) < 1e-9
        assert outcomes["Home FC"]["fair_prob"] > 0.75
        assert outcomes["Draw"]["fair_prob"] < 0.20

    def test_even_match(self):
        """Symmetric home/away, draw in middle."""
        outcomes = self._build_3way_outcomes(2.80, 3.20, 2.80)
        assert abs(outcomes["Home FC"]["fair_prob"] - outcomes["Away FC"]["fair_prob"]) < 1e-9
        total = sum(d["fair_prob"] for d in outcomes.values())
        assert abs(total - 1.0) < 1e-9

    def test_2way_vs_3way_difference(self):
        """Quantify the bug: 2-way norm vs 3-way should differ significantly for soccer."""
        h, d, a = 1.80, 3.50, 5.00
        hi, di, ai = 1/h, 1/d, 1/a
        total_3 = hi + di + ai
        total_2 = hi + ai  # buggy

        home_3way = hi / total_3
        home_2way = hi / total_2
        # The difference should be large (~20pp)
        assert home_2way - home_3way > 0.15, "Expected significant inflation from 2-way bug"


# ---------------------------------------------------------------------------
# 2. Spread interpolation sign
# ---------------------------------------------------------------------------

class TestSpreadInterpolation:
    """Verify spread sign convention: bigger absolute spread = harder for fav, easier for dog."""

    @pytest.fixture
    def spread_outcomes(self):
        return {
            "Home Team": {"point": -1.5, "fair_prob": 0.45},
            "Away Team": {"point": 1.5, "fair_prob": 0.55},
        }

    def test_favourite_wider_spread_decreases_prob(self, spread_outcomes):
        """Home -1.5 -> PM asks -1.75: harder to cover, prob should decrease."""
        result = _find_spread_fair_prob("Yes", 1.75, True, False, spread_outcomes, "Home Team", "Away Team")
        assert result is not None
        assert result < 0.45, f"Favourite prob {result:.3f} should decrease (was 0.45)"

    def test_underdog_wider_spread_increases_prob(self, spread_outcomes):
        """Away +1.5 -> PM asks +1.75: easier to cover, prob should increase."""
        result = _find_spread_fair_prob("Yes", 1.75, False, True, spread_outcomes, "Home Team", "Away Team")
        assert result is not None
        assert result > 0.55, f"Underdog prob {result:.3f} should increase (was 0.55)"

    def test_favourite_tighter_spread_increases_prob(self, spread_outcomes):
        """Home -1.5 -> PM asks -1.25: easier to cover, prob should increase."""
        result = _find_spread_fair_prob("Yes", 1.25, True, False, spread_outcomes, "Home Team", "Away Team")
        assert result is not None
        assert result > 0.45, f"Favourite prob {result:.3f} should increase (was 0.45)"

    def test_underdog_tighter_spread_decreases_prob(self, spread_outcomes):
        """Away +1.5 -> PM asks +1.25: harder to cover, prob should decrease."""
        result = _find_spread_fair_prob("Yes", 1.25, False, True, spread_outcomes, "Home Team", "Away Team")
        assert result is not None
        assert result < 0.55, f"Underdog prob {result:.3f} should decrease (was 0.55)"

    def test_exact_match_no_adjustment(self, spread_outcomes):
        """Exact line match: no interpolation needed."""
        result = _find_spread_fair_prob("Yes", 1.5, True, False, spread_outcomes, "Home Team", "Away Team")
        assert result is not None
        assert abs(result - 0.45) < 1e-9

    def test_gap_too_large_returns_none(self, spread_outcomes):
        """Gap > 0.5 should return None (too unreliable to interpolate)."""
        result = _find_spread_fair_prob("Yes", 2.5, True, False, spread_outcomes, "Home Team", "Away Team")
        assert result is None

    def test_no_outcome_returns_none(self, spread_outcomes):
        """No outcome for No"""
        result = _find_spread_fair_prob("Yes", 1.5, False, False, spread_outcomes, "Home Team", "Away Team")
        assert result is None

    def test_symmetry(self, spread_outcomes):
        """Favourite + underdog adjustments should be symmetric in magnitude."""
        fav = _find_spread_fair_prob("Yes", 1.75, True, False, spread_outcomes, "Home Team", "Away Team")
        dog = _find_spread_fair_prob("Yes", 1.75, False, True, spread_outcomes, "Home Team", "Away Team")
        assert fav is not None and dog is not None
        fav_shift = abs(fav - 0.45)
        dog_shift = abs(dog - 0.55)
        # Should be same magnitude (both shifting by 0.25 * PROB_SHIFT * 2)
        assert abs(fav_shift - dog_shift) < 1e-9

    def test_adjusted_prob_bounded(self):
        """Even with extreme inputs, output should be in [0.02, 0.98]."""
        outcomes = {
            "Fav": {"point": -0.5, "fair_prob": 0.95},
            "Dog": {"point": 0.5, "fair_prob": 0.05},
        }
        result = _find_spread_fair_prob("Yes", 0.75, False, True, outcomes, "Fav", "Dog")
        assert result is not None
        assert 0.02 <= result <= 0.98


# ---------------------------------------------------------------------------
# 3. Totals (O/U) interpolation
# ---------------------------------------------------------------------------

class TestTotalsInterpolation:

    def test_exact_match_over(self):
        outcomes = {"Over": {"point": 2.5, "fair_prob": 0.55}, "Under": {"point": 2.5, "fair_prob": 0.45}}
        assert _find_total_fair_prob("Over", 2.5, outcomes) == 0.55

    def test_exact_match_under(self):
        outcomes = {"Over": {"point": 2.5, "fair_prob": 0.55}, "Under": {"point": 2.5, "fair_prob": 0.45}}
        assert _find_total_fair_prob("Under", 2.5, outcomes) == 0.45

    def test_lower_line_higher_over_prob(self):
        """Pinnacle line 2.75, PM asks 2.5: lower line = easier Over = higher prob."""
        outcomes = {"Over": {"point": 2.75, "fair_prob": 0.50}, "Under": {"point": 2.75, "fair_prob": 0.50}}
        result = _find_total_fair_prob("Over", 2.5, outcomes)
        assert result is not None
        assert result > 0.50, f"Over at lower line should have higher prob, got {result:.3f}"

    def test_higher_line_lower_over_prob(self):
        """Pinnacle line 2.25, PM asks 2.5: higher line = harder Over = lower prob."""
        outcomes = {"Over": {"point": 2.25, "fair_prob": 0.55}, "Under": {"point": 2.25, "fair_prob": 0.45}}
        result = _find_total_fair_prob("Over", 2.5, outcomes)
        assert result is not None
        assert result < 0.55, f"Over at higher line should have lower prob, got {result:.3f}"

    def test_lower_line_lower_under_prob(self):
        """Pinnacle line 2.75, PM asks 2.5: lower line = harder Under = lower prob."""
        outcomes = {"Over": {"point": 2.75, "fair_prob": 0.50}, "Under": {"point": 2.75, "fair_prob": 0.50}}
        result = _find_total_fair_prob("Under", 2.5, outcomes)
        assert result is not None
        assert result < 0.50

    def test_gap_too_large_soccer(self):
        """Soccer gap > 0.5 should return None."""
        outcomes = {"Over": {"point": 2.5, "fair_prob": 0.55}, "Under": {"point": 2.5, "fair_prob": 0.45}}
        result = _find_total_fair_prob("Over", 3.5, outcomes)
        assert result is None

    def test_nba_large_gap_ok(self):
        """NBA totals (~220): gap of 1.5 should still interpolate."""
        outcomes = {"Over": {"point": 220.5, "fair_prob": 0.52}, "Under": {"point": 220.5, "fair_prob": 0.48}}
        result = _find_total_fair_prob("Over", 219.0, outcomes)
        assert result is not None
        assert result > 0.52  # lower line = easier over

    def test_nba_gap_too_large(self):
        """NBA gap > 2.0 should return None."""
        outcomes = {"Over": {"point": 220.5, "fair_prob": 0.52}, "Under": {"point": 220.5, "fair_prob": 0.48}}
        result = _find_total_fair_prob("Over", 217.0, outcomes)
        assert result is None

    def test_adjusted_prob_bounded(self):
        outcomes = {"Over": {"point": 2.5, "fair_prob": 0.98}, "Under": {"point": 2.5, "fair_prob": 0.02}}
        result = _find_total_fair_prob("Over", 2.0, outcomes)
        assert result is not None
        assert result <= 0.98

    def test_yes_alias_for_over(self):
        outcomes = {"Over": {"point": 2.5, "fair_prob": 0.55}, "Under": {"point": 2.5, "fair_prob": 0.45}}
        assert _find_total_fair_prob("yes", 2.5, outcomes) == 0.55

    def test_no_alias_for_under(self):
        outcomes = {"Over": {"point": 2.5, "fair_prob": 0.55}, "Under": {"point": 2.5, "fair_prob": 0.45}}
        assert _find_total_fair_prob("no", 2.5, outcomes) == 0.45


# ---------------------------------------------------------------------------
# 4. Draw market matching (h2h)
# ---------------------------------------------------------------------------

class TestDrawMatching:
    """Verify that draw questions route correctly in _find_fair_prob."""

    @pytest.fixture
    def soccer_outcomes(self):
        return {
            "Arsenal": {"fair_prob": 0.50},
            "Chelsea": {"fair_prob": 0.22},
            "Draw": {"fair_prob": 0.28},
        }

    def test_draw_yes(self, soccer_outcomes):
        result = _find_fair_prob("Yes", "Will Arsenal vs Chelsea end in a draw?", soccer_outcomes, "Arsenal", "Chelsea")
        assert result == pytest.approx(0.28)

    def test_draw_no(self, soccer_outcomes):
        result = _find_fair_prob("No", "Will Arsenal vs Chelsea end in a draw?", soccer_outcomes, "Arsenal", "Chelsea")
        assert result == pytest.approx(0.72)

    def test_draw_direct_outcome(self, soccer_outcomes):
        result = _find_fair_prob("Draw", "Arsenal vs Chelsea", soccer_outcomes, "Arsenal", "Chelsea")
        assert result == pytest.approx(0.28)

    def test_win_question_home(self, soccer_outcomes):
        result = _find_fair_prob("Yes", "Will Arsenal win?", soccer_outcomes, "Arsenal", "Chelsea")
        assert result == pytest.approx(0.50)

    def test_win_question_no(self, soccer_outcomes):
        result = _find_fair_prob("No", "Will Arsenal win?", soccer_outcomes, "Arsenal", "Chelsea")
        assert result == pytest.approx(0.50)

    def test_no_draw_in_esports(self):
        """Esports: no draw outcome, draw question should return None."""
        outcomes = {
            "Team A": {"fair_prob": 0.55},
            "Team B": {"fair_prob": 0.45},
        }
        result = _find_fair_prob("Yes", "Will Team A vs Team B end in a draw?", outcomes, "Team A", "Team B")
        assert result is None


# ---------------------------------------------------------------------------
# 5. OddsPapi _extract_from_market and _parse_fixture
# ---------------------------------------------------------------------------

class TestOddsPapiParsing:
    """Test OddsPapi market extraction returns correct 3-tuple."""

    def test_extract_3way(self):
        from polymarket_toolkit.oddspapi_client import OddsPapiClient
        client = OddsPapiClient("dummy")
        market = {
            "outcomes": {
                "1": {"players": {"p1": {"bookmakerOutcomeId": "home", "price": 1.80}}},
                "2": {"players": {"p2": {"bookmakerOutcomeId": "draw", "price": 3.50}}},
                "3": {"players": {"p3": {"bookmakerOutcomeId": "away", "price": 5.00}}},
            }
        }
        h, a, d = client._extract_from_market(market)
        assert h == 1.80
        assert a == 5.00
        assert d == 3.50

    def test_extract_2way_no_draw(self):
        from polymarket_toolkit.oddspapi_client import OddsPapiClient
        client = OddsPapiClient("dummy")
        market = {
            "outcomes": {
                "1": {"players": {"p1": {"bookmakerOutcomeId": "home", "price": 1.50}}},
                "2": {"players": {"p2": {"bookmakerOutcomeId": "away", "price": 2.60}}},
            }
        }
        h, a, d = client._extract_from_market(market)
        assert h == 1.50
        assert a == 2.60
        assert d is None

    def test_extract_empty_market(self):
        from polymarket_toolkit.oddspapi_client import OddsPapiClient
        client = OddsPapiClient("dummy")
        h, a, d = client._extract_from_market({})
        assert h is None and a is None and d is None

    def test_parse_fixture_3way_includes_draw(self):
        from polymarket_toolkit.oddspapi_client import OddsPapiClient
        client = OddsPapiClient("dummy")
        client._fixture_name_cache["fix1"] = ("Home FC", "Away FC")
        fixture = {
            "fixtureId": "fix1",
            "sportId": 10,
            "startTime": "2026-03-08T18:00:00Z",
            "bookmakerOdds": {
                "pinnacle": {
                    "markets": {
                        "101": {
                            "outcomes": {
                                "1": {"players": {"p1": {"bookmakerOutcomeId": "home", "price": 1.80}}},
                                "2": {"players": {"p2": {"bookmakerOutcomeId": "draw", "price": 3.50}}},
                                "3": {"players": {"p3": {"bookmakerOutcomeId": "away", "price": 5.00}}},
                            }
                        }
                    }
                }
            },
        }
        result = client._parse_fixture(fixture, "101")
        assert result is not None
        assert "Draw" in result["outcomes"]
        total_fair = sum(d["fair_prob"] for d in result["outcomes"].values())
        assert abs(total_fair - 1.0) < 1e-9
        assert result["outcomes"]["Home FC"]["fair_prob"] < 0.60

    def test_parse_fixture_2way_esports(self):
        from polymarket_toolkit.oddspapi_client import OddsPapiClient
        client = OddsPapiClient("dummy")
        client._fixture_name_cache["fix2"] = ("Navi", "G2")
        fixture = {
            "fixtureId": "fix2",
            "sportId": 17,
            "startTime": "2026-03-08T15:00:00Z",
            "bookmakerOdds": {
                "pinnacle": {
                    "markets": {
                        "171": {
                            "outcomes": {
                                "1": {"players": {"p1": {"bookmakerOutcomeId": "home", "price": 1.50}}},
                                "2": {"players": {"p2": {"bookmakerOutcomeId": "away", "price": 2.60}}},
                            }
                        }
                    }
                }
            },
        }
        result = client._parse_fixture(fixture, "171")
        assert result is not None
        assert "Draw" not in result["outcomes"]
        assert len(result["outcomes"]) == 2
        total_fair = sum(d["fair_prob"] for d in result["outcomes"].values())
        assert abs(total_fair - 1.0) < 1e-9
