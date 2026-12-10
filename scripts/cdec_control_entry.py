"""Invoke the reviewed writer from an isolated Python interpreter."""
import os
from pathlib import Path
import sys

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
    "Missing recovery child", "Recovery output unavailable", "Changed original recovery log",
    "Missing original recovery intent", "Original resolution decision mismatch",
    "Unverified interrupted controller", "Wrong interrupted job", "Unknown interrupted controller source",
    "Wrong interrupted child", "Wrong completion accounting", "Completion tip changed",
})


def public_reason(exc):
    if isinstance(exc, Hold) and len(exc.args) == 1 and isinstance(exc.args[0], str):
        reason = exc.args[0]
        if reason in SAFE_REFUSALS or reason in ("Control API HTTP 401", "Control API HTTP 403",
                                                  "Control API HTTP 404", "Control API HTTP 429"):
            return reason
    return "Unclassified controller failure"


if __name__ == "__main__":
    try:
        control(os.environ)
    except Exception as exc:
        sys.exit("CDEC control refused: " + public_reason(exc))
