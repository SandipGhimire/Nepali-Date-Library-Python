import pytest

from nepali_date_library import ADtoBS, BStoAD


def test_ad_to_bs_known_date():
    assert ADtoBS("2023-04-14") == "2080-01-01"


def test_bs_to_ad_known_date():
    assert BStoAD("2080-01-01") == "2023-04-14"


def test_round_trip():
    ad = "2023-04-28"
    bs = ADtoBS(ad)
    assert BStoAD(bs) == ad


def test_ad_to_bs_rejects_malformed_input():
    with pytest.raises(
        ValueError, match="Invalid date format. Expected format: YYYY-MM-DD"
    ):
        ADtoBS("2023/04/14")


def test_bs_to_ad_rejects_malformed_input():
    with pytest.raises(
        ValueError, match="Invalid date format. Expected format: YYYY-MM-DD"
    ):
        BStoAD("2080/01/01")


def test_ad_to_bs_rejects_out_of_range_date():
    with pytest.raises(ValueError):
        ADtoBS("1800-01-01")


def test_bs_to_ad_rejects_out_of_range_year():
    with pytest.raises(ValueError):
        BStoAD("1800-01-01")


@pytest.mark.parametrize(
    "date",
    [
        "2024-02-31",
        "2023-02-29",
        "2024-04-31",
        "2024-13-01",
        "2024-00-10",
        "2024-01-00",
    ],
)
def test_ad_to_bs_rejects_dates_that_do_not_exist(date):
    with pytest.raises(ValueError, match=f"Invalid date input '{date}'"):
        ADtoBS(date)


def test_ad_to_bs_accepts_leap_day():
    assert ADtoBS("2024-02-29") == "2080-11-17"
