"""Check fixtures, controller encodings, arithmetic, and both complete accelerator cores."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from reference import reference
from schedule import SERVICE, check, compile_tta, load_events


ROOT = Path(__file__).resolve().parents[1]
RTL = ROOT / "rtl"
TESTS = ROOT / "tests"
VECTORS = ROOT / "vectors"
SOURCES = [RTL / name for name in ("datapath.sv", "tta_control.sv", "dedicated.sv", "mldsa_accel.sv")]


def executable(name):
    path = shutil.which(os.environ.get(name.upper(), name))
    if path is None:
        raise RuntimeError(f"Cannot find {name}. Install Icarus Verilog and add its bin directory to PATH.")
    return path


def execute(args, cwd):
    run = subprocess.run(args, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=180)
    if run.returncode:
        raise RuntimeError(f"{Path(args[0]).name} exited {run.returncode}\n{(run.stdout + run.stderr)[-1800:]}")
    return run.stdout


def compile_core(work, programmable):
    """Compile a core and return its simulation image."""
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    image = work / ("tta.vvp" if programmable else "dedicated.vvp")
    execute([executable("iverilog"), "-g2012", "-s", "bench",
             f"-Pbench.PROGRAMMABLE={int(programmable)}", "-I", RTL, "-I", TESTS,
             "-o", image, *SOURCES, TESTS / "bench.sv"], work)
    return image


def run_core(image, jobs, seed, *, program=None, program_words=None):
    """Run from short relative data filenames, including when the checkout path has spaces."""
    image = Path(image).resolve()
    with tempfile.TemporaryDirectory(prefix="tta core ") as folder:
        work = Path(folder)
        for name in (f"matrix-{seed}.hex", f"expected-{seed}.hex", "y.hex", "zetas.hex"):
            shutil.copyfile(VECTORS / name, work / name)
        shutil.copyfile(program or VECTORS / "programs.hex", work / "programs.hex")
        args = [executable("vvp"), image, f"+JOBS={jobs}", f"+MATRIX=matrix-{seed}.hex",
                f"+EXPECTED=expected-{seed}.hex", "+YVEC=y.hex", "+ZETAS=zetas.hex", "+PROG=programs.hex"]
        if program_words is not None:
            args.append(f"+PROGRAM_WORDS={program_words}")
        return execute(args, work)


def arithmetic(work):
    image = work / "arithmetic.vvp"
    execute([executable("iverilog"), "-g2012", "-s", "test_arithmetic", "-o", image,
             RTL / "datapath.sv", TESTS / "test_arithmetic.sv"], work)
    result = execute([executable("vvp"), image], work)
    if "PASS II=1 folded multiply, 65860 full-rate canonical products checked" not in result:
        raise ValueError("Missing arithmetic scoreboard result")
    print("Arithmetic: 65,860 consecutive 23-bit modular products passed.")


def checked(log, kind, jobs, seed):
    events = load_events(jobs)
    gold = [int(w, 16) for w in (VECTORS / f"expected-{seed}.hex").read_text().splitlines()]
    stores = [e for e in events if e.op == "store"]
    wanted = sorted((e.tick + 2 + i, (e.job * 6 + e.row) * 256 + i) for e in stores for i in range(256))
    written = [(int(t), int(a), int(w, 16)) for t, a, w in
               re.findall(r"^W (\d+) (\d+) ([\da-fA-F]{8})$", log, re.M)]
    if [(t, a, gold[a]) for t, a in wanted] != written:
        raise ValueError(f"{kind}: physical result trace differs from expected edge, address or data")
    for marker in ("I", "C"):
        trace = [(int(t), op, int(j), int(r), int(c)) for t, op, j, r, c in re.findall(
            rf"^{marker} (\d+) (\w+) (-?\d+) (-?\d+) (-?\d+)$", log, re.M)]
        expected = [(e.tick + (SERVICE[e.op] - 1 if marker == "C" else 0), e.op, e.job, e.row, e.col)
                    for e in events]
        if sorted(trace) != sorted(expected):
            raise ValueError(f"{kind}: {marker} trace differs from schedule")
    first, last = written[0][0], written[-1][0]
    program_words = len(compile_tta(events)) if kind == "tta" else 0
    serial = 7680 + 1280 * jobs + 256 + program_words + last + 1
    required = [
        f"LOAD matrix=7680 y={1280*jobs} twiddles=256 program={program_words}",
        f"PASS first={first} last={last} words={len(written)} x={11*jobs} m={30*jobs} s={6*jobs}",
        f"END_TO_END inclusive={serial} overlap_loads=0",
    ]
    lines = log.splitlines()
    if any(lines.count(line) != 1 for line in required):
        raise ValueError(f"{kind}: missing exact readback, loading or cycle-count marker")
    digest = hashlib.sha256("".join(f"{t} {a} {w:08x}\n" for t, a, w in written).encode()).hexdigest()
    return dict(controller=kind, jobs=jobs, seed=seed, checked_words=len(written),
                first_write=first, last_write=last, compute_cycles=last + 1,
                serial_load_to_last_write=serial, program_words=program_words, trace_sha256=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="both seeds × both batch sizes × both controllers")
    parser.add_argument("--trace-dir", type=Path, help="save RTL transcripts as <controller>-j<jobs>-rho<seed>.log")
    parser.add_argument("--output", type=Path, help="write a machine-readable summary")
    args = parser.parse_args()
    reference()
    check()
    if args.trace_dir:
        args.trace_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tta verify ") as folder:
        work = Path(folder)
        arithmetic(work)
        images = {kind: compile_core(work, kind == "tta") for kind in ("dedicated", "tta")}
        cases = [(kind, jobs, seed) for jobs in ((1, 4) if args.full else (1,))
                 for seed in ((0, 1) if args.full else (0,)) for kind in images]

        def run(case):
            kind, jobs, seed = case
            log = run_core(images[kind], jobs, seed)
            if args.trace_dir:
                (args.trace_dir / f"{kind}-j{jobs}-rho{seed}.log").write_text(log, encoding="utf8")
            return checked(log, kind, jobs, seed)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(run, cases))
    for a, b in zip(results[::2], results[1::2], strict=True):
        if a["trace_sha256"] != b["trace_sha256"]:
            raise ValueError(f"Controllers produced different write traces for j{a['jobs']}-rho{a['seed']}")
        print(f"{a['jobs']} job(s), seed {a['seed']}: {a['compute_cycles']:,} compute cycles; "
              f"{a['checked_words']:,} words written and read back per controller.")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        inputs = [*SOURCES, RTL / "dedicated_table.svh", TESTS / "bench.sv", TESTS / "programs.svh",
                  TESTS / "test_arithmetic.sv", *VECTORS.glob("*.hex"), *(ROOT / "schedules").glob("*.txt"),
                  *(ROOT / "tools" / name for name in ("verify.py", "schedule.py", "reference.py"))]
        hashes = {f.relative_to(ROOT).as_posix(): hashlib.sha256(f.read_text(encoding="utf8").encode("utf8")).hexdigest()
                  for f in sorted(inputs)}
        report = {"scope": "core RTL simulation", "tool": execute([executable("iverilog"), "-V"], ROOT).splitlines()[0],
                  "arithmetic_pairs": 65860, "schoolbook_coefficients": 12288,
                  "source_sha256_lf": hashes, "runs": results}
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
