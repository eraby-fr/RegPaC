import requests
import logging
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Callable, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

LOGGER = logging.getLogger(__name__)

# A Tempo day is not a calendar day : it runs from 06:00 to 06:00 the next
# morning. The API documents /jourTempo/today as "la couleur tarifaire valable
# de 6h du matin jusqu'a 6h demain matin".
TEMPO_DAY_START_HOUR = 6
# Tempo days follow French local time, whatever the host's timezone.
PARIS = ZoneInfo("Europe/Paris")


class DayPrice(Enum):
    UNKNOWN = 0
    LOW = 1  # Blue - Bleu
    NORMAL = 2  # White - Blanc
    HIGH = 3  # Red - Rouge


class DayStatus(Enum):
    """Why a DayPrice holds the value it holds.

    DayPrice.UNKNOWN on its own is ambiguous : it used to mean "EDF has not
    published that day yet" and "the API could not be reached" at once, which
    made outages impossible to diagnose. The status tells those apart.
    """
    NEVER_FETCHED = 0  # never asked for that day since start-up
    OK = 1  # colour published and fetched
    NOT_PUBLISHED = 2  # API reached, EDF has not published that day yet
    FETCH_ERROR = 3  # API unreachable, or an answer we cannot use


def to_paris(now: datetime) -> datetime:
    """now in Europe/Paris ; a naive datetime is taken as Paris wall time."""
    if now.tzinfo is None:
        return now.replace(tzinfo=PARIS)
    return now.astimezone(PARIS)


def tempo_day_of(now: datetime) -> date:
    """The Tempo day in force at now : the date of the 06:00 that opened it."""
    local = to_paris(now)
    if local.hour < TEMPO_DAY_START_HOUR:
        return local.date() - timedelta(days=1)
    return local.date()


