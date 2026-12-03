"""Replay an editable ML-DSA schedule on registered TTA and matched hardwired parents."""

import argparse
import csv
from dataclasses import replace
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import schedule
from optimize_schedule import compact
from verify import ROOT, RTL, TESTS, VECTORS, execute, executable
from verify_parent import FIELDS, PASS


def priority_schedule(events, row):
    """Swap the first row's scheduling position with the requested logical row."""
    def swap(index):
        if index == 0:
            return row
        return 0 if index == row else index
    return [replace(e, row=swap(e.row)) for e in events]


def write_editable_schedule(out, jobs):
    """Seed the user's first copy; preserve subsequent hand edits."""
    path = out / f"try-jobs-{jobs}.txt"
    if not path.exists():
        shutil.copyfile(ROOT / "schedules" / f"jobs-{jobs}.txt", path)
    return path


def compile_parent(work, programmable, include, *, rtl=RTL):
    image = work / ("programmable.vvp" if programmable else "fixed.vvp")
    sources = [rtl / (name + ".sv") for name in
               ("datapath", "dedicated", "tta_control", "mldsa_accel", "parent")]
    execute([executable("iverilog"), "-g2012", "-s", "parent_tb",
             f"-Pparent_tb.PROGRAMMABLE={int(programmable)}", "-I", include,
             "-I", RTL, "-I", TESTS, "-o", image, *sources, TESTS / "parent_tb.sv"], work)
    return image


def engine(op):
    return "ntt" if op in ("fwd", "inv") else op


def read_measurement(log, plan, jobs, seed, program_words, host_row, services=None):
    """Validate accepted commands, actual done strobes, physical writes and host boundaries."""
    services = schedule.SERVICE if services is None else services
    headers = PASS.findall(log)
    if len(headers) != 1:
        raise ValueError("Missing unique registered-parent completion record")
    counters = dict(zip(FIELDS, map(int, headers[0])))
    running, intervals, row_ready, expected_writes = {}, [], {}, {}
    golden = [int(line, 16) for line in (VECTORS / f"expected-{seed}.hex").read_text().splitlines()]
    for e in plan:
        if e.op == "store":
            logical_row = host_row if e.row == 0 else 0 if e.row == host_row else e.row
            for i in range(256):
                physical = (e.job * 6 + e.row) * 256 + i
                logical = (e.job * 6 + logical_row) * 256 + i
                expected_writes[physical] = (e.tick + services["store"] - 256 + i, golden[logical])

    for line in log.splitlines():
        fields = line.split()
        if line.startswith("I "):
            tick, op, job, row, col = fields[1:]
            unit = engine(op)
            if unit in running:
                raise ValueError(f"Engine issued before finishing: {line}")
            running[unit] = schedule.Event(int(tick), op, int(job), int(row), int(col))
        elif line.startswith("D "):
            tick, unit = fields[1:]
            event = running.pop(unit)
            if int(tick) != event.tick + services[event.op] - 1:
                raise ValueError(f"Unexpected service interval for {event} at edge {tick}")
            intervals.append([event.tick, int(tick), event.op, event.job, event.row, event.col])
        elif line.startswith("W "):
            tick, addr, word = fields[1:]
            if expected_writes.pop(int(addr), None) != (int(tick), int(word, 16)):
                raise ValueError(f"Unexpected physical RAM write: {line}")
        elif line.startswith("ROW "):
            job, row, cold_edge = map(int, fields[1:])
            if (job, row) in row_ready:
                raise ValueError(f"Duplicate row completion: {line}")
            row_ready[job, row] = cold_edge

    expected_start = sorted((e.tick, e.op, e.job, e.row, e.col) for e in plan)
    if running or expected_writes or sorted((a, *rest) for a, _, *rest in intervals) != expected_start:
        raise ValueError("The physical RAM or engine trace differs from the submitted schedule")
    words = jobs * 1536
    last_write = max(end for _, end, op, *_ in intervals if op == "store")
    compute = last_write + 1
    load = 7680 + jobs*1280 + 256 + program_words
    visible = load + compute + 2
    if [counters[k] for k in FIELDS] != [words, compute, compute+2, visible-1, visible, visible+words+2]:
        raise ValueError(f"Unexpected parent boundaries: {counters}")
    if len(row_ready) != jobs*6 or max(row_ready.values()) != visible:
        raise ValueError("Missing registered output rows or final visibility edge")
    return dict(core_cycles=compute, cold_readback_cycles=counters["serial_to_readback"],
                program_words=program_words, checked_coefficients=words,
                row_ready_cycles=[[row_ready[job, row] for row in range(6)] for job in range(jobs)],
                intervals=sorted(intervals))


