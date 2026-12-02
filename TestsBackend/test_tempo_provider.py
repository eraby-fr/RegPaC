import unittest
import sys
import os
from datetime import date, datetime, timedelta
from unittest.mock import patch, MagicMock
from zoneinfo import ZoneInfo

current_directory = os.path.dirname(os.path.abspath(__file__))
backend_path = os.path.join(current_directory, "../Backend")
sys.path.insert(0, backend_path)

from Backend.tempo_provider import TempoProvider, DayPrice, DayStatus, PARIS

# The payloads below are about 2026-01-06 : run the provider on that day.
NOON_JAN_6 = datetime(2026, 1, 6, 12, 0, tzinfo=PARIS)


class FakeClock:
    """Injected time : tests move it instead of sleeping."""

    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class TempoProviderTestCase(unittest.TestCase):
    """Test suite for TempoProvider class"""

    def setUp(self):
        """Set up test fixtures"""
        self.provider = TempoProvider(clock=FakeClock(NOON_JAN_6))

    def test_map_code_to_price_low(self):
        """Test mapping codeJour 1 to LOW price"""
        result = self.provider._map_code_to_price(1)
        self.assertEqual(result, DayPrice.LOW)

    def test_map_code_to_price_normal(self):
        """Test mapping codeJour 2 to NORMAL price"""
        result = self.provider._map_code_to_price(2)
        self.assertEqual(result, DayPrice.NORMAL)

    def test_map_code_to_price_high(self):
        """Test mapping codeJour 3 to HIGH price"""
        result = self.provider._map_code_to_price(3)
        self.assertEqual(result, DayPrice.HIGH)

    def test_map_code_to_price_unknown(self):
        """Test mapping codeJour 0 or invalid to UNKNOWN price"""
        self.assertEqual(self.provider._map_code_to_price(0), DayPrice.UNKNOWN)
        self.assertEqual(self.provider._map_code_to_price(4), DayPrice.UNKNOWN)
        self.assertEqual(self.provider._map_code_to_price(-1), DayPrice.UNKNOWN)

    @patch('Backend.tempo_provider.requests.get')
    def test_fetch_tempo_day_success(self, mock_get):
        """Test successful API call to fetch Tempo day data"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "dateJour": "2026-01-06",
            "codeJour": 3,
            "periode": "2025-2026",
            "libCouleur": "Rouge"
        }
        mock_get.return_value = mock_response

        result = self.provider._fetch_tempo_day("today")

        self.assertIsNotNone(result)
        self.assertEqual(result["codeJour"], 3)
        self.assertEqual(result["libCouleur"], "Rouge")
        mock_get.assert_called_once_with(
            "https://www.api-couleur-tempo.fr/api/jourTempo/today",
            timeout=10
        )

    @patch('Backend.tempo_provider.requests.get')
    def test_fetch_tempo_day_http_error(self, mock_get):
        """Test handling of HTTP error during API call"""
        mock_get.side_effect = Exception("Connection error")

        result = self.provider._fetch_tempo_day("today")

        self.assertIsNone(result)

    @patch('Backend.tempo_provider.requests.get')
    def test_fetch_tempo_day_json_error(self, mock_get):
        """Test handling of JSON parsing error"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.side_effect = ValueError("Invalid JSON")
        mock_get.return_value = mock_response

        result = self.provider._fetch_tempo_day("today")

        self.assertIsNone(result)

    @patch('Backend.tempo_provider.requests.get')
    def test_update_success(self, mock_get):
        """Test successful update of both today and tomorrow data"""
        today_response = MagicMock()
        today_response.status_code = 200
        today_response.json.return_value = {
            "dateJour": "2026-01-06",
            "codeJour": 3,
            "periode": "2025-2026",
            "libCouleur": "Rouge"
        }

        tomorrow_response = MagicMock()
        tomorrow_response.status_code = 200
        tomorrow_response.json.return_value = {
            "dateJour": "2026-01-07",
            "codeJour": 1,
            "periode": "2025-2026",
            "libCouleur": "Bleu"
        }

        mock_get.side_effect = [today_response, tomorrow_response]

        self.provider.update()

        self.assertEqual(self.provider.get_today_price(), DayPrice.HIGH)
        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.LOW)
        self.assertIsNotNone(self.provider.get_today_data())
        self.assertIsNotNone(self.provider.get_tomorrow_data())
        self.assertEqual(mock_get.call_count, 2)

    @patch('Backend.tempo_provider.requests.get')
    def test_update_today_failure(self, mock_get):
        """Test update when today's API call fails"""
        mock_get.side_effect = Exception("Connection error")

        self.provider.update()

        self.assertEqual(self.provider.get_today_price(), DayPrice.UNKNOWN)
        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.UNKNOWN)

    @patch('Backend.tempo_provider.requests.get')
    def test_update_tomorrow_failure(self, mock_get):
        """Test update when only tomorrow's API call fails"""
        today_response = MagicMock()
        today_response.status_code = 200
        today_response.json.return_value = {
            "dateJour": "2026-01-06",
            "codeJour": 2,
            "periode": "2025-2026",
            "libCouleur": "Blanc"
        }

        mock_get.side_effect = [today_response, Exception("Connection error")]

        self.provider.update()

        self.assertEqual(self.provider.get_today_price(), DayPrice.NORMAL)
        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.UNKNOWN)

    def test_initial_state(self):
        """Test that provider initializes with UNKNOWN prices"""
        provider = TempoProvider(clock=FakeClock(NOON_JAN_6))
        self.assertEqual(provider.get_today_price(), DayPrice.UNKNOWN)
        self.assertEqual(provider.get_tomorrow_price(), DayPrice.UNKNOWN)
        self.assertIsNone(provider.get_today_data())
        self.assertIsNone(provider.get_tomorrow_data())

    @patch('Backend.tempo_provider.requests.get')
    def test_all_price_levels(self, mock_get):
        """Test all three price levels can be properly fetched and stored"""
        # Test Blue (Low)
        blue_response = MagicMock()
        blue_response.status_code = 200
        blue_response.json.return_value = {"codeJour": 1, "libCouleur": "Bleu"}

        white_response = MagicMock()
        white_response.status_code = 200
        white_response.json.return_value = {"codeJour": 2, "libCouleur": "Blanc"}

        mock_get.side_effect = [blue_response, white_response]

        self.provider.update()
        self.assertEqual(self.provider.get_today_price(), DayPrice.LOW)
        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.NORMAL)

    @patch('Backend.tempo_provider.requests.get')
    def test_consecutive_updates(self, mock_get):
        """Test that consecutive updates properly overwrite previous data"""
        # First update
        first_today = MagicMock()
        first_today.status_code = 200
        first_today.json.return_value = {"codeJour": 1, "libCouleur": "Bleu"}

        first_tomorrow = MagicMock()
        first_tomorrow.status_code = 200
        first_tomorrow.json.return_value = {"codeJour": 2, "libCouleur": "Blanc"}

        # Second update
        second_today = MagicMock()
        second_today.status_code = 200
        second_today.json.return_value = {"codeJour": 3, "libCouleur": "Rouge"}

        second_tomorrow = MagicMock()
        second_tomorrow.status_code = 200
        second_tomorrow.json.return_value = {"codeJour": 1, "libCouleur": "Bleu"}

        mock_get.side_effect = [first_today, first_tomorrow, second_today, second_tomorrow]

        # First update
        self.provider.update()
        self.assertEqual(self.provider.get_today_price(), DayPrice.LOW)
        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.NORMAL)

        # Second update
        self.provider.update()
        self.assertEqual(self.provider.get_today_price(), DayPrice.HIGH)
        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.LOW)


