"""Read the core testbench's issue, completion and physical-write transcript."""

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path
import re
import sys


ENGINES = {"fwd": "Transform", "inv": "Transform", "mac": "Multiply-accumulate", "store": "Writeback"}


@dataclass(frozen=True)
class Event:
    op: str
    job: int
    row: int
    col: int
    start: int
    finish: int   # Inclusive clock edge, matching the hardware C line.


def parse_log(text):
    starts, events, words = {}, [], {}
    first = last = None
    summary = None
    for line in text.splitlines():
        if line.startswith(("FATAL:", "ERROR:")):
            raise ValueError(line)
        if line.startswith(("I ", "C ")):
            mark, tick, op, job, row, col = line.split()
            key = op, int(job), int(row), int(col)
            tick = int(tick)
            if op not in ENGINES:
                raise ValueError(f"Unknown engine operation: {op}")
            if mark == "I":
                if key in starts:
                    raise ValueError(f"Duplicate issue: {line}")
                starts[key] = tick
            else:
                if key not in starts or starts[key] > tick:
                    raise ValueError(f"Unmatched completion: {line}")
                events.append(Event(*key, starts.pop(key), tick))
        elif line.startswith("W "):
            _, tick, addr, data = line.split()
            tick, addr = int(tick), int(addr)
            if addr in words or (last is not None and tick <= last):
                raise ValueError(f"Repeated address or unordered write: {line}")
            words[addr] = int(data, 16)
            if first is None:
                first = tick
            last = tick
        elif line.startswith("PASS "):
            match = re.fullmatch(r"PASS first=(\d+) last=(\d+) words=(\d+) x=(\d+) m=(\d+) s=(\d+)", line)
            if summary is not None or not match:
                raise ValueError("Unexpected PASS record")
            summary = tuple(map(int, match.groups()))
    counts = tuple(sum(ENGINES[e.op] == kind for e in events) for kind in
                   ("Transform", "Multiply-accumulate", "Writeback"))
    if (not words or starts or summary != (first, last, len(words), *counts)
            or min(words) != 0 or max(words) != len(words)-1):
        raise ValueError("Incomplete run or inconsistent command/write totals")
    return sorted(events, key=lambda e: (e.start, e.op)), words, last + 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="e.g. traces/tta-j1-rho0.log")
    args = parser.parse_args()
    events, _, _ = parse_log(args.log.read_text(encoding="utf-8"))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("engine", "op", "job", "row", "col", "issue_edge", "complete_edge"))
    for event in events:
        writer.writerow((ENGINES[event.op], event.op, event.job, event.row, event.col,
                         event.start, event.finish))


if __name__ == "__main__":
    main()
