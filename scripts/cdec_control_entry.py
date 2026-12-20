"""Invoke the reviewed writer from an isolated Python interpreter."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cdec_backoff import Hold
from cdec_live_jobs import control


# Only these source-owned predicates may be printed by the write-capable job.
SAFE_REFUSALS = frozenset({
    "Unexpected controller event", "Unbound producer workflow or source", "Unapproved proof workflow",
    "Unauthorized Live event", "Workflow source mismatch", "Unapproved qualification source",
    "Invalid controller timeout", "Control repository identity mismatch", "Invalid control API operation",
    "Invalid control API response", "Control API response unavailable", "Missing ruleset pin",
    "Invalid ruleset timestamp", "Control ruleset revision changed", "Control history protection changed",
    "Control ruleset has bypass actors", "Control history rules not effective", "Unauthenticated or closed run",
    "Proof registration or window mismatch", "Incomplete or conflicting job inventory",
    "Duplicate preparation job", "Another same-run job could impersonate the collector",
    "Collector ended before ownership", "Expired or unbound demand", "Unbound immutable signal",
    "Qualification must descend from the authorized seed", "Controller deadline reached",
    "Interrupted owner; durable reconciliation required", "Control update unconfirmed",
    "Competing CDEC claim on same parent", "CDEC claim unconfirmed",
    "Missing recovery child", "Recovery output unavailable", "Changed original recovery log",
    "Missing original recovery intent", "Original resolution decision mismatch",
    "Unverified interrupted controller", "Wrong interrupted job", "Unknown interrupted controller source",
    "Wrong interrupted child", "Wrong completion accounting", "Completion tip changed",
})


RECOVERY_STAGES = frozenset({
    "completion-entry", "repository", "ruleset", "dispatch-run", "dispatch-decision", "workflow-fence", "protected-tip",
    "resolution-child", "original-run", "historical-source", "original-job", "original-log-download",
    "original-decision", "spending-evidence", "receipt-download", "receipt-decode", "ownership", "accounting-parent",
    "final-fence", "final-readback", "attestation-output",
})


def recovery_category(exc):
    cause = exc
    if isinstance(exc, Hold) and isinstance(exc.__context__, (ValueError, OSError, subprocess.SubprocessError)):
        cause = exc.__context__
    for cls, label in ((HTTPError, "http"), (subprocess.TimeoutExpired, "subprocess-timeout"),
                       (subprocess.CalledProcessError, "subprocess-exit"),
                       (subprocess.SubprocessError, "subprocess-setup"),
                       (FileNotFoundError, "missing-file"), (PermissionError, "permission"),
                       (UnicodeError, "encoding"), (json.JSONDecodeError, "invalid-json"),
                       (KeyError, "missing-field"), (TypeError, "invalid-type"),
                       (ValueError, "invalid-value"), (OSError, "transport-or-io"), (Hold, "predicate")):
        if isinstance(cause, cls):
            return label
    return "unexpected-exception"


def public_reason(exc):
    stage = getattr(exc, "_cdec_recovery_stage", None)
    if (stage is None and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.environ.get("SWE_RECOVERY", "").startswith("complete-cdec/")):
        stage = "completion-entry"
    if isinstance(stage, str) and stage in RECOVERY_STAGES:
        parts = [f"stage={stage}", "category=" + recovery_category(exc)]
        reason = vetted_reason(exc)
        if reason is not None:
            parts.append(reason)
        status = getattr(exc, "_cdec_cli_status", None)
        if type(status) is int and 400 <= status <= 599:
            parts.append(f"cli_http={status}")
        return " ".join(parts)
    return vetted_reason(exc) or "Unclassified controller failure"


def vetted_reason(exc):
    if isinstance(exc, Hold) and len(exc.args) == 1 and isinstance(exc.args[0], str):
        reason = exc.args[0]
        if reason in SAFE_REFUSALS or re.fullmatch(r"Control API HTTP [1-5][0-9]{2}", reason):
            return reason
        if reason in ("Invalid recovery window", "Recovery revoked or expired", "Stale recovery decision",
                      "Unbound recovery dispatch", "Unbound recovery decision", "Wrong recovery owner",
                      "Wrong recovery evidence", "Known CDEC restriction", "Wrong spent bytes",
                      "Invalid recovery download size", "Ambiguous interrupted job", "Incomplete failure inventory",
                      "Unbound spent artifact", "Unexpected failed SWE graph", "Unverified failed ownership"):
            return reason
    return None


if __name__ == "__main__":
    try:
        control(os.environ)
    except Exception as exc:
        sys.exit("CDEC control refused: " + public_reason(exc))
