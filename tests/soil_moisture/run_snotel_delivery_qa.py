"""Run only the reviewed offline SNOTEL publication tests."""
import hashlib
from pathlib import Path
import platform
import socket
import sys
import unittest

root = Path.cwd().resolve()
sys.path[:0] = [str(root / 'scripts'), str(root / 'tests/soil_moisture')]
paths = {
    ".github/workflows/build-snotel-sms-current-wy.yml": "8ae6fc0c402cec641ecaac69ee9d33d8721a4929f386509e12b45ef9a58e9bd4",
    "docs/PUBLISHING_AND_OPERATIONS.md": "f6609029c7467c333d5c4ff7a2cbbe3792387721fa122ca89c3f267b839f4c9f",
    "scripts/snotel_first_run.py": "6baa23730d019a258ee70b2cf5cdcfb924358aca2a829b5917b03b4078fd2203",
    "tests/soil_moisture/test_snotel_publication_admission.py": "7161ed2e73646a539d58556861ec2378004ff397b0f31d9956bc51cd1d46a607"
}
methods = [
    "test_snotel_publication_admission.PublicationBudget.test_live_timeout_and_absolute_margins",
    "test_snotel_publication_admission.PublicationBudget.test_start_from_current_job_and_safe_site",
    "test_snotel_publication_admission.UnpublishedHistory.test_charge_and_retention_are_independent",
    "test_snotel_publication_admission.UnpublishedHistory.test_unknown_or_mismatched_evidence",
    "test_snotel_sms_publisher.PublisherTests.test_actual_callback_environment_contract",
    "test_snotel_sms_publisher.PublisherTests.test_ambiguous_acknowledgment_and_verified_commit",
    "test_snotel_sms_publisher.PublisherTests.test_callback_rejects_current_wy_crossing_and_carry_forward_loss",
    "test_snotel_sms_publisher.PublisherTests.test_explicit_unseeded_same_stale_successor_and_sibling",
    "test_snotel_sms_publisher.PublisherTests.test_failure_leaves_last_good_and_candidate_closure",
    "test_snotel_sms_publisher.PublisherTests.test_fresh_main_unrelated_products_preserved_and_staged_exact",
    "test_snotel_sms_publisher.PublisherTests.test_new_query_provenance_is_not_scientific_noop",
    "test_snotel_sms_publisher.PublisherTests.test_no_fabricated_initial_or_new_year_admitted_baseline",
    "test_snotel_sms_publisher.PublisherTests.test_partial_current_is_not_unseeded",
    "test_snotel_sms_publisher.PublisherTests.test_same_generation_different_bytes_and_wrong_year_rejected",
    "test_snotel_sms_publisher.PublisherTests.test_year_rollover_parent_only",
    "test_snotel_first_run.GrantTests.test_actual_workflow_contract",
    "test_snotel_first_run.GrantTests.test_reviewed_provider_and_publisher_queues"
]
if platform.system() == 'Linux':
    os_release = platform.freedesktop_os_release()
    assert (os_release['ID'], os_release['VERSION_ID']) == ('ubuntu', '24.04')
    assert sys.version_info[:3] == (3, 12, 3)
    assert [n for _, n in socket.if_nameindex()] == ['lo']
    assert not any(Path('/proc/net/route').read_text().splitlines()[1:])
    print('Ubuntu 24.04 Python 3.12.3 isolated network verified', flush=True)
else:
    print('Local launcher check only', flush=True)
for name, expected in paths.items():
    assert hashlib.sha256((root / name).read_bytes()).hexdigest() == expected
suite = unittest.defaultTestLoader.loadTestsFromNames(methods)
assert suite.countTestCases() == len(set(methods)) == 17
result = unittest.TextTestRunner(verbosity=2).run(suite)
assert result.testsRun == 17 and result.wasSuccessful() and not result.skipped
print('SNOTEL offline checks passed (17/17)', flush=True)
