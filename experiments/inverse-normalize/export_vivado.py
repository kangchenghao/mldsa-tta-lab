"""Export two self-contained Vivado 2023.2 comparisons for the same registered FPGA parents."""

import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from run import DEFERRED, ROOT, SERVICE, SOURCES, prepare


def with_counts(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Shipped check changed near {old!r}; review the Vivado export")
    return text.replace(old, new)


def export_profile(out, service):
    out.mkdir(parents=True)
    with TemporaryDirectory(prefix="mldsa norm export ") as raw:
        staging = Path(raw) / "profile"
        _, counts, bounds = prepare(staging, service)
        rtl = out / "rtl"
        rtl.mkdir()
        inputs = [*SOURCES, "dedicated_table.svh"]
        if service == DEFERRED:
            inputs.extend(("inv256.svh", "deferred_store.svh"))
        for name in inputs:
            shutil.copyfile(staging / name, rtl / name)
        shutil.copytree(staging / "vectors", out / "vectors")
        shutil.copyfile(staging / "program.hex", out / "vectors/programs.hex")
    shutil.copyfile(ROOT / "run_all.tcl", out / "run_all.tcl")
    shutil.copyfile(ROOT / "LICENSE", out / "LICENSE")
    shutil.copytree(ROOT / "vivado", out / "vivado")
    tests = out / "tests"
    tests.mkdir()
    constants = (f"`define TTA_COUNT_1 {counts[1]}\n`define TTA_BASE_4 64\n"
                 f"`define TTA_COUNT_4 {counts[4]}\n")
    (tests / "programs.svh").write_bytes(constants.encode("ascii"))
    bench = (ROOT / "tests/parent_tb.sv").read_text(encoding="ascii")
    bench = with_counts(bench, "batch4 ? 54885 : 14178", f"batch4 ? {bounds[4]} : {bounds[1]}")
    (tests / "parent_tb.sv").write_bytes(bench.encode("ascii"))
    sim = out / "vivado/simulate.tcl"
    text = with_counts(sim.read_text(encoding="ascii"), "$jobs == 1 ? 14178 : 54885",
                       f"$jobs == 1 ? {bounds[1]} : {bounds[4]}")
    text = with_counts(text, "$jobs == 1 ? 42 : 166", f"$jobs == 1 ? {counts[1]} : {counts[4]}")
    sim.write_bytes(text.encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="new comparison directory")
    out = parser.parse_args().directory
    if out.exists():
        parser.error("choose a new directory to keep earlier sources and reports")
    for name, service in (("existing", SERVICE), ("deferred", DEFERRED)):
        export_profile(out / name, service)
    print("In each profile directory, run: vivado -mode batch -source run_all.tcl")
    print("Return each profile's full return_reports directory.")
