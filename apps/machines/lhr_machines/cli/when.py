"""Times, durations and sizes: what a person types, and what a person reads.

Clock times are Austin time on every machine. The Orin runs on UTC, and two people can sit in two zones.
"""

import datetime
import re
import zoneinfo

from lhr_machines.contract import Invalid

HOUR, DAY = 3600, 86400
FAR = 2 * 366 * DAY  # an end after that is a typing error
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
FORMS = 'Type "Jan 4 18:00", "20:00", "+3h", "~Jan 4" (about that day), or never with --why.'

_NUMBER = r"(\d+(?:\.\d+)?)"
_DURATION = re.compile(rf"\+?(?=\d)(?:{_NUMBER}d)?(?:{_NUMBER}h)?(?:{_NUMBER}m(?:in)?)?(?:{_NUMBER}s)?")
_TIME = r"(\d{1,2})(?::(\d\d))?\s*([ap]m)?"
_CLOCK = re.compile(_TIME, re.IGNORECASE)
_DATE = re.compile(rf"(?:([a-z]+)\.? (\d{{1,2}})|(\d{{1,2}}) ([a-z]+)\.?)(?:,? (\d{{4}}))?(?:,? {_TIME})?", re.IGNORECASE)


def parse_duration(text):
    """Seconds in "9m", "1h30m" or "+2d"."""
    seconds = _seconds(text)
    if seconds is None:
        raise Invalid(f'"{text}" is not a duration. Type 90s, 9m, 3h, 1h30m or 2d.')
    if seconds > FAR:
        raise Invalid(f'"{text}" is more than 2 years.')
    return seconds


def _seconds(text):
    match = _DURATION.fullmatch(text.replace(" ", ""))
    if not match:
        return None
    days, hours, minutes, seconds = (float(part or 0) for part in match.groups())
    return days * DAY + hours * HOUR + minutes * 60 + seconds


def parse_end(text, now):
    """The `end` of CONTRACT.md for what a person typed after --ends. `now` is UTC seconds."""
    text = " ".join(text.split())
    if text.lower() == "never":
        return {"kind": "indefinite", "low": None, "high": None, "basis": None}
    about = text.startswith("~")
    low, high = _moment(text.lstrip("~ "), now, about)
    if high <= now:
        raise Invalid(f'"{text}" is over. It is {clock(now)} on {day(now, now)} in Austin.')
    if high > now + FAR:
        raise Invalid(f'"{text}" is more than 2 years away. For work without a planned end, type never, and --why TEXT.')
    return {"kind": "approximate" if about else "declared", "low": low, "high": high, "basis": None}


def _moment(text, now, about):
    """The first and the last second that `text` can mean."""
    today = _austin(now)
    if (seconds := _seconds(text)) is not None:
        at = int(now + min(seconds, 2 * FAR))  # the number can be too large for a time
        return at, at
    if re.match(r"\d{4}-\d\d-\d\d.\d\d:\d\d", text):
        try:
            moment = datetime.datetime.fromisoformat(text)
        except ValueError:
            raise Invalid(f'I cannot read "{text}". {FORMS}') from None
        at = int(moment.timestamp()) if moment.tzinfo else _utc(moment, text)
        return at, at
    if match := _CLOCK.fullmatch(text):
        at = _utc(datetime.datetime.combine(today, _clock_time(match.groups(), text)), text)
        if at <= now:
            tomorrow = today + datetime.timedelta(days=1)
            raise Invalid(f'{text} today is over. It is {clock(now)} in Austin. '
                          f'For tomorrow, type "{MONTHS[tomorrow.month - 1][:3]} {tomorrow.day} {text}".')
        return at, at
    if match := re.match(r"(\d{1,2})/(\d{1,2})\b", text):
        raise Invalid(f'"{match[0]}" can be read in two ways. Type the name of the month, for example "Jan 4 18:00".')
    match = _DATE.fullmatch(text)
    month = match and _month(match[1] or match[4])
    if not month:
        raise Invalid(f'I cannot read "{text}" as a time. {FORMS}')
    number, year, time = int(match[2] or match[3]), match[5], match.groups()[5:]
    if time[0] is None and not about:
        name = f"{MONTHS[month - 1][:3]} {number}"
        raise Invalid(f'"{text}" has no time. Type "{name} 18:00", or "~{name}" for about that day.')
    times = [_clock_time(time, text)] if time[0] else [datetime.time(0, 0), datetime.time(23, 59)]

    def of_year(number_of_year):
        try:
            date = datetime.date(number_of_year, month, number)
        except ValueError:
            raise Invalid(f'"{text}" is not a date that exists.') from None
        return [_utc(datetime.datetime.combine(date, t), text) for t in times]

    found = of_year(int(year) if year else today.year)
    if not year and found[-1] <= now:
        # In December, "Jan 4" is in the next year. But "Dec 30" on December 31 is over.
        next_year = of_year(today.year + 1)
        if next_year[-1] - now < 183 * DAY:
            found = next_year
    return found[0], found[-1]


