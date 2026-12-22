"""Offline tests for .github/scripts/classify_ci_failures.py and create_ci_issue.sh."""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLASSIFIER_PATH = REPO_ROOT / ".github" / "scripts" / "classify_ci_failures.py"
SYNC_SCRIPT_PATH = REPO_ROOT / ".github" / "scripts" / "create_ci_issue.sh"


def _load_classifier():
    spec = importlib.util.spec_from_file_location("classify_ci_failures", CLASSIFIER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


CLASSIFIER = _load_classifier()


class TestClassifyCiFailures(unittest.TestCase):
    """Unit tests for pytest log classification."""

    def test_gov_il_content_mismatch_is_drift(self):
        log = """
[gw0] [ 50%] FAILED tests/test_integration.py::test_update_date
[gw0] [ 60%] PASSED il_supermarket_scarper/scrappers/tests/test_all.py::BareketTestCase::test_scrape_one
_________________________________ test_update_date _________________________________
E       AssertionError: gov il site changed
FAILED tests/test_integration.py::test_update_date - AssertionError: gov il site changed
"""
        res = CLASSIFIER.classify_log(log)
        self.assertFalse(res["gov_il_sync_passed"])
        self.assertEqual(len(res["failed"]), 1)
        self.assertEqual(res["failed"][0]["group"], "gov-il")
        self.assertEqual(res["failed"][0]["kind"], "gov-il-drift")
        self.assertEqual(res["passed"], ["BareketTestCase"])

    def test_gov_il_timeout_502_is_down(self):
        log = """
[gw1] [ 98%] FAILED il_supermarket_scarper/utils/tests/test_status.py::test_status
_________________________________ test_status __________________________________
E           playwright._impl._errors.TimeoutError: Page.wait_for_selector: Timeout 90000ms exceeded.
WARNING  Logger:logger.py:85 gov.il content API failed: 502 Server Error: Bad Gateway
FAILED il_supermarket_scarper/utils/tests/test_status.py::test_status - TimeoutError
"""
        res = CLASSIFIER.classify_log(log)
        self.assertFalse(res["gov_il_sync_passed"])
        self.assertEqual(res["failed"][0]["group"], "gov-il")
        self.assertEqual(res["failed"][0]["kind"], "gov-il-down")

    def test_chain_listing_failed_vs_chain_website_and_other(self):
        log = """
[gw0] [ 10%] PASSED tests/test_integration.py::test_update_date
[gw0] [ 20%] FAILED il_supermarket_scarper/scrappers/tests/test_all.py::StopMarketTestCase::test_scrape_one
[gw0] [ 30%] FAILED il_supermarket_scarper/scrappers/tests/test_all.py::PolizerTestCase::test_scrape_store
[gw0] [ 40%] FAILED tests/test_integration.py::test_scrapers_folders_match
LISTING_FAILED StopMarket (temporary:unknown): error_perm: 530 Not logged in.
"""
        res = CLASSIFIER.classify_log(log)
        self.assertTrue(res["gov_il_sync_passed"])
        by_group = {r["group"]: r for r in res["failed"]}
        self.assertEqual(by_group["StopMarketTestCase"]["kind"], "chain-listing-failed")
        self.assertTrue(by_group["StopMarketTestCase"]["listing_failed"])
        self.assertEqual(by_group["PolizerTestCase"]["kind"], "chain-website")
        self.assertFalse(by_group["PolizerTestCase"]["listing_failed"])
        self.assertEqual(by_group["test_integration.py"]["kind"], "other")


FAKE_GH = r'''#!/usr/bin/env python3
"""Stateful fake gh CLI backed by a JSON file in FAKE_GH_STATE."""
import json
import os
import sys
from pathlib import Path

state_path = Path(os.environ["FAKE_GH_STATE"])
if state_path.exists():
    state = json.loads(state_path.read_text(encoding="utf-8"))
else:
    state = {"next_num": 1, "issues": [], "labels": []}

args = sys.argv[1:]

def save():
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

def get_issue(num):
    for iss in state["issues"]:
        if iss["number"] == int(num):
            return iss
    raise SystemExit(f"issue {num} not found")

if args[:2] == ["label", "create"]:
    if args[2] not in state["labels"]:
        state["labels"].append(args[2])
    save()
    raise SystemExit(0)

if args[:2] == ["issue", "list"]:
    want_state = "open"
    jq_expr = None
    i = 2
    while i < len(args):
        if args[i] == "--state":
            want_state = args[i + 1]
            i += 2
        elif args[i] == "--jq":
            jq_expr = args[i + 1]
            i += 2
        else:
            i += 1
    items = [iss for iss in state["issues"] if iss["state"] == want_state]
    items.sort(key=lambda x: x["number"], reverse=True)
    if jq_expr and "contains(" in jq_expr:
        needle = jq_expr.split('contains("', 1)[1].split('")', 1)[0]
        for iss in items:
            if needle in iss["body"]:
                print(iss["number"])
    else:
        print(json.dumps(items))
    raise SystemExit(0)

if args[:2] == ["issue", "create"]:
    title = ""
    body = ""
    labels = []
    i = 2
    while i < len(args):
        if args[i] == "--title":
            title = args[i + 1]; i += 2
        elif args[i] == "--body-file":
            body = Path(args[i + 1]).read_text(encoding="utf-8"); i += 2
        elif args[i] == "--label":
            labels.append(args[i + 1]); i += 2
        else:
            i += 1
    num = state["next_num"]
    state["next_num"] += 1
    state["issues"].append({
        "number": num,
        "state": "open",
        "title": title,
        "body": body,
        "labels": [{"name": l} for l in labels],
        "createdAt": os.environ.get("CI_TODAY_IL", "2026-12-20") + "T13:00:00Z",
        "comments": [],
    })
    save()
    print(f"https://github.com/org/repo/issues/{num}")
    raise SystemExit(0)

if args[:2] == ["issue", "view"]:
    iss = get_issue(args[2])
    print(json.dumps(iss))
    raise SystemExit(0)

if args[:2] == ["issue", "edit"]:
    iss = get_issue(args[2])
    lbls = [l["name"] for l in iss["labels"]]
    i = 3
    while i < len(args):
        if args[i] == "--body-file":
            iss["body"] = Path(args[i + 1]).read_text(encoding="utf-8"); i += 2
        elif args[i] == "--add-label":
            if args[i + 1] not in lbls:
                lbls.append(args[i + 1])
            i += 2
        elif args[i] == "--remove-label":
            if args[i + 1] in lbls:
                lbls.remove(args[i + 1])
            i += 2
        else:
            i += 1
    iss["labels"] = [{"name": l} for l in lbls]
    save()
    raise SystemExit(0)

if args[:2] == ["issue", "comment"]:
    iss = get_issue(args[2])
    body = args[args.index("--body") + 1]
    iss["comments"].append({
        "body": body,
        "createdAt": os.environ.get("CI_TODAY_IL", "2026-12-20") + "T13:00:00Z",
    })
    save()
    raise SystemExit(0)

if args[:2] == ["issue", "reopen"]:
    iss = get_issue(args[2])
    iss["state"] = "open"
    save()
    raise SystemExit(0)

if args[:2] == ["issue", "close"]:
    iss = get_issue(args[2])
    iss["state"] = "closed"
    if "--comment" in args:
        iss["comments"].append({
            "body": args[args.index("--comment") + 1],
            "createdAt": os.environ.get("CI_TODAY_IL", "2026-12-20") + "T13:00:00Z",
        })
    save()
    raise SystemExit(0)

raise SystemExit(f"unsupported fake gh args: {args}")
'''

FAKE_CURL = r'''#!/usr/bin/env python3
"""Record webhook POST payloads into FAKE_WEBHOOK_LOG."""
import json
import os
import sys
from pathlib import Path

payload = sys.argv[sys.argv.index("-d") + 1]
log_path = Path(os.environ["FAKE_WEBHOOK_LOG"])
with log_path.open("a", encoding="utf-8") as f:
    f.write(json.dumps(json.loads(payload)) + "\n")
'''


class TestCreateCiIssueShell(unittest.TestCase):
    """End-to-end tests of create_ci_issue.sh using mocked gh and curl."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        for name, content in (("gh", FAKE_GH), ("curl", FAKE_CURL)):
            path = self.bin_dir / name
            path.write_text(content, encoding="utf-8")
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.state_file = self.root / "gh_state.json"
        self.webhook_file = self.root / "webhooks.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _run_sync(self, log_text: str, today: str, event: str = "schedule", extra_env=None):
        log_file = self.root / "pytest-log.txt"
        log_file.write_text(log_text, encoding="utf-8")
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{self.bin_dir}:{env['PATH']}",
                "FAKE_GH_STATE": str(self.state_file),
                "FAKE_WEBHOOK_LOG": str(self.webhook_file),
                "GH_TOKEN": "fake",
                "GITHUB_WORKFLOW": "Unit & Integration Tests",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_SHA": "abcdef1234567",
                "GITHUB_SERVER_URL": "https://github.com",
                "GITHUB_REPOSITORY": "org/repo",
                "GITHUB_RUN_ID": "100",
                "GITHUB_EVENT_NAME": event,
                "CI_TODAY_IL": today,
                "CURSOR_MAINTAINER_WEBHOOK": "https://example.test/webhook",
            }
        )
        if extra_env:
            env.update(extra_env)
        subprocess.run(
            ["bash", str(SYNC_SCRIPT_PATH), str(log_file)],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )

    def _issues(self):
        return json.loads(self.state_file.read_text(encoding="utf-8"))["issues"]

    def _webhooks(self):
        if not self.webhook_file.exists():
            return []
        return [json.loads(line) for line in self.webhook_file.read_text(encoding="utf-8").splitlines() if line]

    def test_listing_failed_promotes_on_day_2_and_respects_param(self):
        log = (
            "[gw0] [ 10%] FAILED il_supermarket_scarper/scrappers/tests/test_all.py::StopMarketTestCase::test_scrape_one\n"
            "LISTING_FAILED StopMarket (temporary:unknown): 530\n"
        )
        # Day 1 -> investigation, no webhook
        self._run_sync(log, "2026-12-20")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        # Same day -> no increment, still investigation
        self._run_sync(log, "2026-12-20")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        # workflow_dispatch on next day -> no increment
        self._run_sync(log, "2026-12-21", event="workflow_dispatch")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        # Day 2 scheduled -> promoted to error-at-the-source (no bug), webhook fires once
        self._run_sync(log, "2026-12-21")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "error-at-the-source"})
        self.assertEqual(len(self._webhooks()), 1)

        # Day 3 scheduled -> already promoted, no duplicate webhook
        self._run_sync(log, "2026-12-22")
        self.assertEqual(len(self._webhooks()), 1)

    def test_chain_website_drift_promotes_on_day_3_and_resets_on_reopen(self):
        fail_log = "[gw0] [ 10%] FAILED il_supermarket_scarper/scrappers/tests/test_all.py::PolizerTestCase::test_scrape_store\n"
        pass_log = "[gw0] [ 10%] PASSED il_supermarket_scarper/scrappers/tests/test_all.py::PolizerTestCase::test_scrape_store\n"

        self._run_sync(fail_log, "2026-12-20")
        self._run_sync(fail_log, "2026-12-21")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        self._run_sync(fail_log, "2026-12-22")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "bug", "chain-website-drift"})
        self.assertEqual(len(self._webhooks()), 1)

        # Passing closes it
        self._run_sync(pass_log, "2026-12-23")
        iss = self._issues()[0]
        self.assertEqual(iss["state"], "closed")

        # Reopen starts back at investigation, no webhook
        self._run_sync(fail_log, "2026-12-24")
        iss = self._issues()[0]
        self.assertEqual(iss["state"], "open")
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 1)

    def test_gov_il_drift_is_immediate(self):
        log = (
            "[gw0] [ 10%] FAILED tests/test_integration.py::test_update_date\n"
            "_________________________________ test_update_date _________________________________\n"
            "E       AssertionError: gov il site changed\n"
        )
        self._run_sync(log, "2026-12-20")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "bug", "gov-il-drift"})
        self.assertEqual(len(self._webhooks()), 1)

    def test_gov_il_down_promotes_on_day_3_and_param_override(self):
        log = (
            "[gw1] [ 98%] FAILED il_supermarket_scarper/utils/tests/test_status.py::test_status\n"
            "_________________________________ test_status __________________________________\n"
            "E           TimeoutError: Page.wait_for_selector: Timeout 90000ms exceeded.\n"
        )
        self._run_sync(log, "2026-12-20", extra_env={"CI_GOV_IL_DOWN_DAYS": "2"})
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        self._run_sync(log, "2026-12-21", extra_env={"CI_GOV_IL_DOWN_DAYS": "2"})
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "gov-il-down"})
        self.assertEqual(len(self._webhooks()), 1)


if __name__ == "__main__":
    unittest.main()
