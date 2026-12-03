"""Measure four consecutive requests with different host transfer policies."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import astuple, dataclass, replace
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from verify import ROOT, execute
from verify_parent import RTL


POLICIES = ("reload", "retain", "retain_parallel_config", "retain_parallel_config_live_read")
FIELDS = ("request", "matrix_words", "input_words", "twiddle_words", "config_words",
          "simultaneous_load_config_edges", "core_cycles", "first_read_response",
          "final_stream_word", "final_read_response", "verified_words",
          "forward_transforms", "inverse_transforms", "mac_commands", "store_commands")


@dataclass(frozen=True)
class Request:
    # This order is the host driver input in tests/residency_tb.sv.
    matrix_seed: int
    input_vector: int
    load_matrix: bool = True
    load_input: bool = True
    load_twiddles: bool = False
    primary_words: int = 0
    secondary_words: int = 0
    parallel_config: bool = True
    live_read: bool = True
    secondary_entry: bool = False
    rewrite_primary: bool = False


def compile_parents(work, iverilog, fixed_table=None):
    """Build both parents; only the optional fixed schedule table may differ."""
    shutil.copytree(ROOT / "vectors", work / "vectors")
    sources = [ROOT / p for p in RTL if p != "tests/parent_tb.sv"]
    if fixed_table is not None:
        (work / "dedicated_table.svh").write_text(fixed_table, encoding="ascii")
        # Relative-include tools also find the experimental table next to its controller.
        shutil.copyfile(ROOT / "rtl/dedicated.sv", work / "dedicated.sv")
        sources[sources.index(ROOT / "rtl/dedicated.sv")] = work / "dedicated.sv"
    for programmable, name in enumerate(("dedicated", "tta")):
        execute([iverilog, "-g2012", "-s", "residency_tb", f"-Presidency_tb.PROGRAMMABLE={programmable}",
                 "-I", work, "-I", ROOT / "rtl", "-o", work / f"{name}.vvp",
                 *sources, ROOT / "tests/residency_tb.sv"], work)


def simulate(work, vvp, controller, policy, requests, image):
    plan = work / f"{controller}-{policy}.txt"
    plan.write_text("".join(" ".join(str(int(x)) for x in astuple(r)) + "\n" for r in requests),
                    encoding="ascii")
    return execute([vvp, work / f"{controller}.vvp", f"+PLAN={plan.name}", f"+IMAGE={image}"], work)


def measure(work, vvp, controller, policy, requests, image="vectors/programs.hex", cached_cycles=None):
    log = simulate(work, vvp, controller, policy, requests, image)
    rows = [dict(zip(FIELDS, map(int, line.split()[1:]), strict=True))
            for line in log.splitlines() if line.startswith("REQUEST ")]
    totals = re.findall(r"^SEQUENCE_PASS (\d+)$", log, re.M)
    if len(totals) != 1 or [r["request"] for r in rows] != list(range(len(requests))):
        raise ValueError(f"Missing request or sequence in {controller} policy {policy}")
    for plan, row in zip(requests, rows, strict=True):
        matrix = 7680 * plan.load_matrix
        inputs = 1280 * plan.load_input
        twiddles = 256 * plan.load_twiddles
        cfg = (plan.primary_words + plan.secondary_words) if controller == "tta" else 0
        parallel = min(cfg, matrix+inputs+twiddles) if plan.parallel_config else 0
        if tuple(row[k] for k in FIELDS[1:6]) != (matrix, inputs, twiddles, cfg, parallel):
            raise ValueError(f"Unexpected transfers: {row}")
        # The second entry in the repeated-vector experiment operates on NTT-domain inputs.
        compute = cached_cycles if plan.secondary_entry else 14178
        forward = 0 if plan.secondary_entry else 5
        if tuple(row[k] for k in FIELDS[-5:]) != (1536, forward, 6, 30, 6):
            raise ValueError(f"Unexpected output or engine issue count: {row}")
        stream = matrix + inputs + twiddles + cfg - parallel + compute + 2
        read = stream + (3 if plan.live_read else 1536 + 2)
        if (row["core_cycles"], row["final_stream_word"], row["final_read_response"]) != (compute, stream, read):
            raise ValueError(f"Unexpected request boundary: {row}")
        if plan.live_read and row["first_read_response"] >= stream:
            raise ValueError("Live reads must begin before the final stream word")
        if not plan.live_read and row["first_read_response"] != stream + 3:
            raise ValueError("Sequential scan started at the wrong edge")
    if int(totals[0]) != sum(r["final_read_response"] for r in rows):
        raise ValueError("Request windows do not cover the sequence exactly")
    return {"controller": controller, "policy": policy, "sequence_cycles": int(totals[0]), "requests": rows}


def check_stale(work, vvp, controller, fault, requests, expected_request, image="vectors/programs.hex"):
    try:
        simulate(work, vvp, controller, fault, requests, image)
    except RuntimeError as exc:
        match = re.search(r"physical write mismatch, request (\d+) address (\d+)", str(exc))
        if not match or int(match[1]) != expected_request:
            raise
        return {"controller": controller, "fault": fault, "request": expected_request,
                "first_wrong_output_address": int(match[2])}
    raise ValueError(f"{controller}: stale input escaped detection for {fault}")


def host_plan(policy):
    return [Request(i // 2, i, load_matrix=(policy == 0 or i in (0, 2)),
                    load_twiddles=(policy == 0 or i == 0), primary_words=42 if policy == 0 or i == 0 else 0,
                    parallel_config=(policy >= 2), live_read=(policy == 3)) for i in range(4)]


def experiment(work, iverilog, vvp):
    compile_parents(work, iverilog)
    controllers = ("dedicated", "tta")
    with ThreadPoolExecutor(max_workers=4) as pool:
        measured = [pool.submit(measure, work, vvp, name, label, host_plan(i)) for name in controllers
                    for i, label in enumerate(POLICIES)]
        faults = []
        for name in controllers:
            for fault, index, change in (("OMIT_FRESH_INPUT", 1, {"load_input": False}),
                                         ("RETAIN_OBSOLETE_MATRIX", 2, {"load_matrix": False})):
                plan = host_plan(3)
                plan[index] = replace(plan[index], **change)
                faults.append(pool.submit(check_stale, work, vvp, name, fault, plan, index))
    return {
        "schema": 1,
        "scope": "Registered parent RTL simulation; inclusive clock edges; no idle gap or reset between requests.",
        "requests": [{"matrix_seed": i // 2, "input_vector": i} for i in range(4)],
        "cases": [f.result() for f in measured], "negative_controls": [f.result() for f in faults],
    }


def report(result, name, options):
    if options.check:
        reference = ROOT / "evidence" / f"{name}.json"
        if json.loads(reference.read_text(encoding="utf-8")) != result:
            raise ValueError(f"Measured results differ from {reference.name}")
        print(f"PASS: all measurements match evidence/{name}.json")
    if options.json:
        options.json.parent.mkdir(parents=True, exist_ok=True)
        options.json.write_bytes((json.dumps(result, indent=2) + "\n").encode("utf-8"))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--json", type=Path, help="save request counters as JSON")
    cli.add_argument("--check", action="store_true", help="compare all measurements to checked-in evidence")
    cli.add_argument("--iverilog", default="iverilog")
    cli.add_argument("--vvp", default="vvp")
    options = cli.parse_args()
    with TemporaryDirectory(prefix="mldsa residency ") as folder:
        result = experiment(Path(folder), options.iverilog, options.vvp)
    print("Four consecutive matrix-vector products; first host load through final RAM response.")
    print(f"{'host policy':36} {'dedicated':>10} {'tta':>10}")
    for p in POLICIES:
        totals = [c["sequence_cycles"] for c in result["cases"] if c["policy"] == p]
        print(f"{p:36} {totals[0]:10,d} {totals[1]:10,d}")
    report(result, "residency", options)


if __name__ == "__main__":
    main()
