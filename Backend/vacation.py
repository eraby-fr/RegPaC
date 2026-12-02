"""Vacation mode : lower every setpoint by an offset until a return date.

The configured setpoints are never touched : the offset is applied on top of
the weighted setpoint (comfort / eco and Tempo rules), and the result is
clamped to a frost-protection floor. The state lives in the "vacation" section
of config.json so that it survives a restart.

Dates are timezone-aware. A naive date (from the dashboard's datetime-local
field, or from datetime.now()) is taken as the container's local time, which
is Europe/Paris in production.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

DEFAULT_OFFSET = -4.0
DEFAULT_MIN_SETPOINT = 12.0
OFFSET_MIN = -10.0
OFFSET_MAX = -0.5
OFFSET_STEP = 0.5


def to_local(value: datetime) -> datetime:
    """Aware datetime in the local timezone ; a naive one is taken as local."""
    return value.astimezone()


def parse_datetime(value) -> datetime:
    """ISO 8601 string -> aware local datetime ; ValueError otherwise."""
    if not isinstance(value, str) or not value:
        raise ValueError("end must be an ISO 8601 date")
    text = value.strip()
    if text.endswith('Z'):  # fromisoformat() only accepts it from Python 3.11
        text = text[:-1] + '+00:00'
    try:
        return to_local(datetime.fromisoformat(text))
    except ValueError as e:
        raise ValueError(f"end is not a valid ISO 8601 date: {value}") from e


def validate_offset(value) -> float:
    """Offset in [OFFSET_MIN, OFFSET_MAX] on a 0.5 °C step ; ValueError otherwise."""
    if isinstance(value, bool):
        raise ValueError("offset must be a number")
    try:
        offset = float(value)
    except (TypeError, ValueError) as e:
        raise ValueError("offset must be a number") from e
    if not OFFSET_MIN <= offset <= OFFSET_MAX:
        raise ValueError(f"offset must be between {OFFSET_MIN} and {OFFSET_MAX}")
    if abs(offset / OFFSET_STEP - round(offset / OFFSET_STEP)) > 1e-9:
        raise ValueError(f"offset must be a multiple of {OFFSET_STEP}")
    return offset


@dataclass
class Vacation:
    active: bool = False
    offset: float = DEFAULT_OFFSET
    end: Optional[datetime] = None
    started_at: Optional[datetime] = None
    min_setpoint: float = DEFAULT_MIN_SETPOINT

    @classmethod
    def from_config(cls, section: Optional[dict]) -> 'Vacation':
        """Read the config.json section ; a missing or broken one means inactive."""
        section = section or {}
        vacation = cls(min_setpoint=float(section.get('min_setpoint', DEFAULT_MIN_SETPOINT)))
        try:
            vacation.offset = validate_offset(section.get('offset', DEFAULT_OFFSET))
        except ValueError:
            vacation.offset = DEFAULT_OFFSET
        if section.get('active'):
            try:
                vacation.end = parse_datetime(section.get('end'))
                started = section.get('started_at')
                vacation.started_at = parse_datetime(started) if started else None
                vacation.active = True
            except ValueError:
                vacation.end = None
                vacation.active = False
        return vacation

    def to_config(self) -> dict:
        return {
            'active': self.active,
            'offset': self.offset,
            'end': self.end.isoformat() if self.active and self.end else None,
            'started_at': self.started_at.isoformat() if self.active and self.started_at else None,
            'min_setpoint': self.min_setpoint,
        }

    def activate(self, offset, end, now: datetime):
        """Start (or update) the mode ; ValueError if offset or end is invalid.

        Updating an active mode keeps its start date.
        """
        offset = validate_offset(offset)
        end = parse_datetime(end)
        now = to_local(now)
        if end <= now:
            raise ValueError("end must be in the future")
        if not self.active:
            self.started_at = now
        self.offset = offset
        self.end = end
        self.active = True

    def deactivate(self):
        self.active = False
        self.end = None
        self.started_at = None

    def is_expired(self, now: datetime) -> bool:
        return self.active and self.end is not None and to_local(now) >= self.end

    def apply(self, setpoint: float) -> float:
        """Setpoint lowered by the offset, never below the floor.

        A setpoint already under the floor is left as is : vacation never
        raises a setpoint.
        """
        if not self.active:
            return setpoint
        return max(setpoint + self.offset, min(self.min_setpoint, setpoint))

    @property
    def applied_offset(self) -> float:
        """Offset in force, 0 when inactive : what the logs record."""
        return self.offset if self.active else 0.0
