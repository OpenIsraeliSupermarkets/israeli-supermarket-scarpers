"""Pytest hooks that attach structured CI metadata to JUnit XML properties."""

import pytest


def pytest_collection_modifyitems(items):
    """Copy CI markers into JUnit user_properties so CI needs no string matching."""
    for item in items:
        if item.get_closest_marker("gov_il"):
            item.user_properties.append(("ci_group", "gov-il"))
            item.user_properties.append(("ci_kind", "gov-il"))
        elif item.get_closest_marker("chain"):
            item.user_properties.append(("ci_kind", "chain"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Record exception type and listing_failed flag in JUnit user_properties."""
    outcome = yield
    report = outcome.get_result()
    if call.when == "call" and report.failed:
        if call.excinfo is not None:
            report.user_properties.append(("ci_error_type", call.excinfo.type.__name__))
        instance = getattr(item, "instance", None)
        if getattr(instance, "_ci_listing_failed", False):
            report.user_properties.append(("ci_listing_failed", "true"))
