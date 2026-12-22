#!/usr/bin/env python3
"""Classify pytest log outcomes into CI issue groups and labeling cases.

Reads a pytest log file and prints JSON to stdout:
{
  "gov_il_sync_passed": true,
  "failed": [
    {
      "group": "StopMarketTestCase",
      "kind": "chain-listing-failed",
      "tests": ["il_supermarket_scarper/scrappers/tests/test_all.py::StopMarketTestCase::test_scrape_one"],
      "listing_failed": true,
      "gov_il_sync_passed": true
    }
  ],
  "passed": ["BareketTestCase", ...]
}

Stdlib only; no GitHub CLI, labels, streaks, or webhooks here.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

GOV_IL_TESTS = frozenset(
    {
        "test_status",
        "test_status_date",
        "test_page_complete_diff",
        "test_scrapers_are_updated",
        "test_update_date",
    }
)

RESULT_RE = re.compile(r"(PASSED|FAILED|ERROR) ([^ \t\r\n]+::[^ \t\r\n]+)")
LISTING_FAILED_RE = re.compile(r"LISTING_FAILED\s+([A-Za-z0-9_]+)")

GOV_IL_DOWN_PATTERNS = (
    re.compile(r"possible block page", re.IGNORECASE),
    re.compile(r"gov\.il page did not contain main content", re.IGNORECASE),
    re.compile(r"wait_for_selector", re.IGNORECASE),
    re.compile(r"TimeoutError|Timeout\s+\d+ms|timed out", re.IGNORECASE),
    re.compile(r"gov\.il content API failed", re.IGNORECASE),
    re.compile(r"\b(403|429|500|502|503|504)\b.*(Error|Bad Gateway|Forbidden)", re.IGNORECASE),
    re.compile(r"ConnectionError|ReadTimeout|ConnectTimeout|ProxyError", re.IGNORECASE),
)

GOV_IL_DRIFT_PATTERNS = (
    re.compile(r"gov il site changed", re.IGNORECASE),
    re.compile(r"assert\s+\d+\s*==\s*\d+"),
    re.compile(r"assert\s+current_main\s*==\s*cached_main"),
)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def group_of(test_id: str) -> str:
    """Map a pytest node id to its issue group."""
    parts = test_id.split("::")
    test_name = parts[-1]
    if test_name in GOV_IL_TESTS:
        return "gov-il"
    if len(parts) >= 3:
        return parts[1]
    return Path(parts[0]).name


def is_chain_group(group: str, test_ids: list[str]) -> bool:
    """Return True if this group is a per-chain scraper TestCase."""
    if not group.endswith("TestCase"):
        return False
    return any("scrappers/tests/test_all.py::" in tid for tid in test_ids)


def extract_failure_sections(log_text: str) -> dict[str, str]:
    """Extract per-test traceback blocks from pytest's FAILURES/ERRORS sections."""
    sections: dict[str, str] = {}
    header_re = re.compile(r"^_{5,}\s+(.+?)\s+_{5,}$", re.MULTILINE)
    matches = list(header_re.finditer(log_text))
    for idx, match in enumerate(matches):
        name = match.group(1).strip()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(log_text)
        # Stop before short test summary info if this is the last section
        chunk = log_text[start:end]
        summary_pos = chunk.find("short test summary info")
        if summary_pos != -1:
            chunk = chunk[:summary_pos]
        sections[name] = chunk
    return sections


def classify_gov_il(failed_tests: list[str], sections: dict[str, str], log_text: str) -> str:
    """Classify a gov-il group failure as gov-il-down (fetch/block) or gov-il-drift (content)."""
    blobs: list[str] = []
    for tid in failed_tests:
        test_name = tid.split("::")[-1]
        if test_name in sections:
            blobs.append(sections[test_name])
    # Also include summary lines for the failed gov.il tests
    for line in log_text.splitlines():
        if any(tid in line for tid in failed_tests) and ("FAILED" in line or "ERROR" in line):
            blobs.append(line)
    combined = "\n".join(blobs)

    has_drift = any(p.search(combined) for p in GOV_IL_DRIFT_PATTERNS)
    has_down = any(p.search(combined) for p in GOV_IL_DOWN_PATTERNS)

    if has_down and not has_drift:
        return "gov-il-down"
    return "gov-il-drift"


def chain_has_listing_failed(
    group: str,
    failed_tests: list[str],
    listing_failed_chains: set[str],
    sections: dict[str, str],
) -> bool:
    """Return True if LISTING_FAILED was logged for this chain TestCase."""
    base = group[: -len("TestCase")] if group.endswith("TestCase") else group
    if _norm(base) in listing_failed_chains:
        return True
    for tid in failed_tests:
        parts = tid.split("::")
        if len(parts) >= 3:
            sec_key = f"{parts[1]}.{parts[2]}"
            if "LISTING_FAILED" in sections.get(sec_key, ""):
                return True
    return False


def classify_log(log_text: str) -> dict:
    """Parse pytest log text and return structured classification."""
    results: set[tuple[str, str]] = set()
    for match in RESULT_RE.finditer(log_text):
        results.add((match.group(1), match.group(2)))

    failed_by_group: dict[str, set[str]] = {}
    passed_groups: set[str] = set()

    for outcome, test_id in results:
        grp = group_of(test_id)
        if outcome in ("FAILED", "ERROR"):
            failed_by_group.setdefault(grp, set()).add(test_id)
        elif outcome == "PASSED":
            passed_groups.add(grp)

    if not failed_by_group and re.search(r"^(FAILED|ERROR) ", log_text, re.MULTILINE):
        failed_by_group["unknown"] = {"unknown"}

    passed_only = sorted(passed_groups - set(failed_by_group.keys()))
    gov_il_sync_passed = "gov-il" not in failed_by_group

    sections = extract_failure_sections(log_text)
    listing_failed_chains = {_norm(m.group(1)) for m in LISTING_FAILED_RE.finditer(log_text)}

    failed_records = []
    for grp in sorted(failed_by_group.keys()):
        tests = sorted(failed_by_group[grp])
        if grp == "gov-il":
            kind = classify_gov_il(tests, sections, log_text)
            lf = False
        elif is_chain_group(grp, tests):
            lf = chain_has_listing_failed(grp, tests, listing_failed_chains, sections)
            kind = "chain-listing-failed" if lf else "chain-website"
        else:
            kind = "other"
            lf = False

        failed_records.append(
            {
                "group": grp,
                "kind": kind,
                "tests": tests,
                "listing_failed": lf,
                "gov_il_sync_passed": gov_il_sync_passed,
            }
        )

    return {
        "gov_il_sync_passed": gov_il_sync_passed,
        "failed": failed_records,
        "passed": passed_only,
    }


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Usage: classify_ci_failures.py <pytest-log-file>", file=sys.stderr)
        return 2
    log_path = Path(argv[1])
    if not log_path.is_file():
        print(json.dumps({"gov_il_sync_passed": True, "failed": [], "passed": []}))
        return 0
    text = log_path.read_text(encoding="utf-8", errors="replace")
    print(json.dumps(classify_log(text), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
