import os
import sys
import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, patch

current_directory = os.path.dirname(os.path.abspath(__file__))
backend_path = os.path.join(current_directory, "../Backend")
sys.path.insert(0, backend_path)

import requests

import Backend.main as main
# main.py imports `from history import ...` : use that module, not
# Backend.history, wherever the identity of HistoryError matters.
import history as backend_history
from Backend.history import (PARIS, HistoryError, HistoryService, InfluxClient, bucketize,
                             heating_intervals, tempo_day_bounds, tempo_day_of, tempo_segments)


def epoch(*args) -> int:
    """Epoch seconds of a Europe/Paris wall-clock time."""
    return int(datetime(*args, tzinfo=PARIS).timestamp())


def series(*rows):
    return [{"name": "m", "columns": ["time", "v"], "values": [list(r) for r in rows]}]


class FakeInflux:
    """Answers each statement from a list of (substring, series) rules."""

    def __init__(self, rules):
        self.rules = rules
        self.calls = 0

    def query(self, statements):
        self.calls += 1
        answers = []
        for statement in statements:
            answer = []
            for needle, result in self.rules:
                if needle in statement:
                    answer = result
                    break
            answers.append(answer)
        return answers


class TestHeatingIntervals(unittest.TestCase):
    def test_on_before_window_starts_at_window_start(self):
        intervals = heating_intervals((50, 100), [(150, 100), (200, 0)], start=100, end=400)
        self.assertEqual(intervals, [(100, 200)])

    def test_off_before_window(self):
        intervals = heating_intervals((50, 0), [(150, 100), (200, 0), (300, 100)], start=100, end=400)
        self.assertEqual(intervals, [(150, 200), (300, 400)])

    def test_no_seed_no_sample(self):
        self.assertEqual(heating_intervals(None, [], 100, 400), [])

    def test_hourly_repeats_do_not_split_an_interval(self):
        samples = [(110, 100), (170, 100), (230, 100), (290, 0)]
        self.assertEqual(heating_intervals(None, samples, 100, 400), [(110, 290)])

    def test_still_on_at_end(self):
        self.assertEqual(heating_intervals((90, 100), [], 100, 400), [(100, 400)])


class TestBucketize(unittest.TestCase):
    def test_seed_fills_first_buckets_then_points_take_over(self):
        values = bucketize((90, 19.0), [(300, 20.0)], start=100, end=500, step=100)
        self.assertEqual(values, [19.0, 19.0, 20.0, 20.0])

    def test_value_not_carried_beyond_max_age(self):
        step = 3600
        values = bucketize(None, [(0, 20.0)], start=0, end=5 * step, step=step)
        self.assertEqual(values, [20.0, 20.0, 20.0, 20.0, None])

    def test_nothing_known(self):
        self.assertEqual(bucketize(None, [], 0, 300, 100), [None, None, None])


class TestTempoDays(unittest.TestCase):
    def test_before_six_belongs_to_previous_day(self):
        self.assertEqual(tempo_day_of(epoch(2026, 11, 30, 5, 59)), date(2026, 11, 29))
        self.assertEqual(tempo_day_of(epoch(2026, 11, 30, 6, 0)), date(2026, 11, 30))

    def test_bounds_are_six_to_six(self):
        start, end = tempo_day_bounds(date(2026, 11, 29))
        self.assertEqual(start, epoch(2026, 11, 29, 6))
        self.assertEqual(end, epoch(2026, 11, 30, 6))

    def test_dst_day_is_23_hours(self):
        start, end = tempo_day_bounds(date(2026, 3, 28))  # clocks go forward on the 29th at 02:00
        self.assertEqual(end - start, 23 * 3600)

    def test_segments_are_cut_at_six_and_clipped_to_window(self):
        colors = {date(2026, 11, 29): "LOW", date(2026, 11, 30): "HIGH"}
        segments = tempo_segments(epoch(2026, 11, 29, 16), epoch(2026, 11, 30, 16), colors)
        self.assertEqual(segments, [
            (epoch(2026, 11, 29, 16), epoch(2026, 11, 30, 6), "LOW"),
            (epoch(2026, 11, 30, 6), epoch(2026, 11, 30, 16), "HIGH"),
        ])

    def test_missing_colour_is_unknown(self):
        segments = tempo_segments(epoch(2026, 11, 30, 7), epoch(2026, 11, 30, 8), {})
        self.assertEqual(segments[0][2], "UNKNOWN")


