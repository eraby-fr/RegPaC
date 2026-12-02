"""History of temperatures, heating and Tempo colours, for the dashboard chart.

Everything is read back from InfluxDB, where Telegraf stores the FHEM and
RegPaC logs :
  - one measurement per room, field "temperature" ;
  - "Heater", field "value" (0 or 100) : the actuator as seen by FHEM, logged
    at each change and about once an hour ;
  - "Regpac_DBG_Setpoint", field "setpoint" : the setpoint applied each cycle ;
  - "Regpac_Tempo", field "color" : the Tempo colour billed, at each change ;
  - "Regpac_Vacation", field "offset" : the vacation offset in force (0 when
    the mode is off), at each change and at each backend start.

The Tempo colours come first from api-couleur-tempo.fr, which serves any past
day ; Regpac_Tempo only fills the days the API could not give.
"""
import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

LOGGER = logging.getLogger(__name__)

PARIS = ZoneInfo("Europe/Paris")

# A Tempo day runs from 06:00 to 06:00 the next morning, see tempo_provider.py.
TEMPO_DAY_START_HOUR = 6

# range -> (window length, bucket length), in seconds. 180 to 360 points each.
RANGES: Dict[str, Tuple[int, int]] = {
    "6h": (6 * 3600, 120),
    "24h": (24 * 3600, 300),
    "48h": (48 * 3600, 600),
    "7d": (7 * 86400, 1800),
    "30d": (30 * 86400, 7200),
}

# Sensors report every ~18 min : a value is carried to the following buckets,
# but past this age the sensor is considered silent and the curve shows a gap
# rather than a flat line.
MAX_CARRY_S = 3 * 3600
# How far before the window to look for the state in force when it starts.
SEED_LOOKBACK_S = 2 * 86400
# The chart refreshes every minute ; spare the Pi identical queries.
CACHE_TTL_S = 60

TEMPO_API_URL = "https://www.api-couleur-tempo.fr/api/joursTempo"
TEMPO_RETRY_S = 600
TEMPO_CODES = {1: "LOW", 2: "NORMAL", 3: "HIGH"}
TEMPO_COLORS = set(TEMPO_CODES.values())
UNKNOWN = "UNKNOWN"

Point = Tuple[int, float]


class HistoryError(Exception):
    """InfluxDB could not give the history : the endpoint answers 502."""


class InfluxClient:
    """Minimal InfluxDB v1 client : InfluxQL over GET /query, epoch seconds."""

    def __init__(self, url: str, database: str, timeout: float = 10):
        self.url = url.rstrip("/")
        self.database = database
        self.timeout = timeout

    def query(self, statements: List[str]) -> List[list]:
        """Run the statements in one request ; return each one's series, in order."""
        try:
            response = requests.get(f"{self.url}/query",
                                    params={"db": self.database, "q": ";".join(statements), "epoch": "s"},
                                    timeout=self.timeout)
            response.raise_for_status()
            payload = response.json()
        except requests.exceptions.RequestException as e:
            raise HistoryError(f"InfluxDB unreachable at {self.url}: {e}") from e
        except ValueError as e:
            raise HistoryError(f"InfluxDB answer is not JSON: {e}") from e

        if not isinstance(payload, dict):
            raise HistoryError("InfluxDB answer has an unexpected shape")
        if "error" in payload:
            raise HistoryError(f"InfluxDB query failed: {payload['error']}")
        series_by_statement: List[list] = [[] for _ in statements]
        for result in payload.get("results", []):
            if "error" in result:
                raise HistoryError(f"InfluxDB query failed: {result['error']}")
            index = result.get("statement_id", 0)
            if 0 <= index < len(statements):
                series_by_statement[index] = result.get("series", [])
        return series_by_statement


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '\\"') + '"'


def _points(series: list) -> List[Point]:
    """(epoch, value) pairs of the first value column, nulls dropped, sorted."""
    points = []
    for one_series in series:
        for row in one_series.get("values", []):
            if len(row) > 1 and row[1] is not None:
                points.append((int(row[0]), row[1]))
    points.sort(key=lambda point: point[0])
    return points


def _last(series: list) -> Optional[Point]:
    points = _points(series)
    return points[-1] if points else None


def bucketize(seed: Optional[Point], points: List[Point], start: int, end: int, step: int) -> List[Optional[float]]:
    """Value of each bucket in [start, end) : the last one known, carried at most MAX_CARRY_S.

    points are bucket starts (GROUP BY time() fill(none)), seed the last point
    before the window.
    """
    by_time = dict(points)
    values: List[Optional[float]] = []
    last_time, last_value = seed if seed else (None, None)
    for t in range(start, end, step):
        if t in by_time:
            last_time, last_value = t, by_time[t]
        if last_value is not None and t - last_time <= MAX_CARRY_S:
            values.append(last_value)
        else:
            values.append(None)
    return values


