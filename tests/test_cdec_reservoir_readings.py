"""Synthetic storage reports through the real R parsers, writer and publication check."""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from cdec_reservoir_publisher import GEOJSON_PATH, SUMMARY_PATH, ProductError, validate_product

BUILDER = ROOT / "scripts/build_cdec_reservoir_latest.R"

# Replace only the transfer and its control pipes. No producer URL is opened.
DRIVER = r"""
args <- commandArgs(trailingOnly = TRUE)
fixture <- function(name) charToRaw(readLines(file.path(args[2], name), warn = FALSE)[1])
program <- as.list(parse(args[1]))
i <- which(vapply(program, function(x) is.call(x) && identical(x[[1]], as.name("<-")) &&
  identical(x[[2]], as.name("reservoir_cdec")), logical(1)))
stopifnot(length(i) == 1)
for (x in head(program, i - 1)) eval(x)
reservoir_cdec <- list(check = function() NULL, finish = function() NULL)
cdec_reservoir_transfer <- function(url, handle, timeout, control, transfer, route) {
  if (identical(route, "/dynamicapp/getAll")) return(fixture("latest"))
  if (identical(route, "/reportapp/javareports")) return(fixture("daily"))
  id <- sub(".*id=", "", url)
  cat(id, "\n", file = file.path(args[2], "calls"), append = TRUE)
  fixture(id)
}
for (x in tail(program, -i)) eval(x)
"""


def row(*cells):
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def build(root, count=30, *, broken=False):
    latest = {f"V{i:02}": "1,200" if i else "0" for i in range(count)}
    latest.update(NEG="-8", ALT="-1", BAD="bad12", BOO="TRUE", NAN="NaN", INF="9" * 320,
                  GAP="--", NUL="NULL")
    daily = {"V00": "0", "V01": "-3", "V02": "42", "ALT": "42", "BAD": "", "GAP": "--"}
    fallbacks = {"GAP": "450", "FAL": "-3", "MIS": "missing"}
    index = root / "index.csv"
    with index.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["cdec_id", "reservoir_name", "elevation_ft", "latitude",
                         "longitude", "capacity_af", "cnrfc_nws_id"])
        for key in sorted(latest.keys() | fallbacks.keys()):
            writer.writerow([key, f"Lake {key}", 500, 38, -121, 1000,
                             f"{key}X" if key in fallbacks or key == "NEG" else ""])

    def save(name, contents):
        (root / name).write_text(contents + "\n")

    save("latest", "no stations" if broken else "".join(
        row(key, key, 500, "01/02/2020 12:00", f"{v} AF") for key, v in latest.items()))
    save("daily", "".join(row(k, k, 1000, 501, v, -1, 0 if v == "0" else 4,
                               -1 if k == "V02" else 30, 0 if v == "0" else 140, 70, 80,
                               -9 if k == "V02" else 90, "note")
                           for k, v in daily.items()))
    for key, v in fallbacks.items():
        save(f"{key}X", f"Latest Observation - 01/03/2020 at 1:30 AM PST : 501 Ft | {v} Ac-Ft | 45% Total Capacity")

    env = {k: v for k, v in os.environ.items() if k in ("HOME", "PATH", "TMPDIR", "LANG", "R_LIBS_USER")}
    env.update(CDEC_STATION_INDEX_CSV=str(index), CDEC_RESERVOIR_GEOJSON=str(root / GEOJSON_PATH),
               CDEC_RESERVOIR_SUMMARY_JSON=str(root / SUMMARY_PATH), CNRFC_FALLBACK_REQUEST_PAUSE_SEC="0",
               TZ="UTC")
    return subprocess.run(["Rscript", "--vanilla", "-", str(BUILDER), str(root)], cwd=ROOT,
                          env=env, input=DRIVER, capture_output=True, text=True, timeout=60)


