from flask import Flask, jsonify, request
from threading import Thread
import json
import time

from datetime import datetime

from temperature import collect_temperatures
from localsql import log_heatvalue_if_change, log_setpoint, log_dbg_setpoint, log_tempo_if_change, log_vacation_if_change
from heat import send_heat, get_heat_status
from tempo_provider import TempoProvider, DayPrice, PARIS
from history import HistoryService, HistoryError
from vacation import Vacation, DEFAULT_OFFSET, OFFSET_MIN, OFFSET_MAX, OFFSET_STEP
import logging
import sys

LOGGER = logging.getLogger(__name__)

app = Flask(__name__)

config: dict = {}

set_off_peak_temp: float = 0.0
set_full_cost_temp: float = 0.0

temperatures_sources = []
tempo_provider: TempoProvider = None
history_service: HistoryService = None
vacation: Vacation = Vacation()
# Setpoint applied by the last regulation cycle, Tempo and vacation included.
last_applied_setpoint: float = None

CONFIG_PATH = '/container/config/config.json'


def heat(on: bool):
    log_heatvalue_if_change(on)
    send_heat(config=config, enable=on)


def save_config():
    with open(CONFIG_PATH, 'w') as f:
        json.dump(config, f, indent=4)


def save_vacation():
    config['vacation'] = vacation.to_config()
    save_config()


def end_vacation_if_expired():
    """Back to the normal setpoints once the return date is reached."""
    if vacation.is_expired(get_now()):
        LOGGER.info(f'Vacation mode ended : return date {vacation.end.isoformat()} reached')
        vacation.deactivate()
        save_vacation()
    log_vacation_if_change(vacation.active, vacation.applied_offset)


def periodic_tasks():
    global temperatures_sources, last_applied_setpoint
    end_vacation_if_expired()
    temperatures_sources = collect_temperatures(config)
    setpoint_temperature = weights_the_temp_setting()
    last_applied_setpoint = setpoint_temperature
    log_dbg_setpoint(setpoint_temperature)
    log_current_tempo_color()
    regulate_heating(setpoint_temperature, temperatures_sources)


def log_current_tempo_color():
    """Record the colour being billed, for the history chart.

    UNKNOWN is logged as such, even though blue-day rules then apply, so that
    an outage shows in the logs ; the history chart ignores it.
    """
    log_tempo_if_change(tempo_provider.get_price_for_current_tempo_day(get_now()).name)


def tempo_rules_price(price: DayPrice) -> DayPrice:
    """Colour whose rules apply : a Tempo day of unknown colour is heated as a blue one."""
    if price == DayPrice.UNKNOWN:
        LOGGER.info('Tempo colour unknown : applying blue-day rules')
        return DayPrice.LOW
    return price


def is_in_off_peak(current_time_str: str) -> bool:
    current_time = datetime.strptime(current_time_str, '%H:%M').time()
    for period in config['off_peak']:
        start = datetime.strptime(period['start'], '%H:%M').time()
        end = datetime.strptime(period['end'], '%H:%M').time()
        if start < end:
            if start <= current_time <= end:
                return True
        else:  # Over midnight scenario
            if current_time >= start or current_time <= end:
                return True
    return False


def get_now() -> datetime:
    # Off-peak windows and Tempo days are French local time.
    return datetime.now(PARIS)


def get_current_hour_min() -> str:
    return get_now().strftime('%H:%M')


def weights_the_temp_setting() -> float:
    # Here is the cool stuff
    # One single clock reading drives both the off-peak window and the Tempo day.
    now = get_now()
    current_time_str: str = get_current_hour_min()

    # Rule 1 : comfort or Eco T° due to electricity price + Rule 2 : Take care of Tempo pricing
    # Both rules reason on Tempo days (06:00 -> 06:00), not on calendar days,
    # and apply blue-day rules to a day whose colour is unknown.
    if is_in_off_peak(current_time_str):
        setpoint_temperature = set_off_peak_temp
        if tempo_rules_price(tempo_provider.get_price_for_upcoming_tempo_day(now)) == DayPrice.HIGH:
            increase_temp = config['tempo']['temperature_increase_prior_to_high_cost']
            setpoint_temperature += increase_temp
            LOGGER.info(f'Weight_Setpoint : {setpoint_temperature} (off_peak + {increase_temp}° due to upcoming Tempo Red day)')
        else:
            LOGGER.info(f'Weight_Setpoint : {setpoint_temperature} (off_peak)')
    else:
        setpoint_temperature = set_full_cost_temp
        if tempo_rules_price(tempo_provider.get_price_for_current_tempo_day(now)) == DayPrice.HIGH:
            decrease_temp = config['tempo']['temperature_reduction_high_cost']
            setpoint_temperature += decrease_temp
            LOGGER.info(f'Weight_Setpoint : {setpoint_temperature} (full_cost + {decrease_temp}° due to ongoing Tempo Red day)')
        else:
            LOGGER.info(f'Weight_Setpoint : {setpoint_temperature} (full_cost)')

    # Rule 3 : vacation mode lowers whatever the previous rules gave, down to a floor.
    if vacation.active:
        setpoint_temperature = vacation.apply(setpoint_temperature)
        LOGGER.info(f'Weight_Setpoint : {setpoint_temperature} (vacation {vacation.offset}°, '
                    f'floor {vacation.min_setpoint}°, until {vacation.end.isoformat()})')

    return setpoint_temperature


