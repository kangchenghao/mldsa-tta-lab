"""Measure schedule packing on both registered parents, for both matrix fixtures."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from optimize_schedule import compact, compute_lower_bound, delay_first_inverse, packet_lower_bound
from schedule import load_events
from workbench import measure


def plans_for(jobs):
    stock = load_events(jobs)
    plans = {"stock": stock, "fixed_writes": compact(stock, jobs, keep_write_times=True),
             "packed": compact(stock, jobs)}
    if jobs == 1:
        plans["one_extra_edge"] = compact(delay_first_inverse(stock, 1), jobs)
    return plans


def check_case(work, jobs, seed, plans):
    measurements = measure(work, plans, jobs, seed)
    stock_rows = measurements["stock"]["dedicated"]["row_ready_cycles"]
    rows = {}
    for name, pair in measurements.items():
        tta, fixed = pair["tta"], pair["dedicated"]
        words = tta["program_words"]
        allowed_extra = int(name == "one_extra_edge")
        if fixed["core_cycles"] != compute_lower_bound(jobs) + allowed_extra:
            raise ValueError(f"{name}: incorrect latency relative to the transform bound")
        if name == "packed" and words != packet_lower_bound(jobs):
            raise ValueError(f"{name}: packed program exceeds the packet lower bound")
        if name == "one_extra_edge" and words != 33:
            raise ValueError("The relaxed single-job schedule should attain the absolute word bound")
        if tta["cold_readback_cycles"] != fixed["cold_readback_cycles"] + words:
            raise ValueError(f"{name}: unexpected cold configuration cost")
        shifts = []
        for job in range(jobs):
            for row in range(6):
                ready = fixed["row_ready_cycles"][job][row]
                if tta["row_ready_cycles"][job][row] != ready + words:
                    raise ValueError(f"{name}: row timing mismatch between controllers")
                if ready != stock_rows[job][row]:
                    shifts.append([job, row, ready - stock_rows[job][row]])
        if name == "fixed_writes" and shifts:
            raise ValueError("Fixed-write packing shifted an output row")
        rows[name] = dict(core_cycles=tta["core_cycles"], tta_config_words=words,
                          tta_cold_readback_cycles=tta["cold_readback_cycles"],
                          dedicated_cold_readback_cycles=fixed["cold_readback_cycles"],
                          changed_row_edges=shifts)
    if jobs == 1 and rows["packed"]["tta_cold_readback_cycles"] != rows["one_extra_edge"]["tta_cold_readback_cycles"]:
        raise ValueError("The one-cycle relaxation must trade exactly one configuration edge")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="write deterministic results as JSON")
    args = parser.parse_args()
    results = {}
    with TemporaryDirectory(prefix="mldsa packed ") as raw:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for jobs in (1, 4):
                plans = plans_for(jobs)
                handles = [pool.submit(check_case, Path(raw) / f"j{jobs}-s{seed}",
                                       jobs, seed, plans) for seed in (0, 1)]
                rows = [handle.result() for handle in handles]
                if rows[0] != rows[1]:
                    raise ValueError(f"{jobs} jobs: different timing for the two matrix fixtures")
                results[str(jobs)] = rows[0]
                for name, r in rows[0].items():
                    print(f"{jobs} job(s), {name:12s} {r['core_cycles']:6d} core edges, "
                          f"{r['tta_config_words']:3d} words, {r['tta_cold_readback_cycles']:6d} "
                          f"TTA / {r['dedicated_cold_readback_cycles']:6d} dedicated cold edges")
    report = dict(scope="Registered-parent RTL. Inclusive edges, consecutive one-word operand "
                        "and TTA configuration loads followed by full address-ordered readback.",
                  matrix_seed_indices=[0, 1], controllers=["tta", "dedicated"],
                  verified_coefficients_per_case={"1": 1536, "4": 6144},
                  changed_row_fields=["job", "row", "edge_delta_from_stock_excluding_configuration"],
                  cases=28, results=results)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
