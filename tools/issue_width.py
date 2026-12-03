"""Measure active move slots, simultaneous triggers and engines in flight independently."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import permutations
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import schedule
from optimize_schedule import compact, compute_lower_bound, engine, key, makespan
from workbench import measure


def limit_issue(events, jobs, width, priority, keep_ticks):
    """Retain engine and dependency order; move same-edge commands into available slots."""
    graph = schedule.dependencies(jobs)
    occupied, unit_free, ready = Counter(), {}, {}
    result = []
    for event in sorted(events, key=lambda e: (e.tick, priority.index(engine(e.op)))):
        unit = engine(event.op)
        tick = max(event.tick if keep_ticks else 0, unit_free.get(unit, 0),
                   *(ready[p] for p in graph[key(event)]))
        while occupied[tick] == width:
            tick += 1
        occupied[tick] += 1
        unit_free[unit] = tick + schedule.SERVICE[event.op]
        ready[key(event)] = unit_free[unit] - 1
        result.append(replace(event, tick=tick))
    return sorted(result, key=lambda e: (e.tick, e.op, e.job, e.row, e.col))


def choose_plans(jobs):
    stock = schedule.load_events(jobs)
    packed = compact(stock, jobs)
    plans = {"stock": stock}
    for width in (1, 2, 3):
        candidates = [plan for plan in (stock, packed)
                      if max(len(group) for _, group in schedule.packets(plan)) <= width]
        for initial in (stock, packed):
            for priority in permutations(("transform", "mac", "store")):
                for keep_ticks in (True, False):
                    candidates.append(limit_issue(initial, jobs, width, priority, keep_ticks))
        best = min(candidates, key=lambda e: (makespan(e), len(schedule.packets(e))))
        schedule.validate(best, jobs)
        plans[f"literal-{width}"] = best
    return plans


def encoding_stats(plan, literal):
    occupied, triggers, rf_moves = 0, 0, 0
    for word in schedule.compile_tta(plan, stage_operands=not literal):
        used = issued = 0
        for lane in range(4):
            move = (word >> (15 * lane)) & 0x7fff
            src, dst = move >> 12, (move >> 9) & 7
            if dst:
                used += 1
                issued += dst <= 3
                rf_moves += bool(src or dst >= 4)
            if literal and (src or dst >= 4):
                raise ValueError("Literal-only image contains a descriptor register move")
        occupied = max(occupied, used)
        triggers = max(triggers, issued)
    return dict(max_active_slots=occupied, max_simultaneous_triggers=triggers, register_moves=rf_moves)


def measure_widths(work, jobs, seed, plans):
    literal = set(plans) - {"stock"}
    raw = measure(work, plans, jobs, seed, literal_plans=literal)
    summary = {}
    for name, plan in plans.items():
        tta, fixed = raw[name]["tta"], raw[name]["dedicated"]
        changes = Counter()
        for a, b, *_ in tta["intervals"]:
            changes[a] += 1
            changes[b+1] -= 1
        busy = peak = 0
        for tick in sorted(changes):
            busy += changes[tick]
            peak = max(peak, busy)
        stats = encoding_stats(plan, name in literal)
        if name in literal and stats["max_active_slots"] > int(name[-1]):
            raise ValueError(f"{name} uses too many lanes")
        if peak < 2 or busy or tta["core_cycles"] != fixed["core_cycles"]:
            raise ValueError("Inconsistent matched-engine measurement")
        summary[name] = dict(**stats, peak_in_flight_engines=peak, core_cycles=tta["core_cycles"],
                             above_compute_bound=tta["core_cycles"]-compute_lower_bound(jobs),
                             config_words=tta["program_words"], tta_cold_readback=tta["cold_readback_cycles"],
                             fixed_cold_readback=fixed["cold_readback_cycles"])
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    report = {"scope": "Unchanged four-slot hardware. Literal programs leave unused lanes zero. "
                       "The dedicated controller is recompiled for each identical issue schedule.",
              "matrix_seed_indices": [0, 1], "results": {}}
    with TemporaryDirectory(prefix="mldsa width ") as tmp, ThreadPoolExecutor(max_workers=2) as pool:
        for jobs in (1, 4):
            plans = choose_plans(jobs)
            futures = [pool.submit(measure_widths, Path(tmp)/f"j{jobs}s{s}", jobs, s, plans) for s in (0,1)]
            rows, second_seed = [f.result() for f in futures]
            if rows != second_seed:
                raise ValueError("Timings vary across fixture seeds")
            report["results"][str(jobs)] = rows
            for name, r in rows.items():
                print(f"{jobs} job(s), {name:10s}: {r['max_active_slots']} active slots, "
                      f"{r['peak_in_flight_engines']} engines in flight, {r['core_cycles']:,} core cycles, "
                      f"{r['tta_cold_readback']:,} cold readback cycles.")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