def heating_intervals(seed: Optional[Point], samples: List[Point], start: int, end: int) -> List[Tuple[int, int]]:
    """Turn heater samples (0 / 100) into the intervals during which it was on.

    The heater is only logged at changes and hourly, so the state in force when
    the window opens comes from seed, the last sample before it.
    """
    intervals = []
    on_since = start if seed is not None and seed[1] > 0 else None
    for t, value in samples:
        if value > 0 and on_since is None:
            on_since = t
        elif value <= 0 and on_since is not None:
            intervals.append((on_since, t))
            on_since = None
    if on_since is not None:
        intervals.append((on_since, end))
    return [(s, e) for s, e in intervals if e > s]


def vacation_periods(seed: Optional[Point], samples: List[Point], start: int, end: int) -> List[Tuple[int, int, float]]:
    """Turn vacation offset samples (0 when off) into (start, end, offset) periods.

    The mode is only logged at changes, so the offset in force when the window
    opens comes from seed, the last sample before it. A change of offset while
    the mode stays on starts a new period.
    """
    periods = []
    since, offset = (start, seed[1]) if seed is not None and seed[1] else (None, 0)
    for t, value in samples:
        value = value or 0
        if value == offset:
            continue
        if since is not None and t > since:
            periods.append((since, t, offset))
        since, offset = (max(t, start), value) if value else (None, 0)
    if since is not None and end > since:
        periods.append((since, end, offset))
    return periods


def tempo_day_of(epoch: int) -> date:
    """The Tempo day an instant belongs to (it started at 06:00 on that date)."""
    local = datetime.fromtimestamp(epoch, PARIS)
    if local.hour < TEMPO_DAY_START_HOUR:
        return local.date() - timedelta(days=1)
    return local.date()


def tempo_day_bounds(day: date) -> Tuple[int, int]:
    """[06:00 that day, 06:00 the next day) in epoch seconds, DST included."""
    following = day + timedelta(days=1)
    start = datetime(day.year, day.month, day.day, TEMPO_DAY_START_HOUR, tzinfo=PARIS)
    end = datetime(following.year, following.month, following.day, TEMPO_DAY_START_HOUR, tzinfo=PARIS)
    return int(start.timestamp()), int(end.timestamp())


def tempo_segments(start: int, end: int, colors: Dict[date, str]) -> List[Tuple[int, int, str]]:
    """Cut [start, end) along Tempo days, each with its colour (UNKNOWN if missing)."""
    segments = []
    day = tempo_day_of(start)
    while True:
        day_start, day_end = tempo_day_bounds(day)
        if day_start >= end:
            break
        segments.append((max(day_start, start), min(day_end, end), colors.get(day, UNKNOWN)))
        day += timedelta(days=1)
    return segments


def iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, PARIS).isoformat()


