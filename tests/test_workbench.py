"""Exercise the public custom-schedule, host remap and report paths on the real parent."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from schedule import load_events, program_image, validate
from workbench import measure, priority_schedule, write_editable_schedule


def check_rows(work, jobs, seed, target_rows):
    stock = load_events(jobs)
    result = {}
    for row in target_rows:
        plans = {"stock": stock, "priority": priority_schedule(stock, row)}
        runs = measure(work / f"row{row}", plans, jobs, seed, host_first_row=row)
        for side in ("tta", "dedicated"):
            initial, changed = runs["stock"][side], runs["priority"][side]
            if initial["cold_readback_cycles"] != changed["cold_readback_cycles"]:
                raise ValueError("Full result latency changed under the row swap")
            for job in range(jobs):
                before = initial["row_ready_cycles"][job]
                after = list(before)
                after[0], after[row] = before[row], before[0]
                if after != changed["row_ready_cycles"][job]:
                    raise ValueError("Logical row completion times were not exchanged")
        mapped, fixed = runs["host_remap"]["dedicated"], runs["priority"]["dedicated"]
        if mapped["row_ready_cycles"] != fixed["row_ready_cycles"]:
            raise ValueError("Permuting the host layout and changing the dedicated schedule disagree")
        if row == 5:
            result = {f"{name}/{side}":{k:v for k,v in counters.items() if k!="intervals"}
                      for name,sides in runs.items() for side,counters in sides.items()}
    return result


def check_manual_edit(work):
    path = write_editable_schedule(work, 1)
    original = path.read_text(encoding="ascii")
    end = original.splitlines()[-1]
    path.write_text(original.replace(end, end.replace("13920", "13928")), encoding="ascii")
    plan = load_events(1, write_editable_schedule(work, 1))
    if plan[-1].tick != 13928:
        raise ValueError("Workbench lost the user's schedule edit")
    run = measure(work, {"edited": plan}, 1, 0)["edited"]
    for side in ("tta","dedicated"):
        if run[side]["core_cycles"] != 14186:
            raise ValueError("The eight-edge change did not reach both compiled controllers")
    invalid = load_events(1)
    invalid[-1] = replace(invalid[-1], tick=invalid[-1].tick-1)
    try:
        validate(invalid, 1)
    except ValueError as exc:
        if "needs" not in str(exc):
            raise
    else:
        raise ValueError("Early writeback incorrectly passed the inverse-transform dependency")
    stock = load_events(1)
    # All commands after the first keep their relative spacings and dependencies.
    at_limit = [stock[0], *(replace(e, tick=e.tick+65536-stock[1].tick) for e in stock[1:])]
    validate(at_limit, 1)
    image, _ = program_image(at_limit, 1)
    if (image[0] >> 60) & 0xffff != 65535:
        raise ValueError("Largest legal issue gap did not encode exactly")
    over_limit = [stock[0], *(replace(e, tick=e.tick+1) for e in at_limit[1:])]
    try:
        program_image(over_limit, 1)
    except ValueError as exc:
        if "65,537" not in str(exc) or "65,536" not in str(exc):
            raise
    else:
        raise ValueError("An overflowing packet gap was accepted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exhaustive", action="store_true", help="exercise all six priority rows on both fixtures")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    summary = {}
    with TemporaryDirectory(prefix="workbench paths with spaces ") as tmp:
        root = Path(tmp)
        check_manual_edit(root)
        rows = range(6) if args.exhaustive else [5]
        with ThreadPoolExecutor(max_workers=2) as pool:
            for jobs in (1, 4):
                seeds = (0,1) if args.exhaustive else (0,)
                futures = [pool.submit(check_rows, root/f"j{jobs}s{s}", jobs, s, rows) for s in seeds]
                results = [f.result() for f in futures]
                if any(r != results[0] for r in results):
                    raise ValueError("Row ordering changed with numerical input")
                summary[str(jobs)] = results[0]
        print(f"PASS custom edit, illegal dependency, unmodified host mapping, {len(rows)} row priorities.")
    if args.json:
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(json.dumps(summary, indent=2)+"\n",encoding="utf8")


if __name__ == "__main__":
    main()