class TempoProvider:
    """
    Provider class to fetch Tempo day information from EDF API.
    Tempo is a French electricity pricing system with three colors:
    - Blue (Bleu): Low price
    - White (Blanc): Normal price
    - Red (Rouge): High price

    Colours are kept per Tempo day. A published colour never changes, so once
    fetched it stays valid for its whole Tempo day, i.e. until 06:00 the next
    morning, whatever happens to the API in between : a failed refresh never
    overwrites a known colour. A day that could not be fetched is UNKNOWN.
    """

    BASE_URL = "https://www.api-couleur-tempo.fr/api/jourTempo"

    # Fallback used when the caller does not tell us how often it refreshes.
    DEFAULT_STALE_AFTER_S = 6 * 3600
    # Refresh period while the API fails, so the colour is picked up soon after
    # it comes back instead of at the next nominal refresh, hours later.
    RETRY_AFTER_FAILURE_S = 300

    def __init__(self, stale_after_s: int = DEFAULT_STALE_AFTER_S,
                 clock: Callable[[], datetime] = lambda: datetime.now(PARIS)):
        self._stale_after = timedelta(seconds=stale_after_s)
        self._clock = clock
        self._colors: Dict[date, DayPrice] = {}  # published colours only
        self._statuses: Dict[date, DayStatus] = {}  # last outcome of an unknown day
        self._today_data: Optional[dict] = None
        self._tomorrow_data: Optional[dict] = None
        self._last_success: Optional[datetime] = None
        self._last_update_failed = False

    def _now(self, now: Optional[datetime] = None) -> datetime:
        return to_paris(now or self._clock())

    def _map_code_to_price(self, code_day: int) -> DayPrice:
        if code_day == 1:
            return DayPrice.LOW
        elif code_day == 2:
            return DayPrice.NORMAL
        elif code_day == 3:
            return DayPrice.HIGH
        elif code_day == 0:
            # Expected every morning : EDF publishes tomorrow's colour around 11:00.
            LOGGER.info("Tempo codeJour 0 : colour not published yet")
            return DayPrice.UNKNOWN
        else:
            LOGGER.warning(f"Unknown Tempo codeJour: {code_day}")
            return DayPrice.UNKNOWN

    @staticmethod
    def _map_code_to_status(code_day: int, price: DayPrice) -> DayStatus:
        if price != DayPrice.UNKNOWN:
            return DayStatus.OK
        # codeJour 0 is the API saying "not published yet", anything else is junk.
        return DayStatus.NOT_PUBLISHED if code_day == 0 else DayStatus.FETCH_ERROR

    def _fetch_tempo_day(self, endpoint: str) -> Optional[dict]:
        try:
            url = f"{self.BASE_URL}/{endpoint}"
            LOGGER.info(f"Fetching Tempo data from: {url}")
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                LOGGER.error(f"Unexpected Tempo {endpoint} payload type: {type(data).__name__}")
                return None
            LOGGER.info(f"Successfully fetched {endpoint} Tempo data: {data}")
            return data
        except requests.exceptions.RequestException as e:
            LOGGER.error(f"Failed to fetch Tempo {endpoint} data: {e}")
            return None
        except ValueError as e:
            LOGGER.error(f"Failed to parse Tempo {endpoint} JSON response: {e}")
            return None
        except Exception as e:
            LOGGER.error(f"Unexpected error fetching Tempo {endpoint} data: {e}")
            return None

    @staticmethod
    def _day_of_payload(data: dict, expected: date) -> date:
        """The day an answer is about : its dateJour, or the day asked for."""
        try:
            day = date.fromisoformat(str(data["dateJour"]))
        except (KeyError, ValueError):
            return expected
        if day != expected:
            LOGGER.warning(f"Tempo answer for {day} while asking for {expected}")
        return day

    def _update_day(self, endpoint: str, expected: date) -> Tuple[Optional[dict], DayStatus]:
        """Fetch one endpoint and record its outcome ; the payload (None on failure) and status."""
        data = self._fetch_tempo_day(endpoint)
        if data is None:
            self._record(expected, DayPrice.UNKNOWN, DayStatus.FETCH_ERROR)
            return None, DayStatus.FETCH_ERROR
        code_day = data.get("codeJour", 0)
        price = self._map_code_to_price(code_day)
        status = self._map_code_to_status(code_day, price)
        self._record(self._day_of_payload(data, expected), price, status)
        return data, status

    def _record(self, day: date, price: DayPrice, status: DayStatus):
        if price != DayPrice.UNKNOWN:
            self._colors[day] = price
            self._statuses.pop(day, None)
        elif day in self._colors:
            # A published colour never changes : a failed or junk answer must
            # not make us forget it.
            LOGGER.warning(f"Tempo {day} : {status.name}, keeping {self._colors[day].name}")
            return
        else:
            self._statuses[day] = status
        LOGGER.info(f"Tempo {day} : {price.name} ({status.name})")

    def update(self):
        LOGGER.info("Updating Tempo provider data...")
        now = self._now()
        today = now.date()

        today_data, today_status = self._update_day("today", today)
        if today_data is not None:
            self._today_data = today_data
        tomorrow_data, tomorrow_status = self._update_day("tomorrow", today + timedelta(days=1))
        if tomorrow_data is not None:
            self._tomorrow_data = tomorrow_data

        if today_data is not None or tomorrow_data is not None:
            self._last_success = now
        # Unreachable API and unusable answers alike : try again soon.
        self._last_update_failed = DayStatus.FETCH_ERROR in (today_status, tomorrow_status)
        if self._last_update_failed:
            LOGGER.warning(f"Tempo refresh failed, next attempt within {self.RETRY_AFTER_FAILURE_S}s")

        # Tempo days that are over are of no use any more.
        current = tempo_day_of(now)
        for cache in (self._colors, self._statuses):
            for day in [d for d in cache if d < current]:
                del cache[day]

    def next_update_delay(self, nominal_s: float) -> float:
        """Seconds until the next refresh : shorter while the API fails."""
        if self._last_update_failed:
            return min(nominal_s, self.RETRY_AFTER_FAILURE_S)
        return nominal_s

    def is_stale(self, now: Optional[datetime] = None) -> bool:
        """True when the API has not been reached for a while.

        For information only : a fetched colour stays valid for its whole
        Tempo day, however long the API has been down since.
        """
        if self._last_success is None:
            return True
        return (self._now(now) - self._last_success) > self._stale_after

    def get_price_for_day(self, day: date) -> DayPrice:
        """Published colour of the Tempo day starting at 06:00 on day, else UNKNOWN."""
        return self._colors.get(day, DayPrice.UNKNOWN)

    def get_status_for_day(self, day: date) -> DayStatus:
        """Why get_price_for_day(day) holds the value it holds."""
        if day in self._colors:
            return DayStatus.OK
        return self._statuses.get(day, DayStatus.NEVER_FETCHED)

    def get_today_price(self, now: Optional[datetime] = None) -> DayPrice:
        """Colour of the Tempo day starting at 06:00 on today's date."""
        return self.get_price_for_day(self._now(now).date())

    def get_tomorrow_price(self, now: Optional[datetime] = None) -> DayPrice:
        """Colour of the Tempo day starting at 06:00 on tomorrow's date."""
        return self.get_price_for_day(self._now(now).date() + timedelta(days=1))

    def get_today_status(self, now: Optional[datetime] = None) -> DayStatus:
        """Why get_today_price() holds the value it holds."""
        return self.get_status_for_day(self._now(now).date())

    def get_tomorrow_status(self, now: Optional[datetime] = None) -> DayStatus:
        """Why get_tomorrow_price() holds the value it holds."""
        return self.get_status_for_day(self._now(now).date() + timedelta(days=1))

    def get_last_success(self) -> Optional[datetime]:
        """When the API was last reached, or None if it never was."""
        return self._last_success

    def get_price_for_upcoming_tempo_day(self, now: Optional[datetime] = None) -> DayPrice:
        """Colour of the next Tempo day to start : the one worth pre-heating for.

        A Tempo day starts at 06:00, so before 06:00 the day about to start is
        the one of today's date, and from 06:00 onwards the one of tomorrow's.
        Always reading "tomorrow" meant pre-heating never triggered during an
        off-peak window placed between midnight and 06:00.
        """
        return self.get_price_for_day(tempo_day_of(self._now(now)) + timedelta(days=1))

    def get_price_for_current_tempo_day(self, now: Optional[datetime] = None) -> DayPrice:
        """Colour currently being billed.

        Before 06:00 the Tempo day in force started yesterday at 06:00 : its
        colour, fetched since then, still applies until 06:00 this morning.
        """
        return self.get_price_for_day(tempo_day_of(self._now(now)))

    def get_today_data(self) -> Optional[dict]:
        """Get raw today's Tempo data, as last successfully fetched."""
        return self._today_data

    def get_tomorrow_data(self) -> Optional[dict]:
        """Get raw tomorrow's Tempo data, as last successfully fetched."""
        return self._tomorrow_data
