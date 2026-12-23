#!/usr/bin/env python3
"""Classify pytest JUnit XML outcomes into CI issue groups and labeling cases.

Reads a pytest JUnit XML report (produced with ``--junitxml`` and ``conftest.py``
markers/properties) and prints JSON to stdout:
{
  "gov_il_sync_passed": true,
  "failed": [
    {
      "group": "StopMarketTestCase",
      "kind": "chain-listing-failed",
      "tests": ["...test_all.StopMarketTestCase::test_scrape_one"],
      "listing_failed": true,
      "gov_il_sync_passed": true
    }
  ],
  "passed": ["BareketTestCase", ...]
}

Stdlib only; no regexes over tracebacks, no hardcoded test names, no GitHub calls.
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

GOV_IL_UNREACHABLE_ERROR = "GovIlUnreachableError"


def _properties_of(testcase: ET.Element) -> dict[str, str]:
    props: dict[str, str] = {}
    props_el = testcase.find("properties")
    if props_el is None:
        return props
    for prop in props_el.findall("property"):
        name = prop.attrib.get("name")
        value = prop.attrib.get("value")
        if name is not None and value is not None:
            props[name] = value
    return props


def _group_of(classname: str, props: dict[str, str]) -> str:
    if "ci_group" in props:
        return props["ci_group"]
    if not classname:
        return "unknown"
    last = classname.rsplit(".", 1)[-1]
    if props.get("ci_kind") == "chain" or last[:1].isupper():
        return last
    return f"{last}.py"


def _classify_group(grp: str, items: list[dict], gov_il_sync_passed: bool) -> dict:
    """Return the failure record (kind, tests, listing_failed) for one failed group."""
    tests = sorted({item["test_id"] for item in items})
    ci_kinds = {item["ci_kind"] for item in items}

    lf = False
    if grp == "gov-il" or "gov-il" in ci_kinds:
        error_types = {item["ci_error_type"] for item in items if item["ci_error_type"]}
        if error_types and error_types == {GOV_IL_UNREACHABLE_ERROR}:
            kind = "gov-il-down"
        else:
            kind = "gov-il-drift"
    elif "chain" in ci_kinds:
        lf = any(item["ci_listing_failed"] for item in items)
        kind = "chain-listing-failed" if lf else "chain-website"
    else:
        kind = "other"

    return {
        "group": grp,
        "kind": kind,
        "tests": tests,
        "listing_failed": lf,
        "gov_il_sync_passed": gov_il_sync_passed,
    }


def classify_junit_xml(xml_text: str) -> dict:
    """Parse JUnit XML text and return structured classification."""
    root = ET.fromstring(xml_text)

    failed_by_group: dict[str, list[dict]] = {}
    passed_groups: set[str] = set()

    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "unknown")
        props = _properties_of(tc)
        grp = _group_of(classname, props)
        test_id = f"{classname}::{name}" if classname else name

        if tc.find("skipped") is not None:
            continue

        is_failed = tc.find("failure") is not None or tc.find("error") is not None
        if is_failed:
            failed_by_group.setdefault(grp, []).append(
                {
                    "test_id": test_id,
                    "ci_kind": props.get("ci_kind", ""),
                    "ci_error_type": props.get("ci_error_type", ""),
                    "ci_listing_failed": props.get("ci_listing_failed") == "true",
                }
            )
        else:
            passed_groups.add(grp)

    passed_only = sorted(passed_groups - set(failed_by_group.keys()))
    gov_il_sync_passed = "gov-il" not in failed_by_group

    failed_records = [
        _classify_group(grp, failed_by_group[grp], gov_il_sync_passed)
        for grp in sorted(failed_by_group.keys())
    ]

    return {
        "gov_il_sync_passed": gov_il_sync_passed,
        "failed": failed_records,
        "passed": passed_only,
    }


def main(argv: list[str]) -> int:
    """Classify the JUnit XML file named in argv[1] and print JSON to stdout."""
    if len(argv) < 2:
        print("Usage: classify_ci_failures.py <junit-xml-file>", file=sys.stderr)
        return 2
    xml_path = Path(argv[1])
    if not xml_path.is_file():
        print(json.dumps({"gov_il_sync_passed": True, "failed": [], "passed": []}))
        return 0
    text = xml_path.read_text(encoding="utf-8", errors="replace")
    print(json.dumps(classify_junit_xml(text), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
