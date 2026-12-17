"""Pages records bind the final core files, never a candidate or an acquisition grant."""
from datetime import date, datetime, timezone
from importlib import import_module
import hashlib
import json
import re
from pathlib import Path
import subprocess
import tempfile


SCHEMA = "brim-pages-release-1"
SCAN = "scan-soil-moisture-latest"
PRODUCTS = {
    SCAN: ("scan_soil_moisture_publisher", "docs/data/scan_soil_moisture_release.json"),
    "snow-pillow-latest": ("snow_pillow_publisher", "docs/data/snow_pillow_release.json"),
}
MAX_INTEGER = 9007199254740991


def select(product_id, path):
    require(product_id in PRODUCTS and PRODUCTS[product_id][1] == path, "product or record path")
    product = import_module(PRODUCTS[product_id][0])
    require(product.PRODUCT_ID == product_id, "callback identity")
    return product


def require(condition, field):
    if not condition:
        raise ValueError(f"Invalid Pages release {field}")


def keys(value, *names):
    require(type(value) is dict and set(value) == set(names), "/".join(names) + " fields")


def pattern(value, expression, field):
    require(type(value) is str and re.fullmatch(expression, value, re.ASCII), field)


def positive(value, field, limit=MAX_INTEGER):
    require(type(value) is int and 1 <= value <= limit, field)


def day(value):
    pattern(value, r"\d{4}-\d{2}-\d{2}", "date")
    date.fromisoformat(value)


def instant(value):
    pattern(value, r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", "UTC timestamp")
    datetime.fromisoformat(value[:-1])


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def check_files(product, files):
    paths = sorted(p.relative_to("docs").as_posix() for p in product.ALLOWLIST)
    require(type(files) is list and len(files) == len(paths), "core count")
    for entry, path in zip(files, paths):
        keys(entry, "path", "bytes", "sha256")
        require(entry["path"] == path, "core path or order")
        positive(entry["bytes"], "byte length")
        pattern(entry["sha256"], r"[0-9a-f]{64}", "file hash")


def inventory(product, root):
    files = []
    for path in sorted(product.ALLOWLIST):
        member = root / path
        require(member.is_file() and not member.is_symlink(), "core file")
        raw = member.read_bytes()
        files.append(dict(path=path.relative_to("docs").as_posix(), bytes=len(raw),
                          sha256=hashlib.sha256(raw).hexdigest()))
    check_files(product, files)
    return files


def check_time(product, fields, state):
    if product.PRODUCT_ID == SCAN:
        start, end, built = "current_wy_start_date", "source_cutoff_date", "feed_build_time_utc"
    else:
        start, end, built = "fetch_start_date", "fetch_end_date", "build_time_utc"
    keys(fields, "current_water_year", start, end, built)
    positive(fields["current_water_year"], "water year", 9999)
    day(fields[start])
    day(fields[end])
    instant(fields[built])
    if product.PRODUCT_ID == SCAN:
        require(state is None, "SCAN provider state")
        return

    keys(state, "schema_version", "validation_result", "providers")
    positive(state["schema_version"], "provider schema", 1)
    require(state["validation_result"] == "passed", "provider validation")
    keys(state["providers"], *product.PROVIDERS)
    for provider in state["providers"].values():
        keys(provider, "publication_action", "fetch_status", "qa_status", "included_state")
        require(provider["publication_action"] in ("refreshed", "carried_forward"), "provider action")
        for name in ("fetch_status", "qa_status"):
            pattern(provider[name], r"[a-z][a-z0-9_]{0,63}", name)
        row = provider["included_state"]
        keys(row, "observation_date", "provider_build_time_local", "provider_build_time_utc", "stable_digest")
        day(row["observation_date"])
        instant(row["provider_build_time_utc"])
        local = row["provider_build_time_local"]
        pattern(local, r"\d{4}-\d\d-\d\d (?:0[1-9]|1[0-2]):[0-5]\d [AP]M P[DS]T", "provider time")
        _, utc = product._provider_build_time(local, "included provider time")
        require(utc.isoformat().replace("+00:00", "Z") == row["provider_build_time_utc"], "provider UTC")
        pattern(row["stable_digest"], r"[0-9a-f]{64}", "provider digest")


def check_provenance(p):
    keys(p, "mode", "record_prepared_at_utc", "source_event_sha", "run_id", "run_attempt",
         "transaction_base_sha", "certified_data_sha")
    instant(p["record_prepared_at_utc"])
    pattern(p["transaction_base_sha"], r"[0-9a-f]{40}", "transaction base")
    if p["mode"] == "publication":
        require(p["certified_data_sha"] is None, "publication anchor")
        pattern(p["source_event_sha"], r"[0-9a-f]{40}", "source event")
        pattern(p["run_id"], r"[1-9][0-9]{0,19}", "run ID")
        positive(p["run_attempt"], "attempt")
    else:
        require(p["mode"] == "certification" and
                all(p[k] is None for k in ("source_event_sha", "run_id", "run_attempt")), "certification")
        pattern(p["certified_data_sha"], r"[0-9a-f]{40}", "certified data")


def encode(product, body):
    """The preimage excludes generation and the wire's single trailing LF."""
    keys(body, "schema_version", "product_id", "files", "data_time", "provider_state", "provenance")
    require(body["schema_version"] == SCHEMA and body["product_id"] == product.PRODUCT_ID, "identity")
    check_files(product, body["files"])
    check_time(product, body["data_time"], body["provider_state"])
    check_provenance(body["provenance"])
    generation = hashlib.sha256(canonical(body)).hexdigest()
    return canonical(dict(body, generation=generation)) + b"\n"


def record(product, root, provenance):
    fields, state = product.release_fields(root)
    return encode(product, dict(schema_version=SCHEMA, product_id=product.PRODUCT_ID,
                                data_time=fields, provider_state=state,
                                files=inventory(product, root), provenance=provenance))


def verify(product, root, raw, expected=None):
    # Regenerate from validated bytes, using only the stored provenance on readback.
    parsed = json.loads(raw)
    keys(parsed, "schema_version", "product_id", "generation", "files", "data_time",
         "provider_state", "provenance")
    require(raw == canonical(parsed) + b"\n", "canonical wire bytes")
    generation = parsed.pop("generation")
    require(generation == hashlib.sha256(canonical(parsed)).hexdigest(), "generation")
    if expected is not None:
        require(parsed["provenance"] == expected, "transaction provenance")
    final = json.loads(record(product, root, parsed["provenance"]))
    for field, value in parsed.items():
        # A boolean or float can compare equal to an integer in Python.
        require(canonical(value) == canonical(final[field]), field + " binding")


def provenance(base, source, env, certified=None):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    p = dict(record_prepared_at_utc=now, transaction_base_sha=base, certified_data_sha=certified)
    if certified is not None:
        p.update(mode="certification", source_event_sha=None, run_id=None, run_attempt=None)
    else:
        attempt = env.get("GITHUB_RUN_ATTEMPT")
        pattern(attempt, r"[1-9][0-9]{0,15}", "attempt")
        p.update(mode="publication", source_event_sha=source, run_id=env.get("GITHUB_RUN_ID"),
                 run_attempt=int(attempt))
    check_provenance(p)
    return p


# A release is authenticated from the event's reviewed source, never inferred
# from whether a candidate publication happens to contain a record.
HELPER = "scripts/pages_release_record.py"
CERT_STEP = "Check Pages certification"


def _git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, timeout=20)