def test_inf(list_to_compute, theshold: float) -> bool:
    for value in list_to_compute:
        if value.temp < theshold:
            return True
    return False


def regulate_heating(setpoint_temperature, temperatures):
    enable_heat = False

    # Ensure no room are not
    if test_inf(temperatures, (setpoint_temperature - 1.5)):
        enable_heat = True
        LOGGER.info(f'Force Heating because one of the room is 1.5° below {setpoint_temperature}')
    else:
        average_temperature = sum(measure.temp for measure in temperatures) / len(temperatures)
        if average_temperature < setpoint_temperature:
            LOGGER.info(f'Enable Heating because setpoint is set to {setpoint_temperature} and average T° is {average_temperature}')
            enable_heat = True

    if not enable_heat:
        LOGGER.info(f'Disable Heating because setpoint is set to {setpoint_temperature} and average T° is {average_temperature}')

    heat(enable_heat)


@app.route('/setpoint', methods=['GET'])
def get_setpoint_temperature():
    return jsonify({
        "off_peak_temp": set_off_peak_temp,
        "full_cost_temp": set_full_cost_temp
    })


@app.route('/setpoint', methods=['POST'])
def set_setpoint_temperature() -> str:
    global set_off_peak_temp, set_full_cost_temp
    try:
        set_off_peak_temp = float(request.json['off_peak_cost'])
        set_full_cost_temp = float(request.json['full_cost'])
        # Update config file
        config['set_temperature']['off_peak_cost'] = set_off_peak_temp
        config['set_temperature']['full_cost'] = set_full_cost_temp
        save_config()
        log_setpoint(comfort_temp=set_off_peak_temp, eco_temp=set_full_cost_temp)
        periodic_tasks()
        return jsonify({"message": "setpoint temperature updated"}), 200
    except (KeyError, ValueError):
        return jsonify({"error": "Invalid setpoint temperature value"}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def vacation_status() -> dict:
    return {
        "active": vacation.active,
        "offset": vacation.offset,
        "end": vacation.end.isoformat() if vacation.active and vacation.end else None,
        "started_at": vacation.started_at.isoformat() if vacation.active and vacation.started_at else None,
        "min_setpoint": vacation.min_setpoint,
        "default_offset": DEFAULT_OFFSET,
        "offset_range": {"min": OFFSET_MIN, "max": OFFSET_MAX, "step": OFFSET_STEP},
        # The configured setpoints once lowered, Tempo rules aside.
        "effective": {
            "off_peak_temp": vacation.apply(set_off_peak_temp),
            "full_cost_temp": vacation.apply(set_full_cost_temp),
        },
        "applied_setpoint": last_applied_setpoint,
    }


@app.route('/vacation', methods=['GET'])
def get_vacation():
    return jsonify(vacation_status())


@app.route('/vacation', methods=['POST'])
def set_vacation():
    """Start or update the vacation mode : {"offset": -4.0, "end": "<ISO 8601>"}."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "JSON body with offset and end expected"}), 400
    try:
        vacation.activate(payload.get('offset', DEFAULT_OFFSET), payload.get('end'), get_now())
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    LOGGER.info(f'Vacation mode set : {vacation.offset}° until {vacation.end.isoformat()}')
    try:
        save_vacation()
        periodic_tasks()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(vacation_status()), 200


@app.route('/vacation', methods=['DELETE'])
def delete_vacation():
    """Stop the vacation mode now."""
    if vacation.active:
        LOGGER.info('Vacation mode stopped from the dashboard')
    vacation.deactivate()
    try:
        save_vacation()
        periodic_tasks()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(vacation_status()), 200


@app.route('/temperatures', methods=['GET'])
def get_temperatures():
    """Get all collected temperatures from sensors."""
    temperatures_data = []
    for measure in temperatures_sources:
        temperatures_data.append({
            "name": measure.name,
            "temperature": measure.temp,
            "timestamp": measure.timestamp.strftime("%Y-%m-%d %H:%M:%S")
        })
    return jsonify({
        "temperatures": temperatures_data,
        "count": len(temperatures_data)
    })


@app.route('/heater/status', methods=['GET'])
def get_heater_status():
    """Get the current status of the heater."""
    status = get_heat_status()
    return jsonify({
        "heater_on": status if status is not None else False
    })


@app.route('/tempo', methods=['GET'])
def get_tempo():
    """Get Tempo electricity pricing information for today and tomorrow.

    Each colour comes with the status explaining it, so that "not published
    yet", "API unreachable" and "frozen for days" are no longer reported as the
    same UNKNOWN. last_update tells when the API was last reached.
    """
    last_success = tempo_provider.get_last_success()
    return jsonify({
        "today": tempo_provider.get_today_price().name,
        "tomorrow": tempo_provider.get_tomorrow_price().name,
        "today_status": tempo_provider.get_today_status().name,
        "tomorrow_status": tempo_provider.get_tomorrow_status().name,
        "current_tempo_day": tempo_provider.get_price_for_current_tempo_day().name,
        "upcoming_tempo_day": tempo_provider.get_price_for_upcoming_tempo_day().name,
        "last_update": last_success.strftime("%Y-%m-%d %H:%M:%S") if last_success else None,
        "stale": tempo_provider.is_stale()
    })


@app.route('/history', methods=['GET'])
def get_history():
    """Average and per-room temperatures, applied setpoint, heating periods and
    Tempo colours over ?range=6h|24h|48h|7d|30d (24h by default)."""
    if history_service is None:
        return jsonify({"error": "History not configured : add an influxdb section to config.json"}), 503
    try:
        return jsonify(history_service.get(request.args.get('range', '24h')))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except HistoryError as e:
        LOGGER.error(f'History unavailable: {e}')
        return jsonify({"error": str(e)}), 502


def load_config() -> dict:
    try:
        with open(CONFIG_PATH, 'r') as f:
            return json.load(f)
    except Exception as e:
        LOGGER.critical(f'Fail to load program config due to : {e}')
        sys.exit(1)


def init_app():
    global config, set_off_peak_temp, set_full_cost_temp, tempo_provider, history_service, vacation, last_applied_setpoint
    config = load_config()
    set_off_peak_temp = config['set_temperature']['off_peak_cost']
    set_full_cost_temp = config['set_temperature']['full_cost']
    log_setpoint(comfort_temp=set_off_peak_temp, eco_temp=set_full_cost_temp)
    last_applied_setpoint = None
    vacation = Vacation.from_config(config.get('vacation'))
    if vacation.active:
        LOGGER.info(f'Vacation mode restored : {vacation.offset}° until {vacation.end.isoformat()}')
    # A return date reached while the backend was down : back to normal now.
    end_vacation_if_expired()
    # Flag the API as stale after three missed refresh periods (information
    # only : a fetched colour stays valid until the end of its Tempo day).
    tempo_provider = TempoProvider(stale_after_s=3 * config['app']['pooling_provider_frequency'])
    if 'influxdb' in config:
        history_service = HistoryService(config['influxdb'])
    else:
        LOGGER.warning('No influxdb section in config.json : /history is disabled')


def run_safely(task, name: str):
    """Run task once, logging and swallowing any failure."""
    try:
        task()
    except Exception:
        LOGGER.exception(f'{name} failed, will retry at next cycle')


def start_periodic_thread(task, period_getter, name: str):
    """Run task forever in a daemon thread, surviving its own failures.

    The previous implementation re-armed a threading.Timer *after* running the
    task, so a single exception silently killed the loop for good : Flask kept
    answering while regulation and Tempo refresh were dead until restart.
    The period is read at each iteration so a config change is picked up.
    """
    def loop():
        while True:
            time.sleep(period_getter())
            run_safely(task, name)

    Thread(target=loop, name=name, daemon=True).start()


if __name__ == '__main__':
    logging.basicConfig(format='%(asctime)s %(levelname)s:%(message)s', level=logging.INFO)
    init_app()
    # Fetch Tempo before the first regulation cycle, so the rules are not
    # evaluated on an UNKNOWN colour.
    run_safely(tempo_provider.update, 'Tempo provider update')
    run_safely(periodic_tasks, 'Periodic task')
    start_periodic_thread(tempo_provider.update,
                          lambda: tempo_provider.next_update_delay(config['app']['pooling_provider_frequency']),
                          'tempo-provider')
    start_periodic_thread(periodic_tasks,
                          lambda: config['app']['pooling_frequency'],
                          'regulation')
    app.run(host='0.0.0.0', port=7654, debug=False)