class ReservoirReadings(unittest.TestCase):
    def test_readings_to_publisher(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = build(root)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(validate_product(root)[1], 38)
            product = json.loads((root / GEOJSON_PATH).read_text())
            summary = json.loads((root / SUMMARY_PATH).read_text())
            features = product["features"]
            data = {a["cdec_id"]: a for a in (f["properties"] for f in features)}
            reasons = {(e["cdec_id"], e["source"]): e["reason"] for e in summary["withheld_storage"]}
            self.assertEqual(reasons, {
                ("NEG", "cdec_latest"): "negative", ("ALT", "cdec_latest"): "negative",
                ("INF", "cdec_latest"): "nonfinite", ("NAN", "cdec_latest"): "nonfinite",
                ("BAD", "cdec_latest"): "nonnumeric", ("BOO", "cdec_latest"): "nonnumeric",
                ("V01", "cdec_midnight_daily"): "negative",
                ("V02", "midnight_avg_storage_af"): "negative",
                ("V02", "midnight_storage_year_ago_af"): "negative",
                ("FAL", "cnrfc_observed_fallback"): "negative",
            })
            self.assertCountEqual((root / "calls").read_text().split(), ["FALX", "GAPX", "MISX"])
            for key, count in dict(output_features_with_latest_storage=30, output_features_with_storage=32,
                                   output_features_midnight_only=1, output_features_with_midnight_storage=3,
                                   output_features_with_cnrfc_fallback_storage=1, stale_12h_count=31,
                                   stale_24h_count=31, cdec_storage_rows_with_storage=30,
                                   cdec_res_daily_rows_with_midnight_storage=3,
                                   cnrfc_fallback_storage_rows_parsed=1).items():
                self.assertEqual(summary[key], count, key)
            self.assertEqual(summary["coverage_status"], "partial_latest")
            for key in ("NEG", "INF", "NAN", "BAD", "BOO", "FAL"):
                a = data[key]
                self.assertEqual(a["reservoir_name"], f"Lake {key}")
                self.assertEqual(a["capacity_af"], 1000)
                self.assertIn("withheld", a["data_quality_note_live"])
                self.assertEqual(a["display_storage_source"], "no_current_storage")
                for field in ("storage_af", "storage_maf", "display_storage_af", "display_storage_maf",
                              "pct_capacity", "display_obs_datetime_utc", "display_obs_age_hours",
                              "display_obs_datetime_source"):
                    self.assertIsNone(a[field], (key, field))
                for flag in ("has_latest_storage", "has_storage_value", "has_midnight_storage",
                             "has_cnrfc_fallback_storage", "obs_stale_12h", "obs_stale_24h"):
                    self.assertIs(a[flag], False)
            self.assertEqual(data["NEG"]["cnrfc_obs_url"].split("=")[-1], "NEGX")
            self.assertEqual(data["FAL"]["cnrfc_fallback_elevation_ft"], 501)
            self.assertIsNone(data["FAL"]["cnrfc_fallback_pct_capacity"])
            self.assertEqual(data["V00"]["display_storage_af"], 0)
            self.assertEqual(data["V00"]["pct_capacity"], 0)
            self.assertEqual(data["V00"]["midnight_storage_change_af"], -1)
            for i in range(1, 30):
                a = data[f"V{i:02}"]
                self.assertEqual(a["display_storage_source"], "cdec_latest")
                self.assertEqual(a["display_storage_af"], 1200)
                self.assertEqual(a["display_storage_maf"], 0.0012)
                self.assertEqual(a["pct_capacity"], 120)
                self.assertEqual(a["display_obs_datetime_utc"], "2020-01-02T20:00:00Z")
                self.assertTrue(a["obs_stale_24h"])
            for field in ("midnight_storage_af", "midnight_pct_capacity", "midnight_pct_average",
                          "midnight_storage_change_af"):
                self.assertIsNone(data["V01"][field])
            self.assertEqual(data["V01"]["midnight_inflow_cfs"], 80)
            self.assertEqual(data["V01"]["midnight_avg_storage_af"], 30)
            self.assertEqual(data["V01"]["midnight_storage_year_ago_af"], 90)
            self.assertEqual(data["BAD"]["midnight_outflow_cfs"], 70)
            self.assertEqual(data["V02"]["midnight_storage_af"], 42)
            for field in ("midnight_pct_average", "midnight_avg_storage_af", "midnight_storage_year_ago_af"):
                self.assertIsNone(data["V02"][field])
            daily, fallback = data["ALT"], data["GAP"]
            self.assertEqual(daily["display_storage_source"], "cdec_midnight_daily")
            self.assertEqual(daily["display_storage_af"], 42)
            self.assertEqual(daily["midnight_pct_capacity"], 4)
            self.assertIsNone(daily["pct_capacity"])
            self.assertEqual(daily["obs_datetime_utc"], "2020-01-02T20:00:00Z")
            self.assertIsNone(daily["display_obs_datetime_utc"])
            self.assertIsNone(daily["display_obs_age_hours"])
            self.assertFalse(daily["obs_stale_12h"])
            self.assertEqual(fallback["display_storage_source"], "cnrfc_observed_fallback")
            self.assertEqual(fallback["display_obs_datetime_utc"], "2020-01-03T09:30:00Z")
            self.assertEqual(fallback["display_storage_af"], 450)
            self.assertEqual(fallback["pct_capacity"], 45)
            self.assertTrue(fallback["obs_stale_24h"])
            for a in (daily, fallback):
                self.assertFalse(a["has_latest_storage"])
                self.assertTrue(a["has_storage_value"])

            # Tamper only in scratch. The publication boundary must remain strict.
            def refuses(reason):
                (root / GEOJSON_PATH).write_text(json.dumps(product, allow_nan=False))
                with self.assertRaisesRegex(ProductError, reason):
                    validate_product(root)

            for value in (-1, "12", True, None):
                data["V00"]["display_storage_af"] = value
                refuses("marks a nonfinite/negative storage value usable")
            data["V00"].update(display_storage_af=0, cdec_id="V01")
            refuses("duplicates cdec_id")

    def test_thin_or_broken_primary_keeps_last_good(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = [root / name for name in (GEOJSON_PATH, SUMMARY_PATH)]
            paths[0].parent.mkdir(parents=True)
            for path in paths:
                path.write_bytes(b"last-good")
            for broken, count in ((False, 29), (True, 0)):
                run = build(root, count=29, broken=broken)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(f"{count} latest-storage features, threshold = 30", run.stderr)
                self.assertEqual([p.read_bytes() for p in paths], [b"last-good"] * 2)


if __name__ == "__main__":
    unittest.main()
