import datetime
import time
import pytest
from il_supermarket_scarper.utils.scraping.status import (
    GovIlUnreachableError,
    get_status,
    get_status_date,
    get_statue_page,
)
from il_supermarket_scarper.utils.network.connection import disable_when_outside_israel
from il_supermarket_scarper.utils.core.validation import show_text_diff, extract_main_content


@pytest.mark.gov_il
@disable_when_outside_israel
def test_status():
    """check able to get the number of scrapers from gov.il"""
    num_of_scarpers = get_status()
    assert isinstance(num_of_scarpers, int)


@pytest.mark.gov_il
@disable_when_outside_israel
def test_status_date():
    """check able the get the date the gov.il site was updated"""
    date = get_status_date()
    assert isinstance(date, datetime.datetime)


@pytest.mark.gov_il
@disable_when_outside_israel
def test_page_complete_diff():
    """make sure the main content (retailer list etc.) matches the cached page."""

    for _retries in range(3):
        cached = get_statue_page(extraction_type="all_text", source="cache")
        current = get_statue_page(extraction_type="all_text", source="gov.il")
        cached_main = extract_main_content(cached)
        current_main = extract_main_content(current)
        if current_main is not None and cached_main is not None:
            break
        time.sleep(2)
    if current_main is None:
        raise GovIlUnreachableError(
            "gov.il page did not contain main content (possible block page)"
        )
    assert cached_main is not None, "cached page did not contain main content"
    assert current_main == cached_main, show_text_diff(cached_main, current_main)
