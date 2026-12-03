"""Rebuild both registered-parent variants and verify their complete output streams."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor


ROOT = Path(__file__).resolve().parents[1]
RTL = ["rtl/datapath.sv", "rtl/dedicated.sv", "rtl/tta_control.sv",
       "rtl/mldsa_accel.sv", "rtl/parent.sv", "tests/parent_tb.sv"]
FIELDS = ["words", "core_compute", "parent_compute", "serial_to_write",
          "serial_to_visible", "serial_to_readback"]
PASS = re.compile("^PARENT_PASS " + " ".join(k + r"=(\d+)" for k in FIELDS) + "$", re.M)
WRITE = re.compile(r"^W (\d+) (\d+) ([0-9a-fA-F]{8})$", re.M)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(args):
    proc = subprocess.run(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf8", errors="replace", timeout=240)
    if proc.returncode:
        raise RuntimeError(proc.stdout[-1800:])
    return proc.stdout


def check_case(item):
    vvp, executable, kind, jobs, seed = item
    log = run([vvp, executable, f"+JOBS={jobs}", f"+SEED={seed}"])
    summaries = PASS.findall(log)
    if len(summaries) != 1:
        raise ValueError(f"Missing unique parent summary: {kind} {jobs} {seed}\n{log[-800:]}")
    row = dict(zip(FIELDS, map(int, summaries[0])))
    trace = [(int(t), int(a), int(d, 16)) for t, a, d in WRITE.findall(log)]
    first_edge, compute = ((7112, 14178) if jobs == 1 else (7945, 54885))
    words = 1536*jobs
    config = (42 if jobs == 1 else 166) if kind == "tta" else 0
    serial = 7680 + 1280*jobs + 256 + config + compute
    expected = [words, compute, compute+2, serial+1, serial+2, serial+2+words+2]
    if list(row.values()) != expected:
        raise ValueError(f"Cycle window differs: {kind} jobs={jobs}, got {row}, expected {expected}")
    golden = (ROOT/"vectors"/f"expected-{seed}.hex").read_text().splitlines()[:words]
    if (len(trace) != words or trace[0][0] != first_edge or trace[-1][0] != compute-1 or
            any(x[0] >= y[0] for x, y in zip(trace, trace[1:])) or
            sorted((a, d) for _, a, d in trace) != list(enumerate(int(i, 16) for i in golden))):
        raise ValueError(f"Physical writes differ: {kind} jobs={jobs} seed={seed}")
    encoded = "".join(f"{t} {a} {d:08x}\n" for t, a, d in trace).encode("ascii")
    return dict(controller=kind, jobs=jobs, seed=seed, **row, sync_readbacks=words,
                first_core_write_edge=first_edge, last_core_write_edge=compute-1,
                physical_trace_sha256=sha(encoded))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="Run two single-job cases on seed 0.")
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--output", type=Path, help="Write measured counters and evidence to JSON.")
    options = parser.parse_args()
    for name in (options.iverilog, options.vvp):
        if not shutil.which(name):
            parser.error(f"Cannot find {name}. Install Icarus Verilog or supply its executable paths.")
    jobs_list = (1,) if options.quick else (1, 4)
    seeds = (0,) if options.quick else (0, 1)
    with tempfile.TemporaryDirectory(prefix="mldsa parent ") as raw:
        tasks = []
        for programmable, kind in enumerate(("dedicated", "tta")):
            exe = Path(raw)/f"{kind}.vvp"
            run([options.iverilog, "-g2012", "-s", "parent_tb",
                 f"-Pparent_tb.PROGRAMMABLE={programmable}", "-I", "rtl", "-I", "tests",
                 "-o", exe, *RTL])
            tasks.extend((options.vvp, exe, kind, jobs, s) for jobs in jobs_list for s in seeds)
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(check_case, tasks))
    for jobs in jobs_list:
        for seed in seeds:
            pair = [r["physical_trace_sha256"] for r in rows if r["jobs"] == jobs and r["seed"] == seed]
            if len(pair) != 2 or pair[0] != pair[1]:
                raise ValueError(f"Dedicated and TTA traces differ: jobs={jobs} seed={seed}")
    print("controller jobs seed core parent serial_to_write serial_to_visible serial_to_readback")
    for row in rows:
        print(*(row[k] for k in ("controller", "jobs", "seed", *FIELDS[1:])))
    print(f"PASS: {len(rows)} cases, {sum(r['words'] for r in rows):,} writes and synchronous readbacks each.")
    if options.output:
        paths = sorted([*RTL, "rtl/dedicated_table.svh", "tests/programs.svh",
                        "tools/verify_parent.py", *(p.relative_to(ROOT).as_posix() for p in (ROOT/"vectors").glob("*.hex"))])
        report = dict(tool=run([options.iverilog, "-V"]).splitlines()[0], scope="RTL simulation, inclusive edges",
                      definitions={
                          "core_compute": "Core start acceptance through final physical result RAM write.",
                          "parent_compute": "Host start acceptance through final registered output visible after the clock edge.",
                          "serial_to_write": "First host load acceptance through final physical RAM write, sequential image loads.",
                          "serial_to_visible": "First host load acceptance through final registered output available to host.",
                          "serial_to_readback": "First host load acceptance through final address-ordered RAM read response at host; scan starts one edge after final visible output.",
                          "physical_trace_sha256": "UTF-8 text, one line per write: zero-based edge from core start, decimal address, eight lower-case hexadecimal data digits; one LF per line."},
                      register_latency_edges={"host_request_to_core": 1, "core_stream_to_host": 1,
                                              "host_read_to_valid_data": 2},
                      source_sha256_lf={p: sha((ROOT/p).read_text(encoding="utf8").encode("utf8")) for p in paths},
                      cases=rows)
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
