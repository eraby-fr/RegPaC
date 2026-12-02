import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import mock_open, patch

current_directory = os.path.dirname(os.path.abspath(__file__))
backend_path = os.path.join(current_directory, "../Backend")
sys.path.insert(0, backend_path)

import Backend.main as main
from Backend.main import app, init_app
from Backend.temperature import Measure
from Backend.localsql import log_vacation_if_change, reset_previous_state
from Backend.history import HistoryService, vacation_periods
from Backend.vacation import Vacation, parse_datetime, validate_offset

# main.py imports `from tempo_provider import ...` : use that module's enums.
import tempo_provider as backend_tempo_provider

DayPrice = backend_tempo_provider.DayPrice
DayStatus = backend_tempo_provider.DayStatus

# 15:00 is full cost (eco) in the config below.
NOW = datetime(2026, 12, 2, 15, 0)


def local(dt: datetime) -> datetime:
    return dt.astimezone()


def make_config(vacation_section=None):
    config = {
        "set_temperature": {"off_peak_cost": 19.5, "full_cost": 18.0},
        "off_peak": [{"start": "00:30", "end": "07:30"}, {"start": "12:30", "end": "14:00"}],
        "tempo": {"temperature_reduction_high_cost": -2.0, "temperature_increase_prior_to_high_cost": 2.0},
        "app": {"pooling_frequency": 60, "pooling_provider_frequency": 10800},
    }
    if vacation_section is not None:
        config["vacation"] = vacation_section
    return config


def active_section(end: datetime, offset=-4.0, min_setpoint=12.0):
    return {"active": True, "offset": offset, "end": local(end).isoformat(),
            "started_at": local(NOW - timedelta(days=3)).isoformat(), "min_setpoint": min_setpoint}


def force_tempo(today: DayPrice, tomorrow: DayPrice = None):
    provider = main.tempo_provider
    provider._today_price = today
    provider._tomorrow_price = tomorrow or DayPrice.NORMAL
    provider._today_status = DayStatus.OK
    provider._tomorrow_status = DayStatus.OK
    provider._last_success = datetime.now()


class TestValidation(unittest.TestCase):
    def test_offset_range_and_step(self):
        self.assertEqual(validate_offset(-4), -4.0)
        self.assertEqual(validate_offset("-0.5"), -0.5)
        self.assertEqual(validate_offset(-10), -10.0)
        for bad in (0, -0.4, -10.5, 2, -4.3, "abc", None, True):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_offset(bad)

    def test_parse_datetime(self):
        utc = parse_datetime("2026-12-09T17:00:00Z")
        self.assertIsNotNone(utc.tzinfo)
        self.assertEqual(utc, datetime(2026, 12, 9, 17, 0, tzinfo=timezone.utc))
        naive = parse_datetime("2026-12-09T18:00")
        self.assertEqual(naive, local(datetime(2026, 12, 9, 18, 0)))
        for bad in ("", None, "tomorrow", 12):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_datetime(bad)


class TestVacationModel(unittest.TestCase):
    def test_inactive_leaves_setpoint(self):
        self.assertEqual(Vacation().apply(19.5), 19.5)

    def test_offset_applied(self):
        vacation = Vacation()
        vacation.activate(-4, "2026-12-09T18:00", NOW)
        self.assertEqual(vacation.apply(19.5), 15.5)
        self.assertEqual(vacation.apply(18.0), 14.0)

    def test_floor_clamp(self):
        vacation = Vacation(min_setpoint=12.0)
        vacation.activate(-6, "2026-12-09T18:00", NOW)
        self.assertEqual(vacation.apply(16.0), 12.0)

    def test_setpoint_already_below_floor_is_not_raised(self):
        vacation = Vacation(min_setpoint=12.0)
        vacation.activate(-4, "2026-12-09T18:00", NOW)
        self.assertEqual(vacation.apply(11.0), 11.0)

    def test_end_must_be_in_future(self):
        vacation = Vacation()
        with self.assertRaises(ValueError):
            vacation.activate(-4, local(NOW - timedelta(minutes=1)).isoformat(), NOW)
        self.assertFalse(vacation.active)

    def test_update_keeps_start(self):
        vacation = Vacation()
        vacation.activate(-4, "2026-12-09T18:00", NOW)
        started = vacation.started_at
        vacation.activate(-3, "2026-12-12T18:00", NOW + timedelta(days=1))
        self.assertEqual(vacation.started_at, started)
        self.assertEqual(vacation.offset, -3.0)

    def test_expiry(self):
        vacation = Vacation()
        vacation.activate(-4, local(NOW + timedelta(hours=1)).isoformat(), NOW)
        self.assertFalse(vacation.is_expired(NOW))
        self.assertTrue(vacation.is_expired(NOW + timedelta(hours=1)))

    def test_config_round_trip(self):
        vacation = Vacation(min_setpoint=10.0)
        vacation.activate(-2.5, "2026-12-09T18:00", NOW)
        restored = Vacation.from_config(json.loads(json.dumps(vacation.to_config())))
        self.assertEqual(restored, vacation)

    def test_broken_or_missing_config_is_inactive(self):
        self.assertFalse(Vacation.from_config(None).active)
        broken = Vacation.from_config({"active": True, "offset": 3, "end": "garbage"})
        self.assertFalse(broken.active)
        self.assertEqual(broken.offset, -4.0)

    def test_inactive_config_has_no_dates(self):
        vacation = Vacation()
        vacation.activate(-4, "2026-12-09T18:00", NOW)
        vacation.deactivate()
        self.assertEqual(vacation.to_config(), {"active": False, "offset": -4.0, "end": None,
                                                "started_at": None, "min_setpoint": 12.0})


