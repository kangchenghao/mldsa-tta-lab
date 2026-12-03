"""Choose time to one complete output job or time to the whole four-job batch."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from graphlib import TopologicalSorter
from hashlib import sha256
from itertools import pairwise
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from optimize_schedule import compact, compute_lower_bound, engine, key
from schedule import Event, SERVICE, dependencies, load_events, program_image, validate
from workbench import measure


def priority_timeline(single, batch):
    """Schedule job 0's engine commands in the single-job order and run the other three around them."""
    parents = {cmd: {p: SERVICE[p[0]] - 1 for p in preds}
               for cmd, preds in dependencies(4).items()}
    for unit in ("transform", "mac", "store"):
        order = [key(e) for e in single if engine(e.op) == unit]
        order += [key(e) for e in batch if e.job != 0 and engine(e.op) == unit]
        for before, after in pairwise(order):
            parents[after][before] = SERVICE[before[0]]
    ticks = {}
    for cmd in TopologicalSorter(parents).static_order():
        ticks[cmd] = max((ticks[p] + lag for p, lag in parents[cmd].items()), default=0)
    plan = sorted((Event(t, *cmd) for cmd, t in ticks.items()), key=lambda e: (e.tick, e.op))
    validate(plan, 4)
    return plan


def policies(target):
    batch, single = load_events(4), load_events(1)
    work = 5 * SERVICE["fwd"] + 6 * SERVICE["inv"]
    fast_first = compute_lower_bound(1)
    foreign_first = work + min(SERVICE["fwd"], SERVICE["inv"]) + SERVICE["store"] - 1
    priority = priority_timeline(single, batch)
    choices = {
        "throughput": compact(batch, 4, job_deadlines={0: foreign_first}),
        "early_job": compact(priority, 4, job_deadlines={0: fast_first}),
        "throughput_smaller_image": compact(batch, 4),
        "early_job_smaller_image": compact(priority, 4),
    }
    def move_job(e):
        new_job = target if e.job == 0 else (0 if e.job == target else e.job)
        return replace(e, job=new_job)
    return {name: [move_job(e) for e in plan] for name, plan in choices.items()}


def reported(rows, target):
    result = {}
    for label, pair in rows.items():
        summary = {}
        for controller, row in pair.items():
            # Completion of the last store is the last physical write in that job.
            finish = max(end for _,end,op,j,_,_ in row["intervals"] if op=="store" and j==target) + 1
            summary[controller] = dict(first_job_core_cycles=finish, batch_core_cycles=row["core_cycles"],
                                       program_words=row["program_words"],
                                       target_visible_from_first_load=max(row["row_ready_cycles"][target]),
                                       batch_cold_readback_cycles=row["cold_readback_cycles"])
        result[label] = summary
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first-job", type=int, choices=range(4), default=0)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--export-policy", choices=("throughput", "early_job", "throughput_smaller_image",
                                                   "early_job_smaller_image"), default="early_job")
    parser.add_argument("--export-schedule", type=Path, help="save the selected policy for tools/workbench.py")
    parser.add_argument("--export-image", type=Path, help="save all 256 program words as LF-terminated ASCII hex")
    args = parser.parse_args()
    plans = policies(args.first_job)
    images = {name: "".join(f"{word:020x}\n" for word in program_image(plan, 4)[0]).encode("ascii")
              for name, plan in plans.items()}
    if args.export_image:
        args.export_image.write_bytes(images[args.export_policy])
    if args.export_schedule:
        text = "# issue_edge operation job row column\n" + "".join(
            f"{e.tick:10d} {e.op:5s} {e.job:3d} {e.row:3d} {e.col:3d}\n" for e in plans[args.export_policy])
        args.export_schedule.write_bytes(text.encode("ascii"))
    with TemporaryDirectory(prefix="mldsa batch priority ") as raw:
        with ThreadPoolExecutor(max_workers=2) as pool:
            handles = [pool.submit(measure, Path(raw) / str(seed), plans, 4, seed) for seed in (0,1)]
            cases = [reported(handle.result(), args.first_job) for handle in handles]
    if cases[0] != cases[1]:
        raise ValueError("Timing unexpectedly depends on the input matrix")
    expected = {"throughput": (15011, 54885), "early_job": (14178, 55149),
                "throughput_smaller_image": (15012, 54885), "early_job_smaller_image": (14179, 55149)}
    for policy, pair in cases[0].items():
        for controller, row in pair.items():
            points = row["first_job_core_cycles"], row["batch_core_cycles"]
            if points != expected[policy]:
                raise ValueError(f"{policy}/{controller} missed its expected timing: {points}")
            print(f"{policy:10s} {controller:9s} job {args.first_job}: {points[0]:,} core edges; "
                  f"batch: {points[1]:,}; cold through target: {row['target_visible_from_first_load']:,}; "
                  f"cold through final readback: {row['batch_cold_readback_cycles']:,}.")
    for policy in ("throughput", "early_job"):
        hot, cold = cases[0][policy]["tta"], cases[0][policy + "_smaller_image"]["tta"]
        if (cold["program_words"] + 1 != hot["program_words"] or
                cold["target_visible_from_first_load"] != hot["target_visible_from_first_load"] or
                cold["batch_cold_readback_cycles"] + 1 != hot["batch_cold_readback_cycles"]):
            raise ValueError(f"{policy}: cold packing did not trade the expected configuration edge")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        report = dict(jobs=4, selected_job=args.first_job, matrix_seed_indices=[0,1],
                      checked_coefficients_per_case=6144, registered_parent_cases=16,
                      program_image_sha256={name: sha256(image).hexdigest() for name, image in images.items()},
                      results=cases[0])
        args.output.write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
