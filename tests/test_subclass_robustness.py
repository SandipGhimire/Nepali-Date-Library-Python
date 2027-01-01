"""Edge cases for subclasses, offsets, time zones and invalid input."""

import random
from datetime import datetime, timedelta, timezone

import pytest

from nepali_date_library import ADtoBS, BStoAD, NepaliDate, define_constants

HOUR = 3_600_000
DAY = 24 * HOUR
NPT = timezone(timedelta(hours=5, minutes=45))


def make_calendar(**overrides):
    constants = define_constants(overrides)

    class Calendar(NepaliDate):
        @classmethod
        def constants(cls):
            return constants

    return Calendar


class Labelled(NepaliDate):
    def __init__(self, label, date):
        super().__init__(date)
        self.label = label


OFFSETS = [-12 * HOUR, -5 * HOUR, -1, -0.5, 0, 20_700_000, DAY - 1, DAY, 30 * HOUR]


@pytest.mark.parametrize("offset", OFFSETS)
def test_any_utc_offset_keeps_the_requested_day(offset):
    cal = make_calendar(utcOffsetMs=offset)
    assert str(cal(2081, 0, 15)) == "2081/1/15"
    assert str(cal("2081-01-15")) == "2081/1/15"
    assert str(cal(1976, 0, 1)) == "1976/1/1"
    assert str(cal(2100, 11, 31)) == "2100/12/31"
    assert str(cal(cal.minimum())) == "1976/1/1"
    assert str(cal(cal.maximum())) == "2100/12/31"
    assert str(cal(2081, 0, 15).add_months(1)) == "2081/2/15"
    assert str(cal(2081, 0, 15).end_of_month()) == "2081/1/31"
    assert cal(2081, 0, 1).get_day() == 6
    assert cal.get_calendar_days(2081, 0) == NepaliDate.get_calendar_days(2081, 0)
    assert BStoAD("2081-01-01", cal) == "2024-04-13"
    assert ADtoBS("2024-04-13", cal) == "2081-01-01"


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2024, 4, 12, 18, 30, tzinfo=NPT),
        datetime(2024, 4, 12, 23, 59, 59, tzinfo=NPT),
        datetime(2024, 4, 13, 0, 0, tzinfo=NPT),
        datetime(2024, 4, 12, 15, 0, tzinfo=timezone(timedelta(hours=-8))),
    ],
)
def test_aware_datetimes_match_the_same_instant_in_utc(moment):
    date = NepaliDate(moment)
    same = NepaliDate(moment.astimezone(timezone.utc))
    assert date == same
    assert date.get_hours() == same.get_hours()
    assert date.get_time() == same.get_time() == round(moment.timestamp() * 1000)
    assert date.start_of_day().get_time() == same.start_of_day().get_time()


def test_nepal_time_evening_stays_on_the_same_day():
    date = NepaliDate(datetime(2024, 4, 12, 18, 30, tzinfo=NPT))
    assert (str(date), date.get_hours(), date.get_minutes()) == ("2080/12/30", 18, 30)


def test_naive_datetimes_are_still_taken_as_utc():
    naive = datetime(2024, 4, 13, 1, 2, 3)
    assert NepaliDate(naive).get_english_date() == naive
    assert NepaliDate(naive) == NepaliDate(naive.replace(tzinfo=timezone.utc))


def test_milliseconds_round_trip_exactly():
    rng = random.Random(1)
    for _ in range(5000):
        ms = rng.randrange(-1_600_000_000_000, 2_300_000_000_000)
        assert NepaliDate(ms).get_time() == ms
        start = NepaliDate(ms).start_of_day().get_time()
        assert (start + 20_700_000) % DAY == 0
        assert NepaliDate(ms).end_of_day().get_time() == start + DAY - 1


def test_equality_with_other_types_is_false():
    date = NepaliDate(2081, 0, 1)
    assert (date == None) is False  # noqa: E711
    assert date != "2081/1/1"
    assert date in [None, "x", NepaliDate(2081, 0, 1)]


def test_dates_are_mutable_and_so_unhashable():
    with pytest.raises(TypeError, match="unhashable"):
        hash(NepaliDate(2081, 0, 1))


def test_is_valid_rejects_fractions():
    assert not NepaliDate.is_valid(2081, 0.5, 1)
    assert not NepaliDate.is_valid(2081, 0, 1.5)
    with pytest.raises(ValueError, match="Invalid year or month"):
        NepaliDate.get_calendar_days(2081, 0.5)


def test_failed_set_leaves_the_date_untouched():
    date = NepaliDate(2081, 0, 1)
    before = date.get_time()
    with pytest.raises(ValueError):
        date.set(2100, 11, 40)
    assert (str(date), date.get_time()) == ("2081/1/1", before)


def test_subclass_with_its_own_constructor():
    date = Labelled("x", datetime(2024, 4, 13, tzinfo=timezone.utc))
    cases = {
        "2081/1/1": [
            date.clone(),
            date.start_of_day(),
            date.end_of_day(),
            date.end_of_week(),
            date.start_of_month(),
            date.start_of_year(),
        ],
        "2081/1/2": [date.add_days(1)],
        "2081/2/1": [date.add_months(1)],
        "2082/1/1": [date.add_years(1)],
        "2080/12/25": [date.start_of_week()],
        "2081/1/31": [date.end_of_month()],
        "2081/12/31": [date.end_of_year()],
    }
    for expected, results in cases.items():
        for result in results:
            assert type(result) is Labelled
            assert result.label == "x"
            assert str(result) == expected
    assert date.get_weeks_in_month() == 6
    assert str(date) == "2081/1/1"
    assert Labelled.current_fiscal_year() == NepaliDate.current_fiscal_year()
    assert Labelled.get_calendar_days(2081, 0) == NepaliDate.get_calendar_days(2081, 0)


def test_class_helpers_never_return_a_wrong_date_silently():
    class Ignores(NepaliDate):
        def __init__(self, *args):
            super().__init__(2070, 0, 1)

    with pytest.raises(TypeError, match="must accept the NepaliDate constructor"):
        Ignores.get_quarter(1, 2081)


@pytest.mark.parametrize(
    "value, start, end",
    [
        ("2080-01-05", "2080/1/1", "2080/3/31"),
        ("2081-05-15", "2081/4/1", "2081/6/30"),
        ("2081-07-01", "2081/7/1", "2081/9/29"),
        ("2081-12-31", "2081/10/1", "2081/12/31"),
    ],
)
def test_fiscal_quarter_dates_use_the_instance(value, start, end):
    date = NepaliDate(value)
    quarter = date.fiscal_quarter_dates()
    assert (str(quarter["start"]), str(quarter["end"])) == (start, end)
    fiscal_year = date.year - 1 if date.month < 3 else date.year
    same = NepaliDate.get_fiscal_quarter(date.fiscal_quarter(), fiscal_year)
    assert quarter["start"].get_time() == same["start"].get_time()
    assert quarter["end"].get_time() == same["end"].get_time()


def test_fiscal_quarter_dates_on_a_calendar_without_today():
    cal = make_calendar(dateMap=[{"year": 3000, "days": [30] * 12}], epoch=0)
    assert str(cal(3000, 0, 5).fiscal_quarter_dates()["end"]) == "3000/3/30"
