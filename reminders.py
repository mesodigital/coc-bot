"""Shared wall-clock reminder windows for CWL and Classic War."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite


def normalize_hours(hours):
    """Convert hour offsets to distinct integer seconds, earliest first."""
    offsets = set()
    for value in hours:
        if type(value) not in (int, float) or not isfinite(value) or value <= 0:
            raise ValueError("jadwal pengingat harus berupa angka positif dan terbatas.")
        max_seconds = timedelta.max.total_seconds()
        if not 1 <= value * 3600 < max_seconds:
            raise ValueError("jadwal pengingat di luar rentang durasi yang didukung.")
        offsets.add(round(value * 3600))
    return tuple(sorted(offsets, reverse=True))


def reminder_label(seconds):
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return "H-" + " ".join(f"{value} {unit}" for value, unit in (
        (hours, "Jam"), (minutes, "Menit"), (seconds, "Detik")) if value)


@dataclass(frozen=True)
class Reminder:
    seconds: int
    trigger_at: datetime
    expires_at: datetime

    @property
    def kind(self):
        return f"reminder:{self.seconds}"


def _triggers(start_time, end_time, reminder_seconds):
    duration = (end_time - start_time).total_seconds()
    for seconds in reminder_seconds:
        if 0 < seconds <= duration:
            yield seconds, end_time - timedelta(seconds=seconds)


def first_reminder_at(start_time, end_time, reminder_seconds):
    return next((when for _, when in _triggers(start_time, end_time, reminder_seconds)), end_time)


def current_reminder(start_time, end_time, now, reminder_seconds):
    if not start_time <= now < end_time:
        return None
    triggers = list(_triggers(start_time, end_time, reminder_seconds))
    expires_at = end_time
    for seconds, trigger_at in reversed(triggers):
        if trigger_at <= now:
            return Reminder(seconds, trigger_at, expires_at)
        expires_at = trigger_at
    return None