class TempoStatusTestCase(unittest.TestCase):
    """Status and freshness reporting : an UNKNOWN colour must say why."""

    def setUp(self):
        self.clock = FakeClock(NOON_JAN_6)
        self.provider = TempoProvider(clock=self.clock)

    @staticmethod
    def _response(code_day):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"codeJour": code_day}
        return response

    def test_status_never_fetched_before_any_update(self):
        self.assertEqual(self.provider.get_today_status(), DayStatus.NEVER_FETCHED)
        self.assertEqual(self.provider.get_tomorrow_status(), DayStatus.NEVER_FETCHED)
        self.assertIsNone(self.provider.get_last_success())
        self.assertTrue(self.provider.is_stale())

    @patch('Backend.tempo_provider.requests.get')
    def test_status_ok_when_published(self, mock_get):
        mock_get.side_effect = [self._response(3), self._response(1)]

        self.provider.update()

        self.assertEqual(self.provider.get_today_status(), DayStatus.OK)
        self.assertEqual(self.provider.get_tomorrow_status(), DayStatus.OK)
        self.assertIsNotNone(self.provider.get_last_success())
        self.assertFalse(self.provider.is_stale())

    @patch('Backend.tempo_provider.requests.get')
    def test_code_zero_reported_as_not_published(self, mock_get):
        """codeJour 0 is EDF not having published yet, not a failure."""
        mock_get.side_effect = [self._response(1), self._response(0)]

        self.provider.update()

        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.UNKNOWN)
        self.assertEqual(self.provider.get_tomorrow_status(), DayStatus.NOT_PUBLISHED)
        # Reaching the API at all still counts as a successful refresh.
        self.assertIsNotNone(self.provider.get_last_success())

    @patch('Backend.tempo_provider.requests.get')
    def test_network_failure_reported_as_fetch_error(self, mock_get):
        mock_get.side_effect = Exception("Connection error")

        self.provider.update()

        self.assertEqual(self.provider.get_today_status(), DayStatus.FETCH_ERROR)
        self.assertEqual(self.provider.get_tomorrow_status(), DayStatus.FETCH_ERROR)
        self.assertIsNone(self.provider.get_last_success())

    @patch('Backend.tempo_provider.requests.get')
    def test_unexpected_code_reported_as_fetch_error(self, mock_get):
        mock_get.side_effect = [self._response(42), self._response(1)]

        self.provider.update()

        self.assertEqual(self.provider.get_today_price(), DayPrice.UNKNOWN)
        self.assertEqual(self.provider.get_today_status(), DayStatus.FETCH_ERROR)

    @patch('Backend.tempo_provider.requests.get')
    def test_non_dict_payload_does_not_raise(self, mock_get):
        """A JSON list used to crash update() on .get and kill the refresh loop."""
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = [{"codeJour": 1}]
        mock_get.return_value = response

        self.provider.update()

        self.assertEqual(self.provider.get_today_status(), DayStatus.FETCH_ERROR)
        self.assertEqual(self.provider.get_today_price(), DayPrice.UNKNOWN)

    @patch('Backend.tempo_provider.requests.get')
    def test_stale_api_keeps_colour_of_the_day(self, mock_get):
        """Stale only flags the API : the colour of the day is still valid."""
        provider = TempoProvider(stale_after_s=60, clock=self.clock)
        mock_get.side_effect = [self._response(3), self._response(3)]
        provider.update()
        self.assertEqual(provider.get_today_price(), DayPrice.HIGH)

        self.clock.now += timedelta(seconds=600)

        self.assertTrue(provider.is_stale())
        self.assertEqual(provider.get_today_status(), DayStatus.OK)
        self.assertEqual(provider.get_today_price(), DayPrice.HIGH)