class HistoryService:
    def __init__(self, influx_config: dict,
                 influx: Optional[InfluxClient] = None,
                 now: Callable[[], float] = time.time):
        self.rooms: Dict[str, str] = dict(influx_config.get("rooms", {}))
        self.influx = influx or InfluxClient(influx_config["url"], influx_config["database"])
        self.now = now
        self._lock = threading.Lock()
        self._cache: Dict[str, Tuple[float, dict]] = {}
        # Published Tempo colours never change : once known, a day is kept.
        self._tempo_colors: Dict[date, str] = {}
        self._tempo_retry_after = 0.0

    def get(self, range_key: str) -> dict:
        """History for range_key ; ValueError if unknown, HistoryError if InfluxDB fails."""
        if range_key not in RANGES:
            raise ValueError(f"range must be one of {', '.join(RANGES)}")
        with self._lock:
            now = self.now()
            cached = self._cache.get(range_key)
            if cached and now - cached[0] < CACHE_TTL_S:
                return cached[1]
            result = self._build(range_key, int(now))
            self._cache[range_key] = (now, result)
            return result

    def _build(self, range_key: str, end: int) -> dict:
        length, step = RANGES[range_key]
        start = (end - length) // step * step
        seed_from = start - SEED_LOOKBACK_S
        window = f"time >= {start}s AND time < {end}s"
        before = f"time >= {seed_from}s AND time < {start}s"

        statements = []
        for measurement in self.rooms.values():
            m = _quote(measurement)
            statements.append(f'SELECT mean("temperature") FROM {m} WHERE {window} GROUP BY time({step}s) fill(none)')
            statements.append(f'SELECT last("temperature") FROM {m} WHERE {before}')
        statements += [
            f'SELECT last("setpoint") FROM "Regpac_DBG_Setpoint" WHERE {window} GROUP BY time({step}s) fill(none)',
            f'SELECT last("setpoint") FROM "Regpac_DBG_Setpoint" WHERE {before}',
            f'SELECT "value" FROM "Heater" WHERE {window}',
            f'SELECT last("value") FROM "Heater" WHERE {before}',
            # From the 06:00 that opened the first Tempo day of the window.
            f'SELECT "color" FROM "Regpac_Tempo" WHERE time >= {tempo_day_bounds(tempo_day_of(start))[0]}s AND time < {end}s',
            f'SELECT "offset" FROM "Regpac_Vacation" WHERE {window}',
            # Logged at changes only, and a vacation lasts weeks : no lookback bound.
            f'SELECT last("offset") FROM "Regpac_Vacation" WHERE time < {start}s',
        ]
        series = self.influx.query(statements)

        room_values = {}
        for i, name in enumerate(self.rooms):
            room_values[name] = bucketize(_last(series[2 * i + 1]), _points(series[2 * i]), start, end, step)
        base = 2 * len(self.rooms)
        setpoints = bucketize(_last(series[base + 1]), _points(series[base]), start, end, step)
        heating = heating_intervals(_last(series[base + 3]), _points(series[base + 2]), start, end)
        logged_colors = self._logged_tempo_colors(_points(series[base + 4]))
        vacation = vacation_periods(_last(series[base + 6]), _points(series[base + 5]), start, end)

        points = []
        for i, t in enumerate(range(start, end, step)):
            rooms = {name: values[i] for name, values in room_values.items() if values[i] is not None}
            average = round(sum(rooms.values()) / len(rooms), 2) if rooms else None
            points.append({
                "t": iso(t),
                "avg": average,
                "setpoint": setpoints[i],
                "rooms": {name: round(value, 2) for name, value in rooms.items()},
            })

        return {
            "range": range_key,
            "start": iso(start),
            "end": iso(end),
            "step_s": step,
            "rooms": list(self.rooms),
            "points": points,
            "heating": [{"start": iso(s), "end": iso(e)} for s, e in heating],
            "vacation": [{"start": iso(s), "end": iso(e), "offset": offset} for s, e, offset in vacation],
            "tempo": [{"start": iso(s), "end": iso(e), "color": color}
                      for s, e, color in tempo_segments(start, end, self._tempo_colors_for(start, end, logged_colors))],
        }

    @staticmethod
    def _logged_tempo_colors(points: List[Point]) -> Dict[date, str]:
        colors = {}
        for t, color in points:
            if color in TEMPO_COLORS:
                colors[tempo_day_of(t)] = color
        return colors

    def _tempo_colors_for(self, start: int, end: int, logged: Dict[date, str]) -> Dict[date, str]:
        days = []
        day, last_day = tempo_day_of(start), tempo_day_of(end - 1)
        while day <= last_day:
            days.append(day)
            day += timedelta(days=1)
        missing = [d for d in days if d not in self._tempo_colors]
        if missing and self.now() >= self._tempo_retry_after:
            fetched = self._fetch_tempo_colors(missing)
            if fetched is None:
                # Do not stall every refresh on a 10 s timeout while the API is down.
                self._tempo_retry_after = self.now() + TEMPO_RETRY_S
            else:
                self._tempo_colors.update(fetched)
        return {d: self._tempo_colors.get(d) or logged.get(d, UNKNOWN) for d in days}

    @staticmethod
    def _fetch_tempo_colors(days: List[date]) -> Optional[Dict[date, str]]:
        """Published colours of the given days, from api-couleur-tempo.fr ; None on failure."""
        try:
            response = requests.get(TEMPO_API_URL,
                                    params=[("dateJour[]", d.isoformat()) for d in days],
                                    headers={"Accept": "application/json"},
                                    timeout=10)
            response.raise_for_status()
            entries = response.json()
        except (requests.exceptions.RequestException, ValueError) as e:
            LOGGER.warning(f"Tempo history unavailable, falling back on Regpac_Tempo: {e}")
            return None
        colors = {}
        for entry in entries if isinstance(entries, list) else []:
            try:
                day = date.fromisoformat(entry["dateJour"])
                color = TEMPO_CODES.get(entry["codeJour"])
            except (KeyError, TypeError, ValueError):
                continue
            if color:  # codeJour 0 : not published yet, ask again next time
                colors[day] = color
        return colors
