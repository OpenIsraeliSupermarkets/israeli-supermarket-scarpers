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


def _junit_xml(*cases: str) -> str:
    body = "\n".join(cases)
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f"<testsuites><testsuite>{body}</testsuite></testsuites>"
    )


def _tc(
    classname: str,
    name: str,
    props: dict[str, str] | None = None,
    failed: bool = False,
) -> str:
    props_xml = ""
    if props:
        inner = "".join(f'<property name="{k}" value="{v}"/>' for k, v in props.items())
        props_xml = f"<properties>{inner}</properties>"
    fail_xml = '<failure message="boom"/>' if failed else ""
    return f'<testcase classname="{classname}" name="{name}">{props_xml}{fail_xml}</testcase>'


class TestClassifyCiFailures(unittest.TestCase):
    """Unit tests for JUnit XML classification (no magic-string log regexes)."""

    def test_gov_il_content_mismatch_is_drift(self):
        """A gov.il content mismatch is classified as gov-il-drift."""
        xml = _junit_xml(
            _tc(
                "tests.test_integration",
                "test_update_date",
                props={
                    "ci_group": "gov-il",
                    "ci_kind": "gov-il",
                    "ci_error_type": "AssertionError",
                },
                failed=True,
            ),
            _tc(
                "il_supermarket_scarper.scrappers.tests.test_all.BareketTestCase",
                "test_scrape_one",
                props={"ci_kind": "chain"},
                failed=False,
            ),
        )
        res = CLASSIFIER.classify_junit_xml(xml)
        self.assertFalse(res["gov_il_sync_passed"])
        self.assertEqual(len(res["failed"]), 1)
        self.assertEqual(res["failed"][0]["group"], "gov-il")
        self.assertEqual(res["failed"][0]["kind"], "gov-il-drift")
        self.assertEqual(res["passed"], ["BareketTestCase"])

    def test_gov_il_unreachable_is_down(self):
        """An unreachable gov.il is classified as gov-il-down."""
        xml = _junit_xml(
            _tc(
                "il_supermarket_scarper.utils.tests.test_status",
                "test_status",
                props={
                    "ci_group": "gov-il",
                    "ci_kind": "gov-il",
                    "ci_error_type": "GovIlUnreachableError",
                },
                failed=True,
            ),
        )
        res = CLASSIFIER.classify_junit_xml(xml)
        self.assertFalse(res["gov_il_sync_passed"])
        self.assertEqual(res["failed"][0]["group"], "gov-il")
        self.assertEqual(res["failed"][0]["kind"], "gov-il-down")

    def test_chain_listing_failed_vs_chain_website_and_other(self):
        """Chain listing failures, chain website failures and other failures are told apart."""
        xml = _junit_xml(
            _tc(
                "tests.test_integration",
                "test_update_date",
                props={"ci_group": "gov-il", "ci_kind": "gov-il"},
            ),
            _tc(
                "il_supermarket_scarper.scrappers.tests.test_all.StopMarketTestCase",
                "test_scrape_one",
                props={"ci_kind": "chain", "ci_listing_failed": "true"},
                failed=True,
            ),
            _tc(
                "il_supermarket_scarper.scrappers.tests.test_all.PolizerTestCase",
                "test_scrape_store",
                props={"ci_kind": "chain"},
                failed=True,
            ),
            _tc("tests.test_integration", "test_scrapers_folders_match", failed=True),
        )
        res = CLASSIFIER.classify_junit_xml(xml)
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
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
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

    def _run_sync(self, junit_xml: str, today: str, event: str = "schedule", extra_env=None):
        junit_file = self.root / "junit.xml"
        junit_file.write_text(junit_xml, encoding="utf-8")
        log_file = self.root / "pytest-log.txt"
        log_file.write_text("sample log\n", encoding="utf-8")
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
            ["bash", str(SYNC_SCRIPT_PATH), str(junit_file), str(log_file)],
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
        lines = self.webhook_file.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line]

    def test_listing_failed_promotes_on_day_2_and_respects_param(self):
        """A chain listing failure is promoted after CI_LISTING_FAILED_DAYS scheduled days."""
        xml = _junit_xml(
            _tc(
                "il_supermarket_scarper.scrappers.tests.test_all.StopMarketTestCase",
                "test_scrape_one",
                props={"ci_kind": "chain", "ci_listing_failed": "true"},
                failed=True,
            ),
        )
        self._run_sync(xml, "2026-12-20")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        self._run_sync(xml, "2026-12-20")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        self._run_sync(xml, "2026-12-21", event="workflow_dispatch")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        self._run_sync(xml, "2026-12-21")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "error-at-the-source"})
        self.assertEqual(len(self._webhooks()), 1)

        self._run_sync(xml, "2026-12-22")
        self.assertEqual(len(self._webhooks()), 1)

    def test_chain_website_drift_promotes_on_day_3_and_resets_on_reopen(self):
        """Chain website drift is promoted on day 3, and the streak resets on reopen."""
        fail_xml = _junit_xml(
            _tc(
                "il_supermarket_scarper.scrappers.tests.test_all.PolizerTestCase",
                "test_scrape_store",
                props={"ci_kind": "chain"},
                failed=True,
            ),
        )
        pass_xml = _junit_xml(
            _tc(
                "il_supermarket_scarper.scrappers.tests.test_all.PolizerTestCase",
                "test_scrape_store",
                props={"ci_kind": "chain"},
                failed=False,
            ),
        )

        self._run_sync(fail_xml, "2026-12-20")
        self._run_sync(fail_xml, "2026-12-21")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        self._run_sync(fail_xml, "2026-12-22")
        iss = self._issues()[0]
        self.assertEqual(
            {l["name"] for l in iss["labels"]},
            {"automation", "bug", "chain-website-drift"},
        )
        self.assertEqual(len(self._webhooks()), 1)

        self._run_sync(pass_xml, "2026-12-23")
        iss = self._issues()[0]
        self.assertEqual(iss["state"], "closed")

        self._run_sync(fail_xml, "2026-12-24")
        iss = self._issues()[0]
        self.assertEqual(iss["state"], "open")
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 1)

    def test_gov_il_drift_is_immediate(self):
        """Gov.il drift is labeled bug on the first failure."""
        xml = _junit_xml(
            _tc(
                "tests.test_integration",
                "test_update_date",
                props={
                    "ci_group": "gov-il",
                    "ci_kind": "gov-il",
                    "ci_error_type": "AssertionError",
                },
                failed=True,
            ),
        )
        self._run_sync(xml, "2026-12-20")
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "bug", "gov-il-drift"})
        self.assertEqual(len(self._webhooks()), 1)

    def test_gov_il_down_promotes_with_param_override(self):
        """Gov.il down is promoted after CI_GOV_IL_DOWN_DAYS scheduled days."""
        xml = _junit_xml(
            _tc(
                "il_supermarket_scarper.utils.tests.test_status",
                "test_status",
                props={
                    "ci_group": "gov-il",
                    "ci_kind": "gov-il",
                    "ci_error_type": "GovIlUnreachableError",
                },
                failed=True,
            ),
        )
        self._run_sync(xml, "2026-12-20", extra_env={"CI_GOV_IL_DOWN_DAYS": "2"})
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "investigation"})
        self.assertEqual(len(self._webhooks()), 0)

        self._run_sync(xml, "2026-12-21", extra_env={"CI_GOV_IL_DOWN_DAYS": "2"})
        iss = self._issues()[0]
        self.assertEqual({l["name"] for l in iss["labels"]}, {"automation", "gov-il-down"})
        self.assertEqual(len(self._webhooks()), 1)


if __name__ == "__main__":
    unittest.main()