def _month(word):
    for number, name in enumerate(MONTHS, 1):
        if word.lower() in (name.lower(), name[:3].lower()) or (word.lower(), number) == ("sept", 9):
            return number
    return None


def _clock_time(parts, text):
    hour, minute, half = parts
    if not half and (not minute or len(hour) == 1):
        ways = f" {int(hour):02}:{minute or '00'} or {int(hour) + 12}:{minute or '00'}" if 0 < int(hour) < 12 else " 18:00"
        raise Invalid(f'The time in "{text}" is not clear. Type{ways}, or add AM or PM.')
    hour, minute = int(hour), int(minute or 0)
    if hour > 23 or minute > 59 or (half and not 1 <= hour <= 12):
        raise Invalid(f'"{text}" is not a time that exists.')
    if half and half.lower() == "am" and (hour, minute) == (12, 0):
        raise Invalid('"12 AM" can be the start or the end of the day. Type 00:00 or 23:59.')
    if half:
        hour = hour % 12 + (12 if half.lower() == "pm" else 0)
    return datetime.time(hour, minute)


def _zone():
    # Not at import: a Windows laptop has no time zones in its Python, and needs none (see ssh.py).
    return zoneinfo.ZoneInfo("America/Chicago")


def _austin(at):
    """The clock in Austin. None for null, and for a number that is no time: one bad record must not hide the others."""
    try:
        return datetime.datetime.fromtimestamp(at, _zone())
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _utc(moment, text):
    first, second = (int(moment.replace(tzinfo=_zone(), fold=fold).timestamp()) for fold in (0, 1))
    if first != second:
        raise Invalid(f'The clock changes at "{text}", so the time is not clear. Choose another hour.')
    return first


def day(at, now):
    """Jan 4, and Jan 4 2028 if it is far away."""
    moment = _austin(at)
    if not moment:
        return "unknown"
    return f"{MONTHS[moment.month - 1][:3]} {moment.day}" + (f" {moment.year}" if abs(at - now) > 300 * DAY else "")


def clock(at):
    """7:40 PM"""
    moment = _austin(at)
    if not moment:
        return "unknown"
    return f"{moment.hour % 12 or 12}:{moment.minute:02} {'AM' if moment.hour < 12 else 'PM'}"


def moment(at, now):
    """7:40 PM today, and Jan 4, 7:40 PM on another day."""
    there = _austin(at)
    return clock(at) if not there or there.date() == _austin(now).date() else f"{day(at, now)}, {clock(at)}"


def span(low, high, now):
    """12:59 to 1:18 PM"""
    first, last = moment(low, now), moment(high, now)
    if "unknown" in (first, last):
        return "unknown"
    if first == last:
        return first
    if _austin(low).date() == _austin(high).date():
        last = clock(high)
        if first[-2:] == last[-2:]:
            first = first[:-3]
    return f"{first} to {last}"


def end(job_end, now):
    """How a job's `end` reads after a name: "ends about Jan 4"."""
    kind, low, high = job_end["kind"], job_end["low"], job_end["high"]
    if kind == "indefinite":
        return "has no end" + (f", you are asked again on {day(high, now)}" if _austin(high) else "")
    if kind == "unknown" or not _austin(low) or not _austin(high):
        return "end unknown"
    if high < now:
        return f"late, {'estimate' if kind == 'estimate' else 'end'} was {moment(high, now)}"
    if kind == "approximate":
        return f"ends about {day(high, now) if low != high else moment(high, now)}"
    return f"ends {span(low, high, now)}"


def spent(seconds):
    """2 h 7 min"""
    try:
        seconds = int(seconds)
    except (ValueError, OverflowError):
        return "an unknown time"
    if seconds < 90:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{hours // 24} days {hours % 24} h" if hours % 24 else f"{hours // 24} days"


def parse_size(text):
    """Bytes in "16G", "16GB" or "500M"."""
    match = re.fullmatch(r"(\d{1,9}(?:\.\d+)?)\s*([MGT])i?B?", text.strip(), re.IGNORECASE)
    if not match:
        raise Invalid(f'"{text}" is not a size. Type 16G or 500M.')
    return int(float(match[1]) * 1000 ** ("MGT".index(match[2].upper()) + 2))


def size(number):
    """35 GB"""
    if number >= 1e12:
        return f"{number / 1e12:.1f} TB"
    return f"{number / 1e9:.0f} GB" if number >= 1e9 else f"{max(1, number / 1e6):.0f} MB"