class TempoDayBoundaryTestCase(unittest.TestCase):
    """A Tempo day runs 06:00 -> 06:00, not midnight to midnight."""

    def setUp(self):
        self.provider = TempoProvider()
        self.provider._colors = {date(2026, 1, 6): DayPrice.HIGH, date(2026, 1, 7): DayPrice.LOW}

    def test_upcoming_day_before_6am_is_api_today(self):
        """At 03:00 the red day about to start at 06:00 is the API's today."""
        now = datetime(2026, 1, 6, 3, 0)
        self.assertEqual(self.provider.get_price_for_upcoming_tempo_day(now), DayPrice.HIGH)

    def test_upcoming_day_after_6am_is_api_tomorrow(self):
        now = datetime(2026, 1, 6, 23, 0)
        self.assertEqual(self.provider.get_price_for_upcoming_tempo_day(now), DayPrice.LOW)

    def test_upcoming_day_at_6am_sharp_is_api_tomorrow(self):
        now = datetime(2026, 1, 6, 6, 0)
        self.assertEqual(self.provider.get_price_for_upcoming_tempo_day(now), DayPrice.LOW)

    def test_current_day_before_6am_is_unknown_if_yesterday_never_fetched(self):
        """Before 06:00 the day being billed started yesterday at 06:00."""
        now = datetime(2026, 1, 6, 3, 0)
        self.assertEqual(self.provider.get_price_for_current_tempo_day(now), DayPrice.UNKNOWN)

    def test_current_day_before_6am_is_yesterdays_colour(self):
        self.provider._colors[date(2026, 1, 5)] = DayPrice.NORMAL
        now = datetime(2026, 1, 6, 5, 59)
        self.assertEqual(self.provider.get_price_for_current_tempo_day(now), DayPrice.NORMAL)

    def test_current_day_after_6am_is_api_today(self):
        now = datetime(2026, 1, 6, 14, 0)
        self.assertEqual(self.provider.get_price_for_current_tempo_day(now), DayPrice.HIGH)


