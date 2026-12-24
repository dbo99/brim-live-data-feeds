"""Compare the real R encoder and wire order with an independent rational oracle."""
import gzip
import math
from fractions import Fraction
from pathlib import Path
import struct
import subprocess
import tempfile


def bits(values):
    return struct.pack(f"<{len(values)}d", *values)


def check():
    inputs, overflow = [], []
    for n in range(65535):
        middle = float(Fraction(2*n + 1, 2000)) * 25.4
        for mm in (math.nextafter(middle, 0), middle, math.nextafter(middle, math.inf)):
            code = round(Fraction.from_float(mm / 25.4) * 1000)
            (inputs if code <= 65534 else overflow).append(mm)
    inputs.extend([0, 0.01, 25.4, 36.8, 65.534 * 25.4])
    assert inputs and 0 < len(overflow) < 10
    with tempfile.TemporaryDirectory() as root:
        here = Path(root)
        (here / "inputs").write_bytes(bits(inputs))
        (here / "overflow").write_bytes(bits(overflow))
        subprocess.run(["Rscript", "--vanilla", "tests/test_nbm_qpf_numeric_boundary.R", root],
                       check=True, timeout=45, cwd=Path(__file__).resolve().parents[1])
        assert (here / "inches").read_bytes() == bits([x / 25.4 for x in inputs])
        payload = gzip.decompress((here / "codes.gz").read_bytes())
        codes = struct.unpack(f"<{720*733}H", payload)
        assert all(c == 65535 for c in codes[len(inputs):])
        changes = old_valid = old_changed = 0
        ties = [0, 0]
        examples = []
        inches = set()
        for mm, code in zip(inputs, codes):
            x = mm / 25.4
            inches.add(x)
            exact = Fraction.from_float(x)
            scaled = exact * 1000
            assert code == round(scaled) <= 65534, (x.hex(), code, scaled)
            assert abs(Fraction(code, 1000) - exact) <= Fraction(1, 2000)
            if scaled.denominator == 2:
                ties[int(scaled) % 2] += 1
            old = round(x / 0.001)
            valid = old <= 65534 and abs(old * 0.001 - x) < 0.0005
            old_valid += valid
            if code != old:
                changes += 1
                old_changed += valid
                assert abs(code-old) == 1 and scaled.denominator != 2
                if len(examples) < 2:
                    examples.append((x.hex(), old, code))
        # At 7/16 the mm conversion skips the lower adjacent inch.
        # Both adjacent binary64 inches survive conversion at these two ties.
        for x in [1/16, 11/16]:
            assert {math.nextafter(x, 0), x, math.nextafter(x, math.inf)} <= inches
        assert all(ties) and changes
        print("PASS exact rational reference", len(inputs), "values, overflow", len(overflow),
              "exact ties by lower parity", ties)
        print("Legacy one-code differences", changes, "of which old guard accepted",
              old_changed, "unchanged accepted codes", old_valid-old_changed, "examples", examples)


if __name__ == "__main__":
    check()