@patch('Backend.main.get_now', return_value=NOW)
@patch('Backend.main.log_current_tempo_color')
@patch('Backend.main.log_vacation_if_change')
@patch('Backend.main.log_dbg_setpoint')
@patch('Backend.main.log_setpoint')
@patch('Backend.main.heat')
@patch('Backend.main.json.dump')
@patch('Backend.main.open', new_callable=mock_open)
class TestVacationInMain(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def start(self, vacation_section=None, temperatures=(Measure(15.0, "1", NOW), Measure(15.0, "2", NOW))):
        self.collect = patch('Backend.main.collect_temperatures', return_value=list(temperatures)).start()
        self.addCleanup(patch.stopall)
        with patch('Backend.main.load_config', return_value=make_config(vacation_section)):
            init_app()
        force_tempo(DayPrice.NORMAL)

    def saved_vacation(self, mock_dump):
        return mock_dump.call_args[0][0]["vacation"]

    def test_weighting_applies_offset(self, *_):
        self.start(active_section(NOW + timedelta(days=2)))
        self.assertEqual(main.weights_the_temp_setting(), 14.0)

    def test_weighting_without_vacation(self, *_):
        self.start()
        self.assertEqual(main.weights_the_temp_setting(), 18.0)

    def test_tempo_rule_then_floor(self, *_):
        self.start(active_section(NOW + timedelta(days=2), offset=-6))
        force_tempo(DayPrice.HIGH)
        # 18 - 2 (red day) - 6 = 10, clamped to the 12 °C floor.
        self.assertEqual(main.weights_the_temp_setting(), 12.0)

    def test_regulation_uses_lowered_setpoint(self, mock_open_, mock_dump, mock_heat, *_):
        # Average 14.5 above 14, coldest room 13 above 14 - 1.5 : no heating.
        # Without vacation (18 °C) both rules would heat.
        self.start(active_section(NOW + timedelta(days=2)), temperatures=(Measure(13.0, "1", NOW), Measure(16.0, "2", NOW)))
        main.periodic_tasks()
        mock_heat.assert_called_with(False)
        self.assertEqual(main.last_applied_setpoint, 14.0)

    def test_room_far_below_lowered_setpoint_heats(self, mock_open_, mock_dump, mock_heat, *_):
        self.start(active_section(NOW + timedelta(days=2)), temperatures=(Measure(12.4, "1", NOW), Measure(16.0, "2", NOW)))
        main.periodic_tasks()
        mock_heat.assert_called_with(True)

    def test_auto_deactivation_in_cycle(self, mock_open_, mock_dump, mock_heat, mock_set, mock_dbg,
                                        mock_log_vac, mock_tempo, mock_now):
        self.start(active_section(NOW + timedelta(hours=1)))
        self.assertTrue(main.vacation.active)
        mock_dump.reset_mock()
        mock_now.return_value = NOW + timedelta(hours=1)
        main.periodic_tasks()
        self.assertFalse(main.vacation.active)
        self.assertFalse(self.saved_vacation(mock_dump)["active"])
        mock_log_vac.assert_called_with(False, 0.0)
        mock_dbg.assert_called_with(18.0)

    def test_expired_at_startup_is_deactivated(self, mock_open_, mock_dump, *_):
        self.start(active_section(NOW - timedelta(hours=2)))
        self.assertFalse(main.vacation.active)
        self.assertFalse(self.saved_vacation(mock_dump)["active"])

    def test_active_restored_at_startup(self, mock_open_, mock_dump, *_):
        end = NOW + timedelta(days=2)
        self.start(active_section(end, offset=-3.5))
        self.assertTrue(main.vacation.active)
        self.assertEqual(main.vacation.offset, -3.5)
        self.assertEqual(main.vacation.end, local(end))
        mock_dump.assert_not_called()

    def test_get_inactive(self, *_):
        self.start()
        body = self.client.get('/vacation').get_json()
        self.assertFalse(body["active"])
        self.assertIsNone(body["end"])
        self.assertEqual(body["default_offset"], -4.0)
        self.assertEqual(body["effective"], {"off_peak_temp": 19.5, "full_cost_temp": 18.0})

    def test_post_activates_persists_and_regulates(self, mock_open_, mock_dump, mock_heat, *_):
        self.start()
        end = local(NOW + timedelta(days=7)).isoformat()
        response = self.client.post('/vacation', data=json.dumps({"offset": -4, "end": end}), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["active"])
        self.assertEqual(body["effective"], {"off_peak_temp": 15.5, "full_cost_temp": 14.0})
        self.assertEqual(body["applied_setpoint"], 14.0)
        saved = self.saved_vacation(mock_dump)
        self.assertTrue(saved["active"])
        self.assertEqual(saved["offset"], -4.0)
        self.assertEqual(parse_datetime(saved["end"]), parse_datetime(end))
        mock_heat.assert_called_once()

    def test_post_invalid_is_400(self, mock_open_, mock_dump, mock_heat, *_):
        self.start()
        future = local(NOW + timedelta(days=7)).isoformat()
        past = local(NOW - timedelta(days=1)).isoformat()
        for payload in ({"offset": -11, "end": future}, {"offset": -4.3, "end": future},
                        {"offset": 1, "end": future}, {"offset": -4, "end": past},
                        {"offset": -4, "end": "soon"}, {"offset": -4}, [1, 2]):
            with self.subTest(payload=payload):
                response = self.client.post('/vacation', data=json.dumps(payload), content_type='application/json')
                self.assertEqual(response.status_code, 400)
        response = self.client.post('/vacation', data='not json', content_type='text/plain')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(main.vacation.active)
        mock_dump.assert_not_called()
        mock_heat.assert_not_called()

    def test_delete_deactivates(self, mock_open_, mock_dump, mock_heat, *_):
        self.start(active_section(NOW + timedelta(days=2)))
        response = self.client.delete('/vacation')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["active"])
        self.assertFalse(self.saved_vacation(mock_dump)["active"])
        self.assertEqual(main.last_applied_setpoint, 18.0)