class TempoOutageTestCase(unittest.TestCase):
    """While the API is down, a fetched colour holds until 06:00 the next morning."""

    def setUp(self):
        self.clock = FakeClock(datetime(2026, 1, 6, 7, 0, tzinfo=PARIS))
        self.provider = TempoProvider(clock=self.clock)

    @staticmethod
    def _response(day, code_day):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"dateJour": day, "codeJour": code_day}
        return response

    def _update(self, mock_get, *responses):
        mock_get.side_effect = list(responses)
        self.provider.update()

    def _update_failing(self, mock_get):
        mock_get.side_effect = Exception("Connection error")
        self.provider.update()

    @patch('Backend.tempo_provider.requests.get')
    def test_failure_before_6am_next_day_keeps_colour(self, mock_get):
        self._update(mock_get, self._response("2026-01-06", 3), self._response("2026-01-07", 0))

        for now in (datetime(2026, 1, 6, 12, 0), datetime(2026, 1, 6, 23, 30),
                    datetime(2026, 1, 7, 0, 30), datetime(2026, 1, 7, 5, 59)):
            self.clock.now = now.replace(tzinfo=PARIS)
            self._update_failing(mock_get)
            self.assertEqual(self.provider.get_price_for_current_tempo_day(), DayPrice.HIGH, now)
        # Today's colour fetched successfully is still reported as such.
        self.clock.now = datetime(2026, 1, 6, 20, 0, tzinfo=PARIS)
        self.assertEqual(self.provider.get_today_price(), DayPrice.HIGH)
        self.assertEqual(self.provider.get_today_status(), DayStatus.OK)

    @patch('Backend.tempo_provider.requests.get')
    def test_junk_answer_does_not_overwrite_known_colour(self, mock_get):
        self._update(mock_get, self._response("2026-01-06", 3), self._response("2026-01-07", 1))
        self._update(mock_get, self._response("2026-01-06", 42), self._response("2026-01-07", 0))

        self.assertEqual(self.provider.get_today_price(), DayPrice.HIGH)
        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.LOW)

    @patch('Backend.tempo_provider.requests.get')
    def test_failure_after_6am_next_day_is_unknown(self, mock_get):
        self._update(mock_get, self._response("2026-01-06", 3), self._response("2026-01-07", 0))

        self.clock.now = datetime(2026, 1, 7, 6, 0, tzinfo=PARIS)
        self._update_failing(mock_get)

        self.assertEqual(self.provider.get_price_for_current_tempo_day(), DayPrice.UNKNOWN)
        self.assertEqual(self.provider.get_today_status(), DayStatus.FETCH_ERROR)

    def test_colour_expires_at_6am_without_any_refresh(self):
        self.provider._colors = {date(2026, 1, 6): DayPrice.HIGH}
        self.assertEqual(self.provider.get_price_for_current_tempo_day(datetime(2026, 1, 7, 5, 59)),
                         DayPrice.HIGH)
        self.assertEqual(self.provider.get_price_for_current_tempo_day(datetime(2026, 1, 7, 6, 0)),
                         DayPrice.UNKNOWN)

    @patch('Backend.tempo_provider.requests.get')
    def test_tomorrow_fetched_yesterday_covers_an_outage_today(self, mock_get):
        self._update(mock_get, self._response("2026-01-06", 1), self._response("2026-01-07", 3))

        self.clock.now = datetime(2026, 1, 7, 10, 0, tzinfo=PARIS)
        self._update_failing(mock_get)

        self.assertEqual(self.provider.get_price_for_current_tempo_day(), DayPrice.HIGH)

    @patch('Backend.tempo_provider.requests.get')
    def test_never_retrieved_is_unknown(self, mock_get):
        self.assertEqual(self.provider.get_price_for_current_tempo_day(), DayPrice.UNKNOWN)
        self.assertEqual(self.provider.get_today_status(), DayStatus.NEVER_FETCHED)

        self._update_failing(mock_get)

        self.assertEqual(self.provider.get_price_for_current_tempo_day(), DayPrice.UNKNOWN)
        self.assertEqual(self.provider.get_price_for_upcoming_tempo_day(), DayPrice.UNKNOWN)
        self.assertEqual(self.provider.get_today_status(), DayStatus.FETCH_ERROR)
        self.assertEqual(self.provider.get_tomorrow_status(), DayStatus.FETCH_ERROR)

    @patch('Backend.tempo_provider.requests.get')
    def test_retries_sooner_during_outage_and_recovers(self, mock_get):
        nominal = 10800
        self._update_failing(mock_get)
        self.assertEqual(self.provider.next_update_delay(nominal), TempoProvider.RETRY_AFTER_FAILURE_S)

        self.clock.now += timedelta(seconds=TempoProvider.RETRY_AFTER_FAILURE_S)
        self._update_failing(mock_get)
        self.assertEqual(self.provider.next_update_delay(nominal), TempoProvider.RETRY_AFTER_FAILURE_S)
        self.assertEqual(self.provider.get_price_for_current_tempo_day(), DayPrice.UNKNOWN)

        # The server is back : the colour is picked up and the nominal pace resumes.
        self.clock.now += timedelta(seconds=TempoProvider.RETRY_AFTER_FAILURE_S)
        self._update(mock_get, self._response("2026-01-06", 3), self._response("2026-01-07", 2))
        self.assertEqual(self.provider.get_price_for_current_tempo_day(), DayPrice.HIGH)
        self.assertEqual(self.provider.get_tomorrow_price(), DayPrice.NORMAL)
        self.assertEqual(self.provider.get_today_status(), DayStatus.OK)
        self.assertEqual(self.provider.get_last_success(), self.clock.now)
        self.assertEqual(self.provider.next_update_delay(nominal), nominal)

    @patch('Backend.tempo_provider.requests.get')
    def test_partial_failure_also_retries(self, mock_get):
        self._update(mock_get, self._response("2026-01-06", 1), Exception("timeout"))
        self.assertEqual(self.provider.next_update_delay(10800), TempoProvider.RETRY_AFTER_FAILURE_S)

    @patch('Backend.tempo_provider.requests.get')
    def test_bad_payload_retries_but_not_published_does_not(self, mock_get):
        self._update(mock_get, self._response("2026-01-06", 42), self._response("2026-01-07", 1))
        self.assertEqual(self.provider.next_update_delay(10800), TempoProvider.RETRY_AFTER_FAILURE_S)

        self._update(mock_get, self._response("2026-01-06", 1), self._response("2026-01-07", 0))
        self.assertEqual(self.provider.next_update_delay(10800), 10800)

    def test_tempo_day_follows_paris_time_whatever_the_host_timezone(self):
        self.provider._colors = {date(2026, 1, 5): DayPrice.LOW, date(2026, 1, 6): DayPrice.HIGH}
        # 05:30 UTC is 06:30 in Paris in winter : the red day has started.
        utc = datetime(2026, 1, 6, 5, 30, tzinfo=ZoneInfo("UTC"))
        self.assertEqual(self.provider.get_price_for_current_tempo_day(utc), DayPrice.HIGH)
        # 04:30 UTC is 05:30 in Paris : still the previous Tempo day.
        self.assertEqual(self.provider.get_price_for_current_tempo_day(utc - timedelta(hours=1)), DayPrice.LOW)


if __name__ == '__main__':
    unittest.main()