def measure(work, plans, jobs, seed, *, host_first_row=None, literal_plans=(), tta_rtl=RTL):
    """Compile the TTA once, replay each program and a matching hardwired table.

    All counts are observed on registered parents. row_ready_cycles[job][row] is
    inclusive from the first cold load through the last visible word of that row.
    The optional host mapping uses the stock dedicated controller without recompiling it.
    """
    work = Path(work).resolve()
    work.mkdir(exist_ok=True, parents=True)
    inputs = work / "vectors"
    inputs.mkdir(exist_ok=True)
    for name in (f"matrix-{seed}.hex", f"expected-{seed}.hex", "y.hex", "zetas.hex", "programs.hex"):
        shutil.copyfile(VECTORS / name, inputs / name)
    tta_image = compile_parent(work, True, RTL, rtl=tta_rtl)

    def simulate(image, plan, config_words, *, rom=None, host_row=0):
        options = [f"+JOBS={jobs}", f"+SEED={seed}", "+WORKBENCH", f"+HOST_FIRST_ROW={host_row}"]
        if rom:
            options += [f"+PROGRAM={rom}", f"+WORDS={config_words}"]
        log = execute([executable("vvp"), image, *options], work)
        return read_measurement(log, plan, jobs, seed, config_words, host_row)

    results = {}
    stock = schedule.load_events(jobs)
    for index, (label, plan) in enumerate(plans.items()):
        schedule.validate(plan, jobs)
        variant = work / f"plan-{index}"
        variant.mkdir(exist_ok=True)
        rom, size = schedule.program_image(plan, jobs, stage_operands=label not in literal_plans)
        program = f"program-{index}.hex"
        (work / program).write_text("".join(f"{w:020x}\n" for w in rom), encoding="ascii")
        if plan == stock:
            include = RTL
        else:
            include = variant
            other_jobs = 4 if jobs == 1 else 1
            lines = schedule.fixed_table(plan, jobs) + schedule.fixed_table(schedule.load_events(other_jobs), other_jobs)
            (variant / "dedicated_table.svh").write_text("\n".join(lines)+"\n", encoding="ascii")
        fixed_image = compile_parent(variant, False, include)
        tta = simulate(tta_image, plan, size, rom=program)
        fixed = simulate(fixed_image, plan, 0)
        if tta["intervals"] != fixed["intervals"] or tta["core_cycles"] != fixed["core_cycles"]:
            raise ValueError(f"{label}: the two controller traces differ")
        results[label] = {"tta": tta, "dedicated": fixed}
        if host_first_row is not None and plan == stock and "host_remap" not in results:
            remapped = simulate(fixed_image, plan, 0, host_row=host_first_row)
            results["host_remap"] = {"dedicated": remapped}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, choices=(1, 4), default=1)
    parser.add_argument("--seed", type=int, choices=(0, 1), default=0)
    parser.add_argument("--priority-row", type=int, choices=range(6), default=5,
                        help="logical row to prioritize in every job (default: 5)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--schedule", type=Path,
                      help="compare this edited issue schedule against the shipped one")
    mode.add_argument("--compare", choices=("priority", "packed", "serial"), default="priority",
                      help="built-in schedule to compare against the shipped one (default: priority)")
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "workbench",
                        help="output directory for the timeline, CSV and JSON")
    args = parser.parse_args()
    stock = schedule.load_events(args.jobs)
    try:
        if args.schedule:
            label, custom = "edited", schedule.load_events(args.jobs, args.schedule)
        elif args.compare == "packed":
            label, custom = "packed", compact(stock, args.jobs)
        elif args.compare == "serial":
            label, custom = "serial", schedule.serialize(stock)
        else:
            label, custom = "priority", priority_schedule(stock, args.priority_row)
        schedule.program_image(custom, args.jobs)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Schedule: {exc}\n")
    with TemporaryDirectory(prefix="mldsa workbench ") as work:
        result = measure(work, {"stock": stock, label: custom}, args.jobs, args.seed,
                         host_first_row=args.priority_row if label == "priority" else None)
    if label == "priority":
        a, b = result[label]["dedicated"], result["host_remap"]["dedicated"]
        if a["row_ready_cycles"] != b["row_ready_cycles"] or a["cold_readback_cycles"] != b["cold_readback_cycles"]:
            raise ValueError("Host layout and the prioritized hardwired table disagree")
    print(f"Verified all {1536*args.jobs:,} coefficients per case, including synchronous RAM readback.")
    print(f"{'Schedule / control':25} {'Core':>8} {'Ready row '+str(args.priority_row):>12} {'Full read':>10} {'Cfg':>5}")
    for name, sides in result.items():
        for side, row in sides.items():
            print(f"{name+' / '+side:25} {row['core_cycles']:8,} {row['row_ready_cycles'][0][args.priority_row]:12,} "
                  f"{row['cold_readback_cycles']:10,} {row['program_words']:5}")
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out/"intervals.csv").open("w", newline="", encoding="utf8") as file:
        writer = csv.writer(file)
        writer.writerow(("schedule","controller","issue","complete","op","job","physical_row","column"))
        for name, sides in result.items():
            for side, row in sides.items():
                writer.writerows((name, side, *event) for event in row["intervals"])
    from workbench_report import write_report
    (args.out/"measurements.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    write_report(args.out/"index.html", result, args.jobs, args.priority_row, args.seed)
    print(f"Offline timeline: {args.out/'index.html'}")
    if not args.schedule:
        print(f"Try an edit: {write_editable_schedule(args.out, args.jobs)} (rerun with --schedule FILE)")


if __name__ == "__main__":
    main()