def enabled(root, source):
    pattern(source, r"[0-9a-f]{40}", "source")
    entry = _git(root, "ls-tree", source, "--", HELPER)
    require(not entry or entry.startswith(b"100644 blob "), "helper mode")
    return bool(entry)


def _parent(root, commit):
    parents = _git(root, "show", "-s", "--format=%P", commit).decode().split()
    require(len(parents) == 1, "single transaction parent")
    return parents[0]


def _changed(root, parent, commit):
    return set(_git(root, "diff", "--no-renames", "--name-only", "-z",
                    parent, commit).decode().split("\0")[:-1])


def _read_release(root, product, commit):
    """Validate the committed blobs themselves, independent of worktree filters."""
    record_path = PRODUCTS[product.PRODUCT_ID][1]
    paths = {str(p) for p in product.ALLOWLIST} | {record_path}
    tree = _git(root, "ls-tree", "-z", commit, "--", *sorted(paths))
    with tempfile.TemporaryDirectory() as folder:
        dest = Path(folder)
        for entry in tree.decode().split("\0")[:-1]:
            header, name = entry.split("\t", 1)
            mode, kind, blob = header.split()
            require(name in paths and (mode, kind) == ("100644", "blob"), "member mode or path")
            paths.remove(name)
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            (dest / name).write_bytes(_git(root, "cat-file", "blob", blob))
        require(not paths, "missing committed member")
        raw = (dest / record_path).read_bytes()
        verify(product, dest, raw)
        return json.loads(raw)


def verify_publication(root, product, commit, source, run_id, attempt):
    """The caller authenticates the run, core predecessor and historical subject."""
    parent = _parent(root, commit)
    changed = _changed(root, parent, commit)
    core = {str(p) for p in product.ALLOWLIST}
    require(changed & core, "empty core change")
    if not enabled(root, source):
        require(changed <= core, "historical product paths")
        return False
    path = PRODUCTS[product.PRODUCT_ID][1]
    require(changed - core == {path}, "publication paths")
    _git(root, "merge-base", "--is-ancestor", source, parent)
    p = _read_release(root, product, commit)["provenance"]
    require(p["mode"] == "publication" and p["source_event_sha"] == source and
            p["transaction_base_sha"] == parent and p["run_id"] == str(run_id) and
            p["run_attempt"] == attempt == 1, "publication provenance")
    return True


