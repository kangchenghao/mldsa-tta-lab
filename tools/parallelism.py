"""Swap programs on one compiled TTA core and measure the cost of disabling overlap."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import schedule
from trace import parse_log
from verify import compile_core, run_core


def run_experiment(work, seed):
    image = compile_core(work, True)
    plan = sorted(schedule.load_events(1), key=lambda event: event.tick)
    serial, tick = [], 0
    for event in plan:
        serial.append(schedule.Event(tick, event.op, event.job, event.row, event.col))
        tick += schedule.SERVICE[event.op]
    packets = schedule.compile_tta(serial)
    if len(packets) != 47:
        raise ValueError("Expected one packet for each of the 47 engine commands")
    alternate = work / "one-engine-at-a-time.hex"
    alternate.write_text("".join(f"{word:020x}\n" for word in packets + [0]*(256-len(packets))),
                         encoding="ascii")
    runs = {}
    first_result = None
    for name, program, size in [("overlapped", None, None), ("serialized", alternate, len(packets))]:
        log = run_core(image, 1, seed, program=program, program_words=size)
        commands, words, cycles = parse_log(log)
        expected = plan if name == "overlapped" else serial
        wanted = {(e.op, e.job, e.row, e.col, e.tick) for e in expected}
        observed = {(e.op, e.job, e.row, e.col, e.start) for e in commands}
        if observed != wanted or len(words) != 1536:
            raise ValueError(f"{name}: unexpected command trace or output size")
        if first_result is not None and words != first_result:
            raise ValueError("Output coefficient mismatch between the two programs")
        first_result = words
        changes = Counter()
        for event in commands:
            changes[event.start] += 1
            changes[event.finish + 1] -= 1
        active = previous = 0
        occupancy = Counter()
        for edge, change in sorted(changes.items()):
            occupancy[active] += edge - previous
            active += change
            previous = edge
        if previous != cycles or active or (name == "serialized" and occupancy[1] != cycles):
            raise ValueError(f"{name}: inconsistent occupancy at edge {previous} of {cycles}: {occupancy}")
        runs[name] = {"compute_cycles": cycles, "program_words": len({e.start for e in commands}),
                      "engine_edges": {str(k):v for k,v in sorted(occupancy.items()) if v},
                      "events": [[e.start,e.finish,e.op,e.job,e.row,e.col] for e in commands]}
    digest = hashlib.sha256(b"".join(first_result[i].to_bytes(4, "little") for i in range(1536)))
    return {"schema": 1, "jobs": 1, "matrix_seed_index": seed, "golden_words_checked_per_run": 1536,
            "output_sha256_u32le": digest.hexdigest(),
            "event_fields": ["issue_edge","complete_edge","operation","job","row","column"],
            "runs":runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, choices=(0,1), default=0)
    parser.add_argument("--json", type=Path, help="write the measured engine intervals")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = run_experiment(Path(tmp), args.seed)
    serial = result["runs"]["serialized"]["compute_cycles"]
    parallel = result["runs"]["overlapped"]["compute_cycles"]
    print("Identical 1,536 coefficients. One compiled TTA, two program images.")
    print(f"Serialized: {serial:,} cycles. Overlapped: {parallel:,} cycles. Ratio: {serial/parallel:.3f}x.")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
