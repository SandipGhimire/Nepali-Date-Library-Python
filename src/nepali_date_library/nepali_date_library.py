import copy
from collections import OrderedDict
from datetime import datetime, timezone, timedelta
from typing import Tuple, Union, Dict, Optional, Any, List, Mapping
from .helper.constants import BUNDLED_CONSTANTS
from .helper.date_formatter import format_date
from .helper.nepali_constants import ProcessedNepaliConstants
from .helper.utils import (
    MS_PER_DAY,
    day_shift_ms,
    days_before_month,
    find_year_index,
    process_constants,
)
import math
import numbers

# Processed snapshots keyed by the id of the raw constants a subclass returns. The raw object is
# kept next to its snapshot so an id can never be mistaken for another object's after garbage
# collection. Bounded, so dropping calendars does not leak.
_PROCESSED_CACHE: "OrderedDict[int, Tuple[Any, ProcessedNepaliConstants]]" = (
    OrderedDict()
)
_PROCESSED_CACHE_SIZE = 64
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _utc_from_ms(ms: Union[int, float]) -> datetime:
    """Convert Unix epoch milliseconds to a UTC-aware datetime (supports pre-1970 on Windows)."""
    return _UNIX_EPOCH + timedelta(milliseconds=ms)


def _as_utc(date: datetime) -> datetime:
    """Convert an aware datetime to UTC. Naive datetimes are taken as UTC and kept as they are."""
    return date if date.utcoffset() is None else date.astimezone(timezone.utc)


def _to_fields(
    constants: ProcessedNepaliConstants, date: datetime
) -> Tuple[int, int, int]:
    """Convert a UTC (or naive) datetime to (year, 0-indexed month, day)."""
    d_map = constants["dateMap"]
    wall_clock = date + timedelta(milliseconds=constants["utcOffsetMs"])
    days = (
        wall_clock.toordinal()
        - _UNIX_EPOCH.toordinal()
        - constants["epoch"] // MS_PER_DAY
    )

    if days < 0 or days >= d_map[-1]["daysTillNow"]:
        raise ValueError("Date is out of the supported range")

    entry = d_map[find_year_index(d_map, days)]
    days -= entry["daysTillNow"] - entry["totalDays"]

    month = 0
    while days >= entry["days"][month]:
        days -= entry["days"][month]
        month += 1

    return entry["year"], month, days + 1


def _is_valid_in(d_map: Any, year: Any, month: Any, day: Any) -> bool:
    if not all(isinstance(value, numbers.Integral) for value in (year, month, day)):
        return False
    year_index = year - d_map[0]["year"]
    if not 0 <= year_index < len(d_map) or not 0 <= month <= 11:
        return False
    return bool(1 <= day <= d_map[year_index]["days"][month])


# -----------------------------------------------------------------------------------
# Helper Functions
# -----------------------------------------------------------------------------------
def _parse(
    date_string: str, date_map: Optional[List[Any]] = None
) -> Tuple[int, int, int]:
    """
    Parse a Nepali date string into year, month, and day components.

    The function supports multiple separators (`-`, `/`, `.`).
    If month or day is missing, they default to `1`.

    Internally, the month is returned as **0-indexed** for easier
    processing with the Nepali date map.

    Args:
        date_string (str):
            Nepali date string (e.g. `"2080-01-15"`, `"2080/1/15"`).
        date_map (List[Any], optional):
            The date map to validate against. Defaults to BUNDLED_CONSTANTS["dateMap"].

    Raises:
        ValueError:
            - If the string cannot be parsed into numbers.
            - If the year is outside the supported Nepali calendar range.
            - If the month is not between 1–12.
            - If the day exceeds the number of days in that Nepali month.

    Returns:
        Tuple[int, int, int]:
            A tuple `(year, month_index, day)` where month is 0-indexed.

    Example:
        >>> _parse("2080-05-10")
        (2080, 4, 10)
    """
    import re

    d_map = date_map if date_map is not None else BUNDLED_CONSTANTS["dateMap"]

    # Split the date string using allowed separators
    parts = re.split(r"[-./]", date_string, maxsplit=2)
    try:
        year = int(parts[0])
        month = int(parts[1]) if len(parts) > 1 else 1
        day = int(parts[2]) if len(parts) > 2 else 1
    except ValueError:
        raise ValueError("Invalid date")

    # Validate year
    if year < d_map[0]["year"] or year >= d_map[0]["year"] + len(d_map):
        raise ValueError(f"Nepal year out of range, Year: {year}")

    # Validate month
    if month < 1 or month > 12:
        raise ValueError("Invalid Nepali month must be between 1 - 12")

    # Validate day
    days_in_month = d_map[year - d_map[0]["year"]]["days"][month - 1]
    if day < 1 or day > days_in_month:
        raise ValueError(
            f"Invalid Nepali date must be between 1 - {days_in_month} in {year}-{month}"
        )

    return year, month - 1, day