class TestLogVacation(unittest.TestCase):
    def setUp(self):
        reset_previous_state()

    @patch("builtins.open", new_callable=mock_open)
    @patch("os.makedirs")
    def test_logged_on_change_only(self, _, mock_file):
        log_vacation_if_change(False, -4.0)
        log_vacation_if_change(False, -4.0)
        log_vacation_if_change(True, -4.0)
        log_vacation_if_change(True, -4.0)
        log_vacation_if_change(True, -3.0)
        lines = [c[0][0] for c in mock_file().write.call_args_list]
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].endswith(" vacation active: 0 offset: 0.0\n"))
        self.assertTrue(lines[1].endswith(" vacation active: 1 offset: -4.0\n"))
        self.assertTrue(lines[2].endswith(" vacation active: 1 offset: -3.0\n"))


class TestVacationPeriods(unittest.TestCase):
    def test_on_before_window(self):
        self.assertEqual(vacation_periods((50, -4.0), [(200, 0.0)], 100, 400), [(100, 200, -4.0)])

    def test_off_before_window_and_still_on(self):
        self.assertEqual(vacation_periods((50, 0.0), [(150, -4.0)], 100, 400), [(150, 400, -4.0)])

    def test_offset_change_splits_and_repeats_are_ignored(self):
        periods = vacation_periods(None, [(150, -4.0), (180, -4.0), (200, -3.0), (300, 0.0), (350, 0.0)], 100, 400)
        self.assertEqual(periods, [(150, 200, -4.0), (200, 300, -3.0)])

    def test_nothing(self):
        self.assertEqual(vacation_periods(None, [], 100, 400), [])

    def test_history_returns_vacation(self):
        now = 1_764_000_000

        class Influx:
            def query(self, statements):
                answers = []
                for statement in statements:
                    if 'last("offset") FROM "Regpac_Vacation"' in statement:
                        answers.append([{"values": [[now - 30 * 86400, -4.0]]}])
                    elif '"Regpac_Vacation"' in statement:
                        answers.append([{"values": [[now - 3600, 0.0]]}])
                    else:
                        answers.append([])
                return answers

        service = HistoryService({"url": "http://x", "database": "d", "rooms": {}}, influx=Influx(), now=lambda: now)
        with patch.object(HistoryService, "_fetch_tempo_colors", return_value={}):
            result = service.get("24h")
        self.assertEqual(len(result["vacation"]), 1)
        self.assertEqual(result["vacation"][0]["start"], result["start"])
        self.assertEqual(result["vacation"][0]["offset"], -4.0)


if __name__ == '__main__':
    unittest.main()