class TestHistoryService(unittest.TestCase):
    NOW = epoch(2026, 11, 30, 16, 0)

    def make_service(self, rules, tempo_answer=None):
        influx = FakeInflux(rules)
        service = HistoryService({"rooms": {"Salon": "Salon", "Chambre Victor": "Victor"}},
                                 influx=influx, now=lambda: self.NOW)
        fetch = patch.object(HistoryService, "_fetch_tempo_colors", return_value=tempo_answer or {})
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)
        return service, influx

    def test_average_skips_rooms_without_value(self):
        last_bucket = self.NOW - 300
        service, _ = self.make_service([
            ('FROM "Salon" WHERE time >= ' + str(self.NOW - 86400), series((last_bucket, 21.0))),
            ('FROM "Victor"', []),
        ])
        result = service.get("24h")
        last = result["points"][-1]
        self.assertEqual(last["rooms"], {"Salon": 21.0})
        self.assertEqual(last["avg"], 21.0)
        self.assertIsNone(result["points"][0]["avg"])
        self.assertEqual(result["step_s"], 300)
        self.assertEqual(len(result["points"]), 288)

    def test_average_of_two_rooms(self):
        bucket = self.NOW - 300
        service, _ = self.make_service([
            ('mean("temperature") FROM "Salon"', series((bucket, 21.0))),
            ('mean("temperature") FROM "Victor"', series((bucket, 19.5))),
        ])
        self.assertEqual(service.get("24h")["points"][-1]["avg"], 20.25)

    def test_heating_seeded_from_before_window(self):
        start = self.NOW - 86400
        service, _ = self.make_service([
            ('last("value") FROM "Heater"', series((start - 600, 100))),
            ('"value" FROM "Heater"', series((start + 3600, 0))),
        ])
        heating = service.get("24h")["heating"]
        self.assertEqual(heating, [{"start": datetime.fromtimestamp(start, PARIS).isoformat(),
                                    "end": datetime.fromtimestamp(start + 3600, PARIS).isoformat()}])

    def test_tempo_from_api_then_log_fallback(self):
        service, _ = self.make_service(
            [('FROM "Regpac_Tempo"', series((epoch(2026, 11, 30, 7), "HIGH")))],
            tempo_answer={date(2026, 11, 29): "LOW"})
        tempo = service.get("24h")["tempo"]
        self.assertEqual([t["color"] for t in tempo], ["LOW", "HIGH"])
        self.assertTrue(tempo[1]["start"].startswith("2026-11-30T06:00:00"))

    def test_tempo_api_failure_is_not_retried_at_each_refresh(self):
        service, _ = self.make_service([])
        self.fetch.return_value = None
        service.get("24h")
        service.get("6h")
        self.assertEqual(self.fetch.call_count, 1)

    def test_published_colours_are_cached(self):
        service, _ = self.make_service([], tempo_answer={date(2026, 11, 29): "LOW", date(2026, 11, 30): "HIGH"})
        service.get("24h")
        service.get("6h")
        self.assertEqual(self.fetch.call_count, 1)

    def test_answer_cached_for_a_minute(self):
        service, influx = self.make_service([])
        service.get("24h")
        service.get("24h")
        self.assertEqual(influx.calls, 1)

    def test_two_days_range(self):
        bucket = self.NOW - 600
        service, _ = self.make_service([
            ('mean("temperature") FROM "Salon" WHERE time >= ' + str(self.NOW - 2 * 86400), series((bucket, 21.0))),
        ])
        result = service.get("48h")
        self.assertEqual(result["range"], "48h")
        self.assertEqual(result["step_s"], 600)
        self.assertEqual(len(result["points"]), 288)
        self.assertEqual(result["points"][-1]["avg"], 21.0)
        self.assertEqual(result["start"], datetime.fromtimestamp(self.NOW - 2 * 86400, PARIS).isoformat())
        # 2026-11-28 16:00 -> 2026-11-30 16:00 spans three Tempo days.
        self.assertEqual(len(result["tempo"]), 3)

    def test_ranges_are_cached_separately(self):
        service, influx = self.make_service([])
        service.get("24h")
        service.get("48h")
        self.assertEqual(influx.calls, 2)

    def test_invalid_range(self):
        service, _ = self.make_service([])
        with self.assertRaises(ValueError):
            service.get("1y")


class TestInfluxClient(unittest.TestCase):
    @patch("requests.get")
    def test_series_returned_per_statement(self, mock_get):
        mock_get.return_value.json.return_value = {"results": [
            {"statement_id": 0, "series": series((1, 2.0))},
            {"statement_id": 1},
        ]}
        result = InfluxClient("http://influx:8086/", "telegraph").query(["A", "B"])
        self.assertEqual(result, [series((1, 2.0)), []])
        self.assertEqual(mock_get.call_args.kwargs["params"]["q"], "A;B")
        self.assertEqual(mock_get.call_args.args[0], "http://influx:8086/query")

    @patch("requests.get", side_effect=requests.exceptions.ConnectionError("refused"))
    def test_unreachable(self, _):
        with self.assertRaises(HistoryError):
            InfluxClient("http://influx:8086", "telegraph").query(["A"])

    @patch("requests.get")
    def test_statement_error(self, mock_get):
        mock_get.return_value.json.return_value = {"results": [{"statement_id": 0, "error": "bad query"}]}
        with self.assertRaises(HistoryError):
            InfluxClient("http://influx:8086", "telegraph").query(["A"])


class TestHistoryEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = main.app.test_client()
        self.saved = main.history_service
        self.addCleanup(setattr, main, "history_service", self.saved)
        main.history_service = MagicMock()

    def test_ok_default_range(self):
        main.history_service.get.return_value = {"range": "24h"}
        response = self.client.get("/history")
        self.assertEqual(response.status_code, 200)
        main.history_service.get.assert_called_once_with("24h")

    def test_invalid_range_is_400(self):
        main.history_service.get.side_effect = ValueError("range must be one of 6h, 24h, 7d, 30d")
        self.assertEqual(self.client.get("/history?range=1y").status_code, 400)

    def test_influx_down_is_502(self):
        main.history_service.get.side_effect = backend_history.HistoryError("InfluxDB unreachable")
        response = self.client.get("/history?range=6h")
        self.assertEqual(response.status_code, 502)
        self.assertIn("InfluxDB unreachable", response.get_json()["error"])

    def test_not_configured_is_503(self):
        main.history_service = None
        self.assertEqual(self.client.get("/history").status_code, 503)


if __name__ == "__main__":
    unittest.main()