# -----------------------------------------------------------------------------------
# NepaliDate Class
# -----------------------------------------------------------------------------------
class NepaliDate:
    """
    Represents a date in the Nepali (Bikram Sambat) calendar.

    This class provides functionality to:
        - Convert between Nepali and Gregorian dates
        - Parse Nepali date strings
        - Format Nepali dates using custom format strings
        - Retrieve the equivalent Gregorian date

    Internally, Nepali months are **stored as 0-indexed** for calculations
    but displayed as **1-indexed** when converted to strings.

    Attributes:
        timestamp (datetime):
            Equivalent Gregorian datetime.
        year (int):
            Nepali year (Bikram Sambat).
        month (int):
            Nepali month (0-indexed internally).
        day (int):
            Nepali day of the month.
    """

    def __init__(
        self,
        year_or_date: Optional[Union[datetime, "NepaliDate", int, str]] = None,
        month: Optional[int] = None,
        day: Optional[int] = None,
    ):
        """
        Initialize a NepaliDate instance.

        The constructor supports multiple input types:

        - No arguments → current date
        - Gregorian datetime
        - Another NepaliDate instance
        - Nepali date string
        - Nepali year, month, day integers
        - Unix timestamp in milliseconds

        Args:
            year_or_date:
                Can be:
                - datetime → Gregorian date
                - NepaliDate → copy constructor
                - str → Nepali date string
                - int → timestamp or Nepali year
            month (int, optional):
                Nepali month (1–12 when provided externally).
            day (int, optional):
                Nepali day of month.

        Raises:
            ValueError:
                If the argument combination is invalid.
        """
        self.timestamp: datetime
        self.year: int
        self.month: int
        self.day: int

        # Initialize based on type of input
        if year_or_date is None:
            self.set_english_date(datetime.now(timezone.utc))
        elif isinstance(year_or_date, datetime):
            self.set_english_date(year_or_date)
        elif isinstance(year_or_date, NepaliDate):
            if year_or_date.get_constants() is self.get_constants():
                self.timestamp = year_or_date.timestamp
                self.year = year_or_date.year
                self.month = year_or_date.month
                self.day = year_or_date.day
            else:
                # Different calendar: recompute from the instant instead of trusting foreign fields.
                self.set_english_date(year_or_date.timestamp)
        elif isinstance(year_or_date, str):
            self.set(*_parse(year_or_date, self.get_constants()["dateMap"]))
        elif isinstance(year_or_date, int) and month is not None and day is not None:
            self.set(year_or_date, month, day)
        elif isinstance(year_or_date, int):
            self.set_english_date(_utc_from_ms(year_or_date))
        else:
            raise ValueError("Invalid argument syntax")

    @classmethod
    def constants(cls) -> Mapping[str, Any]:
        """
        Extension point: override in a subclass to plug in your own calendar data.

        Return the same dict every time (a module-level or class-level object, not a fresh
        literal), ideally one built with ``define_constants()``. The data is validated and
        snapshotted the first time it is used; to change the calendar later, return a
        different object.

        Example:
            >>> class MyNepaliDate(NepaliDate):
            ...     @classmethod
            ...     def constants(cls):
            ...         return MY_CONSTANTS
        """
        return BUNDLED_CONSTANTS

    @classmethod
    def get_constants(cls) -> ProcessedNepaliConstants:
        """
        Return the validated, read-only calendar data this class works with.

        Cheap to call: the result is cached per constants object. Works on the class and on
        instances.

        Raises:
            ValueError: If the subclass supplies invalid constants.
        """
        raw = cls.constants()
        if raw is BUNDLED_CONSTANTS:
            return BUNDLED_CONSTANTS

        key = id(raw)
        hit = _PROCESSED_CACHE.get(key)
        if hit is not None and hit[0] is raw:
            return hit[1]

        processed = process_constants(raw)
        _PROCESSED_CACHE[key] = (raw, processed)
        if len(_PROCESSED_CACHE) > _PROCESSED_CACHE_SIZE:
            _PROCESSED_CACHE.popitem(last=False)
        return processed

    # -----------------------------------------------------------------------------------
    # Conversion from Gregorian date
    # -----------------------------------------------------------------------------------
    def set_english_date(self, date: datetime) -> None:
        """
        Convert a Gregorian datetime to a Nepali date.

        Updates the object's internal Nepali date fields
        (`year`, `month`, `day`) as well as the stored timestamp.

        Args:
            date (datetime):
                Gregorian date to convert. Aware datetimes are converted to UTC; naive ones
                are taken as UTC.

        Example:
            >>> nd = NepaliDate()
            >>> nd.set_english_date(datetime(2023, 4, 14))
        """
        date = _as_utc(date)
        year, month, day = _to_fields(self.get_constants(), date)

        self.timestamp = date
        self.year = year
        self.month = month
        self.day = day

    @classmethod
    def _today_fields(cls) -> Tuple[int, int, int]:
        return _to_fields(cls.get_constants(), datetime.now(timezone.utc))

    @classmethod
    def _construct(cls, year: int, month: int, day: int) -> "NepaliDate":
        # The class helpers have no instance to copy and so must go through the subclass
        # constructor. One with other parameters would give a wrong date, so check it.
        date = cls(year, month, day)
        if (date.year, date.month, date.day) != (year, month, day):
            raise TypeError(
                f"{cls.__name__} must accept the NepaliDate constructor arguments "
                "(year, month, day) to use this class method"
            )
        return date

    def _with_date(self, year: int, month: int, day: int) -> "NepaliDate":
        """Copy this instance and move the copy to another Nepali date."""
        result = self.clone()
        result.set(year, month, day)
        return result

    def _with_date_and_time(self, year: int, month: int, day: int) -> "NepaliDate":
        """Like `_with_date`, but keep the time of day of this instance."""
        result = self._with_date(year, month, day)
        days = self._day_number(result) - self._day_number(self)
        result.timestamp = self.timestamp + timedelta(days=days)
        return result

    def _day_number(self, date: "NepaliDate") -> int:
        """Count whole days on this calendar's wall clock, ignoring the time of day."""
        return (date.get_time() + self.get_constants()["utcOffsetMs"]) // MS_PER_DAY

    # -----------------------------------------------------------------------------------
    # Set Nepali date manually
    # -----------------------------------------------------------------------------------
    def set(self, year: int, month: int, date: int) -> None:
        """
        Set the Nepali date manually and compute the equivalent
        Gregorian timestamp.

        Args:
            year (int):
                Nepali year.
            month (int):
                Nepali month (0-indexed internally).
            date (int):
                Nepali day.

        Raises:
            ValueError:
                If the year is outside the supported Nepali calendar range.
        """
        c = self.get_constants()
        d_map = c["dateMap"]
        epoch = c["epoch"]

        idx = year + (month // 12) - d_map[0]["year"]
        if idx < 0 or idx >= len(d_map):
            raise ValueError("Nepal year out of range!")

        # Python's modulo is never negative, so month rollover works both ways
        days = days_before_month(d_map[idx], month % 12) + date - 1
        utc_date = _utc_from_ms(
            epoch + days * MS_PER_DAY + day_shift_ms(c["utcOffsetMs"])
        )

        # Set the Gregorian and Nepali date
        self.set_english_date(utc_date)

    # -----------------------------------------------------------------------------------
    # Date Formatting
    # -----------------------------------------------------------------------------------
    def format(self, format_str: str) -> str:
        """
        Format the Nepali date using a custom format string.

        Formatting tokens are interpreted by the `format_date` helper.

        Args:
            format_str (str):
                Format pattern such as `"YYYY/MM/DD"`.

        Returns:
            str:
                Formatted Nepali date string.

        Example:
            >>> nd = NepaliDate("2080-01-01")
            >>> nd.format("YYYY/MM/DD")
            '2080/01/01'
        """
        return format_date(self, format_str)

    def clone(self) -> "NepaliDate":
        """
        Create a copy of the current NepaliDate instance.

        The copy is made without calling the constructor, so subclasses may have any
        constructor and keep their extra attributes. Every method that returns a new date
        builds on this one. Define ``__copy__`` if your subclass needs special copying.

        Returns:
            NepaliDate: A new instance with the same date and time.
        """
        return copy.copy(self)

    # -----------------------------------------------------------------------------------
    # String Representation
    # -----------------------------------------------------------------------------------
    def __str__(self) -> str:
        """
        Return the Nepali date in `YYYY/MM/DD` format.

        Returns:
            str: Nepali date string.

        Example:
            >>> str(NepaliDate("2080-01-01"))
            '2080/1/1'
        """
        return f"{self.year}/{self.month + 1}/{self.day}"

    # -------------------------------------------------------------------------
    # Get Gregorian Date
    # -------------------------------------------------------------------------
    def get_english_date(self) -> datetime:
        """
        Return the Gregorian (English) datetime equivalent of the Nepali date.

        This is the internally stored timestamp generated during
        initialization or when the date was last updated.

        Returns:
            datetime:
                Gregorian datetime corresponding to the Nepali date.

        Example:
            >>> nd = NepaliDate("2080-01-01")
            >>> nd.get_english_date()
            datetime.datetime(2023, 4, 14, tzinfo=datetime.timezone.utc)
        """
        return self.timestamp

    # -------------------------------------------------------------------------
    # Parse Nepali Date String
    # -------------------------------------------------------------------------
    def parse(self, date_string: str) -> None:
        """
        Parse a Nepali date string and update the current instance.

        Args:
            date_string (str): Nepali date string (e.g., "2080-01-15").

        Raises:
            ValueError: If the date string format is invalid or out of range.
        """
        self.set(*_parse(date_string, self.get_constants()["dateMap"]))

    # -------------------------------------------------------------------------
    # Get Year
    # -------------------------------------------------------------------------
    def get_year(self) -> int:
        """
        Return the Nepali year (Bikram Sambat).

        Returns:
            int: Nepali year.
        """
        return self.year

    # -------------------------------------------------------------------------
    # Get Month
    # -------------------------------------------------------------------------
    def get_month(self) -> int:
        """
        Return the Nepali month (0-indexed internally).

        Returns:
            int: Nepali month index (0-11).
        """
        return self.month

    # -------------------------------------------------------------------------
    # Get Day of Week
    # -------------------------------------------------------------------------
    def get_day(self) -> int:
        """
        Return the day of the week (0-6, where 0 is Sunday), matching the
        indexing used by ``week_en``/``week_np`` and the NodeJS/PHP ports.

        ``datetime.weekday()`` is Monday-indexed (0=Monday), so it is
        remapped here to the Sunday-indexed convention shared by the other
        language ports.

        Returns:
            int: Day of the week index (0=Sunday .. 6=Saturday).
        """
        utc_offset_ms = self.get_constants()["utcOffsetMs"]
        nepal_time = self.timestamp + timedelta(milliseconds=utc_offset_ms)
        return (nepal_time.weekday() + 1) % 7

    # -------------------------------------------------------------------------
    # Get Day of Month
    # -------------------------------------------------------------------------
    def get_date(self) -> int:
        """
        Return the Nepali day of the month.

        Returns:
            int: Day of the month (1-32).
        """
        return self.day

    # -------------------------------------------------------------------------
    # Get Hours
    # -------------------------------------------------------------------------
    def get_hours(self) -> int:
        """
        Return the hour of the day (0-23).

        Returns:
            int: Hour of the day.
        """
        utc_offset_ms = self.get_constants()["utcOffsetMs"]
        nepal_time = self.timestamp + timedelta(milliseconds=utc_offset_ms)
        return nepal_time.hour

    # -------------------------------------------------------------------------
    # Get Minutes
    # -------------------------------------------------------------------------
    def get_minutes(self) -> int:
        """
        Return the minutes (0-59).

        Returns:
            int: Minutes.
        """
        utc_offset_ms = self.get_constants()["utcOffsetMs"]
        nepal_time = self.timestamp + timedelta(milliseconds=utc_offset_ms)
        return nepal_time.minute

    # -------------------------------------------------------------------------
    # Get Seconds
    # -------------------------------------------------------------------------
    def get_seconds(self) -> int:
        """
        Return the seconds (0-59).

        Returns:
            int: Seconds.
        """
        utc_offset_ms = self.get_constants()["utcOffsetMs"]
        nepal_time = self.timestamp + timedelta(milliseconds=utc_offset_ms)
        return nepal_time.second

    # -------------------------------------------------------------------------
    # Get Milliseconds
    # -------------------------------------------------------------------------
    def get_milliseconds(self) -> int:
        """
        Return the milliseconds (0-999).

        Returns:
            int: Milliseconds.
        """
        return self.timestamp.microsecond // 1000

    # -------------------------------------------------------------------------
    # Get Time
    # -------------------------------------------------------------------------
    def get_time(self) -> int:
        """
        Return the timestamp in Unix epoch milliseconds.

        Returns:
            int: Timestamp in milliseconds.
        """
        ts = _as_utc(self.timestamp).replace(tzinfo=timezone.utc)
        return (ts - _UNIX_EPOCH) // timedelta(milliseconds=1)

    # -------------------------------------------------------------------------
    # Set Year
    # -------------------------------------------------------------------------
    def set_year(self, year: int) -> None:
        """
        Set the Nepali year.

        Args:
            year (int): New Nepali year.
        """
        self.set(year, self.month, self.day)

    # -------------------------------------------------------------------------
    # Set Month
    # -------------------------------------------------------------------------
    def set_month(self, month: int) -> None:
        """
        Set the Nepali month.

        Args:
            month (int): New Nepali month (0-11).
        """
        self.set(self.year, month, self.day)

    # -------------------------------------------------------------------------
    # Set Day of Month
    # -------------------------------------------------------------------------
    def set_date(self, day: int) -> None:
        """
        Set the Nepali day of the month.

        Args:
            day (int): New Nepali day of the month (1-32).
        """
        self.set(self.year, self.month, day)

    # -------------------------------------------------------------------------
    # Add Days
    # -------------------------------------------------------------------------
    def add_days(self, days: int) -> "NepaliDate":
        """
        Add the specified number of days to the current Nepali date.

        Args:
            days (int): Number of days to add (can be negative).

        Returns:
            NepaliDate: A new NepaliDate instance with the added days.
        """
        new_timestamp = self.timestamp + timedelta(days=days)
        result = self.clone()
        result.set_english_date(new_timestamp)
        return result

    # -------------------------------------------------------------------------
    # Add Months
    # -------------------------------------------------------------------------
    def add_months(self, months: int) -> "NepaliDate":
        """
        Add the specified number of months to the current Nepali date, keeping the time of day.

        If the target month has fewer days than the current day,
        the day is capped at the last day of the target month.

        Args:
            months (int): Number of months to add (can be negative).

        Returns:
            NepaliDate: A new NepaliDate instance with the added months.

        Raises:
            ValueError: If the resulting date is outside the supported range.
        """
        new_year = self.year
        new_month = self.month + months

        new_year += new_month // 12
        new_month = new_month % 12

        if new_month < 0:
            new_month += 12
            new_year -= 1

        d_map = self.get_constants()["dateMap"]
        year_index = new_year - d_map[0]["year"]

        if year_index < 0 or year_index >= len(d_map):
            raise ValueError("Resulting date is out of supported range")

        days_in_new_month = d_map[year_index]["days"][new_month]

        new_day = min(self.day, days_in_new_month)

        return self._with_date_and_time(new_year, new_month, new_day)

    # -------------------------------------------------------------------------
    # Add Years
    # -------------------------------------------------------------------------
    def add_years(self, years: int) -> "NepaliDate":
        """
        Add the specified number of years to the current Nepali date, keeping the time of day.

        If the current day/month does not exist in the target year
        (e.g., leap day), the day is capped.

        Args:
            years (int): Number of years to add (can be negative).

        Returns:
            NepaliDate: A new NepaliDate instance with the added years.

        Raises:
            ValueError: If the resulting date is outside the supported range.
        """
        new_year = self.year + years
        d_map = self.get_constants()["dateMap"]

        if new_year < d_map[0]["year"] or new_year >= d_map[0]["year"] + len(d_map):
            raise ValueError("Resulting date is out of supported range")

        year_index = new_year - d_map[0]["year"]

        days_in_new_year_month = d_map[year_index]["days"][self.month]
        new_day = min(self.day, days_in_new_year_month)

        return self._with_date_and_time(new_year, self.month, new_day)

    # -------------------------------------------------------------------------
    # Minimum Date
    # -------------------------------------------------------------------------
    @classmethod
    def minimum(cls) -> datetime:
        """
        Return the earliest Gregorian date supported by the Nepali calendar.

        Returns:
            datetime: Minimum supported Gregorian date.
        """
        c = cls.get_constants()
        return _utc_from_ms(c["epoch"] + day_shift_ms(c["utcOffsetMs"]))

    # -------------------------------------------------------------------------
    # Maximum Date
    # -------------------------------------------------------------------------
    @classmethod
    def maximum(cls) -> datetime:
        """
        Return the latest Gregorian date supported by the Nepali calendar.

        Returns:
            datetime: Maximum supported Gregorian date.
        """
        c = cls.get_constants()
        d_map = c["dateMap"]
        last_day = c["epoch"] + (d_map[-1]["daysTillNow"] - 1) * MS_PER_DAY
        return _utc_from_ms(last_day + day_shift_ms(c["utcOffsetMs"]))

    # -------------------------------------------------------------------------
    # Days in Month
    # -------------------------------------------------------------------------
    def days_in_month(self) -> int:
        """
        Return the number of days in the current Nepali month.

        Returns:
            int: Number of days in the month.
        """
        d_map = self.get_constants()["dateMap"]
        year_index = self.year - d_map[0]["year"]
        return d_map[year_index]["days"][self.month]

    # -------------------------------------------------------------------------
    # Is Leap Year
    # -------------------------------------------------------------------------
    def is_leap_year(self) -> bool:
        """
        Check if the current Nepali year is a leap year (366 days or more).

        Returns:
            bool: True if it is a leap year, False otherwise.
        """
        d_map = self.get_constants()["dateMap"]
        year_index = self.year - d_map[0]["year"]
        return d_map[year_index]["totalDays"] >= 366

    # -------------------------------------------------------------------------
    # Get Weeks in Month
    # -------------------------------------------------------------------------
    def get_weeks_in_month(self) -> int:
        """
        Calculate the number of weeks in the current Nepali month.

        Returns:
            int: Number of weeks.
        """
        first_day = self._with_date(self.year, self.month, 1)
        first_day_of_week = first_day.get_day()
        total_days = self.days_in_month()
        return math.ceil((total_days + first_day_of_week) / 7)

    # -------------------------------------------------------------------------
    # Difference between two dates
    # -------------------------------------------------------------------------
    def diff(self, date: "NepaliDate", unit: str) -> int:
        """
        Calculate the difference between two dates in the specified unit.

        Only the calendar dates count, not the time of day.

        Args:
            date (NepaliDate): Date to compare with.
            unit (str): Unit for the difference ('day', 'month', or 'year').

        Returns:
            int: Difference value in the specified unit.

        Raises:
            ValueError: If an invalid unit is provided.
        """
        if unit == "day":
            return self._day_number(self) - self._day_number(date)

        elif unit == "month":
            year_diff = self.year - date.year
            month_diff = self.month - date.month
            return year_diff * 12 + month_diff

        elif unit == "year":
            return self.year - date.year

        else:
            raise ValueError("Invalid unit for diff calculation")

    # -------------------------------------------------------------------------
    # Start of Day
    # -------------------------------------------------------------------------
    def start_of_day(self) -> "NepaliDate":
        """
        Return a new NepaliDate instance representing the start of the current day.

        Returns:
            NepaliDate: New instance set to 00:00:00.
        """
        c = self.get_constants()
        nepal_offset_ms = c["utcOffsetMs"]
        result = self.clone()
        utc_ms = self.get_time()
        nepal_ms = utc_ms + nepal_offset_ms
        nepal_day_start_ms = (nepal_ms // 86400000) * 86400000
        true_ms = nepal_day_start_ms - nepal_offset_ms
        result.timestamp = _utc_from_ms(true_ms)
        return result

    # -------------------------------------------------------------------------
    # End of Day
    # -------------------------------------------------------------------------
    def end_of_day(self) -> "NepaliDate":
        """
        Return a new NepaliDate instance representing the end of the current day.

        Returns:
            NepaliDate: New instance set to 23:59:59.999.
        """
        c = self.get_constants()
        nepal_offset_ms = c["utcOffsetMs"]
        result = self.clone()
        utc_ms = self.get_time()
        nepal_ms = utc_ms + nepal_offset_ms
        nepal_day_start_ms = (nepal_ms // 86400000) * 86400000
        true_ms = nepal_day_start_ms + 86400000 - 1 - nepal_offset_ms
        result.timestamp = _utc_from_ms(true_ms)
        return result

    # -------------------------------------------------------------------------
    # Start of Week
    # -------------------------------------------------------------------------
    def start_of_week(self, start_of_week: int = 0) -> "NepaliDate":
        """
        Return a new NepaliDate instance representing the start of the week.

        Args:
            start_of_week (int): Day to consider as start of week (0-6, default 0 for Monday).

        Returns:
            NepaliDate: New instance set to the first day of the week.

        Raises:
            ValueError: If start_of_week is not between 0 and 6.
        """
        if start_of_week < 0 or start_of_week > 6:
            raise ValueError("start_of_week mush be an integer between 0 and 6")

        current_day = self.get_day()
        day_to_subtract = (current_day - start_of_week + 7) % 7
        result = self.clone().start_of_day()
        result = result.add_days(-day_to_subtract)
        return result

    # -------------------------------------------------------------------------
    # End of Week
    # -------------------------------------------------------------------------
    def end_of_week(self, start_of_week: int = 0) -> "NepaliDate":
        """
        Return a new NepaliDate instance representing the end of the week.

        Args:
            start_of_week (int): Day to consider as start of week (0-6).

        Returns:
            NepaliDate: New instance set to the last day of the week.
        """
        if start_of_week < 0 or start_of_week > 6:
            raise ValueError("start_of_week mush be an integer between 0 and 6")

        week_start = self.start_of_week(start_of_week)
        return week_start.add_days(6).end_of_day()

    # -------------------------------------------------------------------------
    # Start of Month
    # -------------------------------------------------------------------------
    def start_of_month(self) -> "NepaliDate":
        """
        Return a new NepaliDate instance representing the start of the current month.

        Returns:
            NepaliDate: New instance set to the 1st day of the month.
        """
        return self._with_date(self.year, self.month, 1).start_of_day()

    # -------------------------------------------------------------------------
    # End of Month
    # -------------------------------------------------------------------------
    def end_of_month(self) -> "NepaliDate":
        """
        Return a new NepaliDate instance representing the end of the current month.

        Returns:
            NepaliDate: New instance set to the last day of the month.
        """
        return self._with_date(self.year, self.month, self.days_in_month()).end_of_day()

    # -------------------------------------------------------------------------
    # Start of Year
    # -------------------------------------------------------------------------
    def start_of_year(self) -> "NepaliDate":
        """
        Return a new NepaliDate instance representing the start of the current year.

        Returns:
            NepaliDate: New instance set to the 1st day of the first month (Baisakh).
        """
        return self._with_date(self.year, 0, 1).start_of_day()

    # -------------------------------------------------------------------------
    # End of Year
    # -------------------------------------------------------------------------
    def end_of_year(self) -> "NepaliDate":
        """
        Return a new NepaliDate instance representing the end of the current year.

        Returns:
            NepaliDate: New instance set to the last day of the last month (Chaitra).
        """
        d_map = self.get_constants()["dateMap"]
        year_index = self.year - d_map[0]["year"]
        days_in_chaitra = d_map[year_index]["days"][11]
        return self._with_date(self.year, 11, days_in_chaitra).end_of_day()

    # -------------------------------------------------------------------------
    # Get Month Name
    # -------------------------------------------------------------------------
    @classmethod
    def get_month_name(
        cls, month: int, short: bool = False, nepali: bool = False
    ) -> str:
        """
        Return the name of the specified Nepali month.

        Args:
            month (int): Month index (0-11).
            short (bool): If True, return the short form of the month name.
            nepali (bool): If True, return the name in Nepali script.

        Returns:
            str: Month name.

        Raises:
            ValueError: If the month index is invalid.
        """
        if month < 0 or month > 11:
            raise ValueError("Invalid month index, must be between 0-11")

        c = cls.get_constants()
        if nepali:
            return c["monthShortNp"][month] if short else c["monthNp"][month]
        return c["monthShortEn"][month] if short else c["monthEn"][month]

    # -------------------------------------------------------------------------
    # Get Day Name
    # -------------------------------------------------------------------------
    @classmethod
    def get_day_name(cls, day: int, short: bool = False, nepali: bool = False) -> str:
        """
        Return the name of the specified day of the week.

        Args:
            day (int): Day index (0-6, where 0 is Sunday).
            short (bool): If True, return the short form of the day name.
            nepali (bool): If True, return the name in Nepali script.

        Returns:
            str: Day name.

        Raises:
            ValueError: If the day index is invalid.
        """
        if day < 0 or day > 6:
            raise ValueError("Invalid day index, must be between 0-6")

        c = cls.get_constants()
        if nepali:
            return c["weekShortNp"][day] if short else c["weekNp"][day]
        return c["weekShortEn"][day] if short else c["weekEn"][day]

    # -------------------------------------------------------------------------
    # Is Valid
    # -------------------------------------------------------------------------
    @classmethod
    def is_valid(cls, year: int, month: int, date: int) -> bool:
        """
        Check if the specified Nepali date is valid.

        Args:
            year (int): Nepali year.
            month (int): Nepali month index (0-11).
            date (int): Nepali day of the month.

        Returns:
            bool: True if the date is valid within the supported range.
        """
        return _is_valid_in(cls.get_constants()["dateMap"], year, month, date)

    # -------------------------------------------------------------------------
    # Is Current Valid
    # -------------------------------------------------------------------------
    def is_valid_instance(self) -> bool:
        """
        Check if the current NepaliDate instance contains a valid date.

        Returns:
            bool: True if valid, False otherwise.
        """
        d_map = self.get_constants()["dateMap"]
        return _is_valid_in(d_map, self.year, self.month, self.day)

    # -------------------------------------------------------------------------
    # Get Calendar Days
    # -------------------------------------------------------------------------
    @classmethod
    def get_calendar_days(cls, year: int, month: int) -> Dict[str, Any]:
        """
        Generate calendar grid days including leading/trailing days
        from adjacent months to fill a 6-week (42-cell) grid.
        """
        c = cls.get_constants()
        d_map = c["dateMap"]
        if not _is_valid_in(d_map, year, month, 1):
            raise ValueError("Invalid year or month")

        min_year = d_map[0]["year"]
        max_year = min_year + len(d_map)

        year_index = year - min_year
        first_day_ms = (
            c["epoch"] + days_before_month(d_map[year_index], month) * MS_PER_DAY
        )
        first_day_of_week = (_utc_from_ms(first_day_ms).weekday() + 1) % 7
        days_in_month = d_map[year_index]["days"][month]

        prev_month = month - 1
        prev_year = year
        if prev_month < 0:
            prev_month = 11
            prev_year -= 1

        next_month = month + 1
        next_year = year
        if next_month > 11:
            next_month = 0
            next_year += 1

        prev_days = []
        if prev_year >= min_year and first_day_of_week > 0:
            prev_idx = prev_year - min_year
            days_in_prev = d_map[prev_idx]["days"][prev_month]
            prev_days = list(
                range(days_in_prev - first_day_of_week + 1, days_in_prev + 1)
            )

        current_days = list(range(1, days_in_month + 1))

        remaining = 42 - first_day_of_week - len(current_days)
        next_days = []
        if next_year < max_year and remaining > 0:
            next_days = list(range(1, remaining + 1))

        has_prev = prev_year >= min_year
        has_next = next_year < max_year

        return {
            "prev_remaining_days": first_day_of_week,
            "prev_month": {
                "year": prev_year if has_prev else 0,
                "month": prev_month if has_prev else 0,
                "days": prev_days,
            },
            "current_month": {"year": year, "month": month, "days": current_days},
            "next_month": {
                "year": next_year if has_next else 0,
                "month": next_month if has_next else 0,
                "days": next_days,
            },
            "remaining_days": remaining,
        }

    # -------------------------------------------------------------------------
    # Is After the Date
    # -------------------------------------------------------------------------
    def is_after(self, date: "NepaliDate") -> bool:
        """
        Check if this date comes after the specified date.

        Args:
            date (NepaliDate): Date to compare with.

        Returns:
            bool: True if this date is strictly after the specified date.
        """
        return self.timestamp > date.timestamp

    # -------------------------------------------------------------------------
    # Is Before the Date
    # -------------------------------------------------------------------------
    def is_before(self, date: "NepaliDate") -> bool:
        """
        Check if this date comes before the specified date.

        Args:
            date (NepaliDate): Date to compare with.

        Returns:
            bool: True if this date is strictly before the specified date.
        """
        return self.timestamp < date.timestamp

    # -------------------------------------------------------------------------
    # Is Equal to the Date
    # -------------------------------------------------------------------------
    def is_equal(self, date: "NepaliDate") -> bool:
        """
        Check if this date is equal to the specified date.

        Args:
            date (NepaliDate): Date to compare with.

        Returns:
            bool: True if both instances represent the same year, month, and day.
        """
        return self == date

    # -------------------------------------------------------------------------
    # Is Same as the Date
    # -------------------------------------------------------------------------
    def is_same(self, date: "NepaliDate", unit: str) -> bool:
        """
        Check if this date is the same as another date within a specified unit.

        Args:
            date (NepaliDate): Date to compare with.
            unit (str): Unit for comparison ('year', 'month', or 'day').

        Returns:
            bool: True if they are the same within the specified unit.

        Raises:
            ValueError: If an invalid unit is provided.
        """
        if unit == "year":
            return self.year == date.year
        elif unit == "month":
            return self.year == date.year and self.month == date.month
        elif unit == "day":
            return self.is_equal(date)
        else:
            raise ValueError("Invalid unit for same check")

    # -------------------------------------------------------------------------
    # Get Quarter
    # -------------------------------------------------------------------------
    def current_quarter_dates(self) -> Dict[str, "NepaliDate"]:
        """
        Return the start and end dates for a specific quarter of the current year.

        Returns:
            Dict[str, NepaliDate]: Dictionary with 'start' and 'end' keys.

        Raises:
            ValueError: If the quarter is invalid.
        """
        return self.__class__.get_quarter(self.current_quarter(), self.year)

    # -------------------------------------------------------------------------
    # Get Quarter by Year
    # -------------------------------------------------------------------------
    @classmethod
    def get_quarter(
        cls, quarter: int, year: Optional[int] = None
    ) -> Dict[str, "NepaliDate"]:
        """
        Return the start and end dates for a specific quarter and year.

        Args:
            quarter (int): Quarter number (1-4).
            year (int, optional): Nepali year.

        Returns:
            Dict[str, NepaliDate]: Dictionary with 'start' and 'end' keys.

        Raises:
            ValueError: If quarter or year is invalid.
        """
        if quarter < 1 or quarter > 4 or not isinstance(quarter, int):
            raise ValueError("Invalid quarter, must be between 1-4")

        nepali_year = year if year is not None else cls._today_fields()[0]
        start_month = (quarter - 1) * 3

        start = cls._construct(nepali_year, start_month, 1).start_of_day()
        end = start.add_months(2).end_of_month()

        return {"start": start, "end": end}

    # -------------------------------------------------------------------------
    # Get Current Quarter
    # -------------------------------------------------------------------------
    def current_quarter(self) -> int:
        """
        Return the quarter number (1-4) for the current date.

        Returns:
            int: Current quarter number.
        """
        return self.month // 3 + 1

    # -------------------------------------------------------------------------
    # Get Quarters
    # -------------------------------------------------------------------------
    def current_year_quarters(self) -> Dict[str, Dict[str, "NepaliDate"]]:
        """
        Return the dates for all four quarters of the current year.

        Returns:
            Dict[str, Dict[str, NepaliDate]]: A dictionary containing start/end for each quarter.
        """
        return self.__class__.get_quarters(self.year)

    # -------------------------------------------------------------------------
    # Get Quarters by Year
    # -------------------------------------------------------------------------
    @classmethod
    def get_quarters(
        cls, year: Optional[int] = None
    ) -> Dict[str, Dict[str, "NepaliDate"]]:
        """
        Return the dates for all four quarters of a specified year.

        Args:
            year (int, optional): Nepali year.

        Returns:
            Dict[str, Dict[str, NepaliDate]]: Dictionary mapping Q1-Q4 to their dates.

        Raises:
            ValueError: If the year is invalid.
        """
        nepali_year = year if year is not None else cls._today_fields()[0]

        return {
            "Q1": cls.get_quarter(1, nepali_year),
            "Q2": cls.get_quarter(2, nepali_year),
            "Q3": cls.get_quarter(3, nepali_year),
            "Q4": cls.get_quarter(4, nepali_year),
        }

    # -------------------------------------------------------------------------
    # Get Current Fiscal Year
    # -------------------------------------------------------------------------
    @classmethod
    def current_fiscal_year(cls) -> int:
        """
        Return the current Nepali fiscal year.

        The fiscal year typically starts in Shrawan (Month 4, but here indexed).

        Returns:
            int: The starting year of the current fiscal year.
        """
        year, month, _ = cls._today_fields()
        return year - 1 if month < 3 else year

    # -------------------------------------------------------------------------
    # Get Fiscal Year Quarter
    # -------------------------------------------------------------------------
    @classmethod
    def get_fiscal_quarter(
        cls, quarter: int, fiscal_year: Optional[int] = None
    ) -> Dict[str, "NepaliDate"]:
        """
        Return the start and end dates for a specific fiscal year quarter.

        Args:
            quarter (int): Quarter number (1-4).
            fiscal_year (int, optional): The fiscal year. Defaults to current.

        Returns:
            Dict[str, NepaliDate]: Dictionary with 'start' and 'end' keys.

        Raises:
            ValueError: If the quarter is invalid.
        """
        if quarter < 1 or quarter > 4 or not isinstance(quarter, int):
            raise ValueError("Quarter must be an integer between 1 and 4")

        current_fiscal_year = fiscal_year or cls.current_fiscal_year()

        start_year = current_fiscal_year
        start_month = (quarter - 1) * 3 + 3

        if quarter == 4:
            start_year = current_fiscal_year + 1
            start_month = 0

        if start_month > 11:
            start_year += 1
            start_month -= 12

        end_month = start_month + 2
        end_year = start_year

        if end_month > 11:
            end_year += 1
            end_month -= 12

        start = cls._construct(start_year, start_month, 1).start_of_day()
        end = cls._construct(end_year, end_month, 1).end_of_month()

        return {"start": start, "end": end}

    # -------------------------------------------------------------------------
    # Get Current Fiscal Year Quarter
    # -------------------------------------------------------------------------
    def fiscal_quarter(self) -> int:
        """
        Return the fiscal year quarter number (1-4) for the current date.

        Returns:
            int: Fiscal quarter number.
        """
        month = self.get_month()

        if 3 <= month <= 5:
            return 1
        if 6 <= month <= 8:
            return 2
        if 9 <= month <= 11:
            return 3
        return 4

    # -------------------------------------------------------------------------
    # Get Current Fiscal Year Quarter Dates
    # -------------------------------------------------------------------------
    def fiscal_quarter_dates(self) -> Dict[str, "NepaliDate"]:
        """
        Return the start and end dates of the fiscal year quarter that contains this date.

        Returns:
            Dict[str, NepaliDate]: Dictionary with 'start' and 'end' keys.
        """
        current_quarter = self.fiscal_quarter()
        # Fiscal quarters match calendar quarters: Q4 is Baisakh to Ashadh of this same BS year.
        start_month = 0 if current_quarter == 4 else current_quarter * 3
        return {
            "start": self._with_date(self.year, start_month, 1).start_of_day(),
            "end": self._with_date(self.year, start_month + 2, 1).end_of_month(),
        }

    # -------------------------------------------------------------------------
    # Get Fiscal Year Quarters
    # -------------------------------------------------------------------------
    @classmethod
    def get_fiscal_quarters(
        cls,
        fiscal_year: Optional[int] = None,
    ) -> Dict[str, Dict[str, "NepaliDate"]]:
        """
        Return the start and end dates for all four quarters of a fiscal year.

        Args:
            fiscal_year (int, optional): The fiscal year. Defaults to current.

        Returns:
            Dict[str, Dict[str, NepaliDate]]: Dictionary mapping Q1-Q4 to their dates.
        """
        year = fiscal_year or cls.current_fiscal_year()

        return {
            "Q1": cls.get_fiscal_quarter(1, year),
            "Q2": cls.get_fiscal_quarter(2, year),
            "Q3": cls.get_fiscal_quarter(3, year),
            "Q4": cls.get_fiscal_quarter(4, year),
        }

    # -------------------------------------------------------------------------
    # Comparison operators — pythonic, enables sorting and direct comparison
    # -------------------------------------------------------------------------

    # -------------------------------------------------------------------------
    # Equal to operator
    # -------------------------------------------------------------------------
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, NepaliDate):
            return NotImplemented
        return (
            self.year == other.year
            and self.month == other.month
            and self.day == other.day
        )

    # Dates can be changed in place (set(), parse(), ...), so like other mutable types they are
    # deliberately unhashable. Use str(date) or date.get_time() as a set member or dict key.
    __hash__ = None  # type: ignore[assignment]

    # -------------------------------------------------------------------------
    # Less than operator
    # -------------------------------------------------------------------------
    def __lt__(self, other: "NepaliDate") -> bool:
        return self.timestamp < other.timestamp

    # -------------------------------------------------------------------------
    # Greater than operator
    # -------------------------------------------------------------------------
    def __gt__(self, other: "NepaliDate") -> bool:
        return self.timestamp > other.timestamp

    # -------------------------------------------------------------------------
    # Representation operator
    # -------------------------------------------------------------------------
    def __repr__(self) -> str:
        return f"NepaliDate({self.year}, {self.month}, {self.day})"
