#!/usr/bin/env python3
"""Deterministic tests for the wind watchdog's dispatch policy."""

from __future__ import annotations

import unittest
import ast
import json
import datetime as dt
import os
import textwrap
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch
from datetime import datetime, timezone
from pathlib import Path

from scripts.wind_watchdog_policy import (
    HEALTHY_NO_ACTION,
    STALE_DISPATCHED,
    STALE_SUPPRESSED_ACTIVE_RUN,
    STALE_SUPPRESSED_IMMINENT_SCHEDULE,
    STALE_SUPPRESSED_RECENT_RUN,
    checked_runs,
    decide_repair_action,
    schedule_bounds,
)


UTC = timezone.utc
REPO = Path(__file__).resolve().parents[1]
WATCHDOG = REPO / ".github" / "workflows" / "check-wind-feeds.yml"


def at(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def workflow_run(
    *,
    run_id: int,
    event: str = "schedule",
    status: str = "completed",
    conclusion: str | None = "success",
    created_at: str = "2026-08-20T12:00:00Z",
    started_at: str | None = None,
    updated_at: str = "2026-08-20T12:05:00Z",
    branch: str = "main",
) -> dict[str, object]:
    return {
        "id": run_id,
        "event": event,
        "status": status,
        "conclusion": conclusion,
        "created_at": created_at,
        "run_started_at": started_at or created_at,
        "updated_at": updated_at,
        "head_branch": branch,
    }


class WindWatchdogPolicyTests(unittest.TestCase):
    def decide(
        self,
        *,
        stale: bool = True,
        now: str = "2026-08-20T12:33:00Z",
        runs: list[dict[str, object]] | None = None,
        ref: str = "main",
        schedules: list[str] | None = None,
        before: float = 10,
        cooldown: float = 15,
    ):
        return decide_repair_action(
            stale=stale,
            now=at(now),
            runs=runs or [],
            ref=ref,
            cooldown_minutes=cooldown,
            schedules=schedules if schedules is not None else ["47 * * * *"],
            schedule_before_minutes=before,
        )

    def test_stale_without_relevant_run_dispatches(self) -> None:
        decision = self.decide()
        self.assertEqual(decision.code, STALE_DISPATCHED)
        self.assertTrue(decision.should_dispatch)

    def test_queued_run_suppresses(self) -> None:
        run = workflow_run(
            run_id=101,
            status="queued",
            conclusion=None,
            created_at="2026-08-20T12:19:00Z",
            updated_at="2026-08-20T12:19:00Z",
        )
        decision = self.decide(runs=[run])
        self.assertEqual(decision.code, STALE_SUPPRESSED_ACTIVE_RUN)
        self.assertIn("run_id=101", decision.detail)
        self.assertIn("status=queued", decision.detail)

    def test_in_progress_and_waiting_runs_suppress(self) -> None:
        for index, status in enumerate(("in_progress", "waiting"), start=102):
            with self.subTest(status=status):
                run = workflow_run(
                    run_id=index,
                    status=status,
                    conclusion=None,
                    created_at="2026-08-20T12:10:00Z",
                    updated_at="2026-08-20T12:19:00Z",
                )
                decision = self.decide(runs=[run])
                self.assertEqual(decision.code, STALE_SUPPRESSED_ACTIVE_RUN)

    def test_recent_successful_scheduled_and_manual_runs_suppress(self) -> None:
        for index, event in enumerate(("schedule", "workflow_dispatch"), start=201):
            with self.subTest(event=event):
                run = workflow_run(
                    run_id=index,
                    event=event,
                    created_at="2026-08-20T12:25:00Z",
                    updated_at="2026-08-20T12:31:00Z",
                )
                decision = self.decide(runs=[run])
                self.assertEqual(decision.code, STALE_SUPPRESSED_RECENT_RUN)
                self.assertIn(f"event={event}", decision.detail)
                self.assertIn("completed 2.0 min ago", decision.detail)

    def test_recent_failed_and_cancelled_runs_do_not_block_repair(self) -> None:
        for index, conclusion in enumerate(("failure", "cancelled"), start=301):
            with self.subTest(conclusion=conclusion):
                run = workflow_run(
                    run_id=index,
                    conclusion=conclusion,
                    created_at="2026-08-20T12:10:00Z",
                    updated_at="2026-08-20T12:19:00Z",
                )
                decision = self.decide(runs=[run])
                self.assertEqual(decision.code, STALE_DISPATCHED)

    def test_only_future_slot_receives_nominal_grace(self) -> None:
        imminent = self.decide(now="2026-08-20T12:40:00Z")
        self.assertEqual(imminent.code, STALE_SUPPRESSED_IMMINENT_SCHEDULE)
        self.assertIn("is in 7.0 min", imminent.detail)

        late = self.decide(now="2026-08-20T12:52:00Z")
        self.assertEqual(late.code, STALE_DISPATCHED)

    def test_schedule_grace_expiry_allows_dispatch(self) -> None:
        decision = self.decide(now="2026-08-20T12:33:00Z")
        self.assertEqual(decision.code, STALE_DISPATCHED)

    def test_healthy_feed_never_consults_run_or_schedule_state(self) -> None:
        active = workflow_run(
            run_id=401,
            status="queued",
            conclusion=None,
            created_at="2026-08-20T12:20:00Z",
            updated_at="2026-08-20T12:20:00Z",
        )
        decision = self.decide(
            stale=False,
            runs=[active],
            schedules=["not a cron"],
        )
        self.assertEqual(decision.code, HEALTHY_NO_ACTION)
        self.assertFalse(decision.should_dispatch)

    def test_second_watchdog_check_sees_first_dispatch_as_active(self) -> None:
        first = self.decide(now="2026-08-20T12:33:00Z")
        self.assertEqual(first.code, STALE_DISPATCHED)

        visible_dispatch = workflow_run(
            run_id=501,
            event="workflow_dispatch",
            status="queued",
            conclusion=None,
            created_at="2026-08-20T12:33:01Z",
            updated_at="2026-08-20T12:33:01Z",
        )
        second = self.decide(
            now="2026-08-20T12:33:02Z",
            runs=[visible_dispatch],
        )
        self.assertEqual(second.code, STALE_SUPPRESSED_ACTIVE_RUN)

    def test_other_branch_run_is_not_equivalent(self) -> None:
        feature_run = workflow_run(
            run_id=601,
            status="queued",
            conclusion=None,
            branch="feature",
            created_at="2026-08-20T12:19:00Z",
            updated_at="2026-08-20T12:19:00Z",
        )
        decision = self.decide(runs=[feature_run])
        self.assertEqual(decision.code, STALE_DISPATCHED)

    def test_feature_branch_does_not_use_main_only_schedule(self) -> None:
        decision = self.decide(
            now="2026-08-20T12:47:00Z",
            ref="feature",
            schedules=[],
        )
        self.assertEqual(decision.code, STALE_DISPATCHED)
        self.assertIn("no normal schedule applies", decision.detail)

    def test_utc_schedule_math_handles_hour_and_day_rollover(self) -> None:
        previous, following = schedule_bounds(
            at("2026-08-21T00:02:00Z"), ["55 * * * *"]
        )
        self.assertEqual(previous, at("2026-08-20T23:55:00Z"))
        self.assertEqual(following, at("2026-08-21T00:55:00Z"))

    def test_multiple_daily_slots_and_different_cadences_are_utc(self) -> None:
        cases = (
            (
                "ASOS",
                "2026-08-20T13:05:00Z",
                ["17,42 * * * *"],
                15,
            ),
            ("GFS", "2026-08-21T01:43:00Z", ["47 * * * *"], 10),
            ("HRRR", "2026-08-20T10:29:00Z", ["33 * * * *"], 10),
            (
                "NBM",
                "2026-08-20T19:19:28Z",
                ["23 1,7,13,19 * * *"],
                15,
            ),
        )
        for name, now, schedules, before in cases:
            with self.subTest(product=name):
                decision = self.decide(
                    now=now,
                    schedules=schedules,
                    before=before,

                )
                self.assertEqual(
                    decision.code, STALE_SUPPRESSED_IMMINENT_SCHEDULE
                )

    def test_each_product_retains_a_nominal_last_resort_check(self) -> None:
        # Watchdog nominal checks are :05/:20/:35/:50 UTC. Each product must
        # have at least one check outside schedule grace if no run appears.
        cases = (
            ("ASOS", "2026-08-20T12:50:00Z", ["17,42 * * * *"], 15),
            ("GFS", "2026-08-20T12:35:00Z", ["47 * * * *"], 10),
            ("HRRR", "2026-08-20T12:20:00Z", ["33 * * * *"], 10),
            (
                "NBM",
                "2026-08-20T15:20:00Z",
                ["23 1,7,13,19 * * *"],
                15,
            ),
        )
        for name, now, schedules, before in cases:
            with self.subTest(product=name):
                decision = self.decide(
                    now=now,
                    schedules=schedules,
                    before=before,

                )
                self.assertEqual(decision.code, STALE_DISPATCHED)

    def test_missed_slots_and_failed_repair_cooldown(self):
        for cron in ("47 * * * *", "33 * * * *"):
            now = "2026-12-11T17:54:34Z"
            self.assertTrue(self.decide(now=now, schedules=[cron]).should_dispatch)
            repair = workflow_run(run_id=500, event="workflow_dispatch", conclusion="failure",
                                  updated_at="2026-12-11T17:52:00Z")
            self.assertEqual(self.decide(now=now, runs=[repair], schedules=[cron]).code,
                             STALE_SUPPRESSED_RECENT_RUN)

    def test_unavailable_or_truncated_state_refuses(self):
        for page in ({}, {"total_count": 1, "workflow_runs": []},
                     {"total_count": 2, "workflow_runs": [workflow_run(run_id=1)]},
                     {"total_count": 1, "workflow_runs": [{"id": 1}]}):
            with self.subTest(page=page), self.assertRaises((KeyError, ValueError)):
                checked_runs(page, 1, complete=True)

    def test_legitimate_pre_change_nbm_rescue_still_dispatches(self) -> None:
        # Historical run 32305289422 repaired the 12Z cycle after the nearby
        # normal run had been cancelled. Failed/cancelled completion is not a
        # cooldown signal, and the next 01:23Z slot was hours away.
        cancelled = workflow_run(
            run_id=32294741947,
            conclusion="cancelled",
            created_at="2026-08-19T19:45:02Z",
            updated_at="2026-08-19T21:24:22Z",
        )
        decision = self.decide(
            now="2026-08-19T21:42:50Z",
            runs=[cancelled],
            schedules=["23 1,7,13,19 * * *"],
            before=15,
        )
        self.assertEqual(decision.code, STALE_DISPATCHED)


class WindWatchdogWorkflowIntegrationTests(unittest.TestCase):
    def workflow_functions(self):
        # Exercise the embedded production GET/POST wrappers without running
        # any feed decision or contacting the network.
        script = WATCHDOG.read_text().split("          python - <<'PY'\n", 1)[1].split("\n          PY", 1)[0]
        tree = ast.parse(textwrap.dedent(script))
        tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
        env = dict(urllib=urllib, dt=dt, os=os, UTC=UTC, API_ROOT="https://example.invalid",
                   TOKEN="fixture", REF="main", REPOSITORY="fixture/repo", json=json,
                   NOW=at("2026-12-11T17:54:34Z"), checked_runs=checked_runs,
                   ACTIVE_STATUSES=("in_progress","queued","waiting","requested","pending"))
        exec(compile(tree, "watchdog", "exec"), env)
        return env

    def test_ambiguous_post_never_retried_and_recent_failure_defers(self):
        env = self.workflow_functions()
        with patch.object(urllib.request, "urlopen", side_effect=TimeoutError) as call:
            with self.assertRaises(RuntimeError):
                env["dispatch"]("target.yml")
            self.assertEqual(call.call_count, 1)
        old = workflow_run(run_id=9, conclusion="failure", updated_at="2026-12-11T17:53:00Z")
        env["api_request"] = lambda *args: {"workflow_runs": [old], "total_count": 1}
        with patch.dict(os.environ, GITHUB_RUN_ID="10"):
            self.assertEqual(env["recent_uncertain_check"](), 9)

    def test_old_pending_outside_recent_page_and_conflicting_branch(self):
        env = self.workflow_functions()
        pending = workflow_run(run_id=1059, status="queued", conclusion=None)
        def pages(method, path):
            rows = [pending] if "status=queued&" in path else []
            return {"workflow_runs": rows, "total_count": len(rows)}
        env["api_request"] = pages
        self.assertIn(pending, env["workflow_runs"]("target.yml"))
        pending["head_branch"] = "other"
        with self.assertRaisesRegex(RuntimeError, "conflicting"):
            env["workflow_runs"]("target.yml")
        env["api_request"] = lambda *args: {}
        with self.assertRaises(KeyError):
            env["workflow_runs"]("target.yml")

    def test_all_watched_products_use_the_shared_policy_and_current_crons(self) -> None:
        text = WATCHDOG.read_text(encoding="utf-8")
        self.assertIn("from scripts.wind_watchdog_policy import (", text)
        self.assertEqual(text.count("decide_repair_action("), 1)
        for workflow, cron in (
            ("build-asos-awos-wind-latest.yml", "17,42 * * * *"),
            ("build-gfs-wind-latest.yml", "47 * * * *"),
            ("build-hrrr-wind-latest.yml", "33 * * * *"),
            ("build-nbm-wind-guidance-latest.yml", "23 1,7,13,19 * * *"),
        ):
            self.assertIn(f'"workflow": "{workflow}"', text)
            self.assertIn(f'"schedules": ["{cron}"]', text)

    def test_run_state_lookup_is_ref_scoped_retried_and_fail_safe(self) -> None:
        text = WATCHDOG.read_text(encoding="utf-8")
        self.assertIn("?branch={branch}&per_page=30", text)
        self.assertIn('(3 if method == "GET" else 1)', text)
        self.assertIn("STALE_SUPPRESSED_RUN_STATE_UNAVAILABLE", text)
        self.assertIn("dispatch withheld", text)
        self.assertIn("if REF == \"main\" else []", text)


if __name__ == "__main__":
    unittest.main()