def certification_target(root, product, anchor, source, base):
    """Same first-parent and unchanged-target tests at dispatch and replay."""
    for identity in (anchor, source, base):
        pattern(identity, r"[0-9a-f]{40}", "certification revision")
    history = _git(root, "rev-list", "--first-parent", base).decode().splitlines()
    require(source in history and anchor in history and history.index(anchor) >= history.index(source),
            "certification main lineage")
    core = [str(p) for p in product.ALLOWLIST]
    require(not _git(root, "log", "--first-parent", "-1", "--format=%H", f"{anchor}..{base}", "--", *core),
            "certification core history")
    _git(root, "diff", "--quiet", source, base, "--", "scripts/main_publisher.py",
         HELPER, "scripts/" + Path(product.__file__).name,
         ".github/workflows/build-" + product.PRODUCT_ID + ".yml")


def certification_label(approval, run_id, action, revision):
    # Only the trusted publisher can issue the successful native step. The
    # digest binds the validated dispatch fields without echoing input JSON.
    pattern(str(run_id), r"[1-9][0-9]{0,19}", "certification run")
    binding = dict(approval=approval, run=str(run_id), mode="certify-existing",
                   action=action, revision=revision)
    digest = hashlib.sha256(canonical(binding)).hexdigest()
    return f"Pages {action} {approval['certified_data_sha']} {revision} {digest}"


def verify_certification(root, product, run, prep, pub, get, tip):
    """Only called for a reviewed source and authenticated, complete job inventory."""
    source = run["head_sha"]
    require(enabled(root, source) and run["event"] == "workflow_dispatch" and run["run_attempt"] == 1
            and run["head_branch"] == "main" and run["conclusion"] == pub["conclusion"] == "success"
            and run["actor"]["login"] == run["triggering_actor"]["login"] == "dbo99"
            and prep["conclusion"] == "skipped" and prep["steps"] == [], "certification owner or preparation")
    require(all(job["head_branch"] == "main" and job["head_sha"] == source and
                job["run_id"] == run["id"] and job["run_attempt"] == 1 and job["status"] == "completed"
                for job in (prep, pub)), "certification job identity")
    artifacts = get(f"actions/runs/{run['id']}/artifacts?per_page=100")
    require(type(artifacts["total_count"]) is int and artifacts["total_count"] == 0
            and artifacts["artifacts"] == [], "certification artifacts")

    # Reject any build, provider check, generation receipt or extra job step.
    scan = product.PRODUCT_ID == SCAN
    title = "SCAN" if scan else "Snow Pillow"
    steps = pub["steps"]
    numbers = [s["number"] for s in steps]
    require(len(steps) == (7 if scan else 10) and numbers == sorted(set(numbers)) and
            all(type(n) is int and n > 0 for n in numbers) and
            all(s["status"] == "completed" for s in steps), "certification graph")
    label = steps[-3]["name"]
    match = re.fullmatch(r"Pages (certified|matched) ([0-9a-f]{40}) ([0-9a-f]{40}) [0-9a-f]{64}", label)
    require(match, "certification evidence")
    expected = [("Set up job", "success"), ("Check out source event", "success"),
                (f"Download validated {title} publication candidate", "skipped")]
    if not scan:
        expected.append(("Verify SWE term and predecessor before publication", "skipped"))
    expected.append((f"Reconcile and publish {title} candidate onto current main", "success"))
    if not scan:
        expected.extend([("Read back the published generation", "skipped"),
                         ("Retain the verified generation for successor admission", "skipped")])
    expected.extend([(label, "success"), ("Post Check out source event", "success"), ("Complete job", "success")])
    require([(s["name"], s["conclusion"]) for s in steps] == expected, "certification steps")

    action, anchor, revision = match.groups()
    require(revision in _git(root, "rev-list", "--first-parent", tip).decode().splitlines(),
            "certification outside main history")
    record = _read_release(root, product, revision)
    base = revision
    if action == "certified":
        base = _parent(root, revision)
        p = record["provenance"]
        require(_changed(root, base, revision) == {PRODUCTS[product.PRODUCT_ID][1]}
                and p["mode"] == "certification" and p["certified_data_sha"] == anchor
                and p["transaction_base_sha"] == base and
                _git(root, "show", "-s", "--format=%s", revision).decode().strip()
                == f"Certify existing {product.PRODUCT_ID} Pages release", "certification delta")
    certification_target(root, product, anchor, source, base)
    approval = dict(product_id=product.PRODUCT_ID, release_source_sha=source,
                    certified_data_sha=anchor, files=record["files"])
    require(label == certification_label(approval, run["id"], action, revision), "certification approval")
