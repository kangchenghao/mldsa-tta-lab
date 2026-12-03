"""Check a polynomial-operation schedule and compile it for both controllers."""

import argparse
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
# Clock edges from command acceptance to the next legal issue on the same unit.
SERVICE = {"fwd": 1097, "inv": 1362, "mac": 266, "store": 258}


@dataclass(frozen=True)
class Event:
    tick: int
    op: str
    job: int
    row: int
    col: int

    def descriptor(self):
        if self.op in ("fwd", "inv"):
            index = self.row if self.op == "inv" else self.col
            return 1, (int(self.op == "inv") << 8) | (self.job << 6) | (index << 3)
        if self.op == "mac":
            return 2, (self.job << 6) | (self.row << 3) | self.col
        return 3, (self.job << 6) | (self.row << 3)


def dependencies(jobs):
    graph = {}
    for job in range(jobs):
        for col in range(5):
            graph["fwd", job, -1, col] = []
        for row in range(6):
            for col in range(5):
                needs = [("fwd", job, -1, col)]
                if col:
                    needs.append(("mac", job, row, col - 1))
                graph["mac", job, row, col] = needs
            graph["inv", job, row, -1] = [("mac", job, row, 4)]
            graph["store", job, row, -1] = [("inv", job, row, -1)]
    return graph


def validate(events, jobs):
    if not events or events[0].tick != 0:
        raise ValueError("First command must issue at edge 0")
    graph = dependencies(jobs)
    available = {}
    free = {}
    last_tick = 0
    for e in events:
        key = (e.op, e.job, e.row, e.col)
        unit = "ntt" if e.op in ("fwd", "inv") else e.op
        if key not in graph or key in available:
            raise ValueError(f"Invalid or duplicate command: {e}")
        if not last_tick <= e.tick < (1 << 18) or e.tick < free.get(unit, 0):
            raise ValueError(f"Unsorted, out-of-range, or busy issue: {e}")
        for pred in graph[key]:
            if pred not in available or e.tick < available[pred]:
                raise ValueError(f"{e} needs {pred} to complete")
        free[unit] = e.tick + SERVICE[e.op]
        available[key] = free[unit] - 1
        last_tick = e.tick
    if set(graph) != set(available):
        raise ValueError(f"Missing {len(graph.keys() - available.keys())} workload commands")


def load_events(jobs, path=None):
    path = Path(path) if path is not None else ROOT / "schedules" / f"jobs-{jobs}.txt"
    result = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        line = line.partition("#")[0].strip()
        if not line:
            continue
        try:
            tick, op, job, row, col = line.split()
            result.append(Event(int(tick), op, int(job), int(row), int(col)))
        except ValueError as exc:
            raise ValueError(f"{path.name}:{number}: {exc}") from exc
    validate(result, jobs)
    return result


def packets(events):
    return [(tick, list(group)) for tick, group in groupby(events, key=lambda event: event.tick)]


def serialize(events):
    """Keep command order and wait for every engine to finish before the next issue."""
    serial, tick = [], 0
    for event in events:
        serial.append(Event(tick, event.op, event.job, event.row, event.col))
        tick += SERVICE[event.op]
    return serial


def compile_tta(events, *, stage_operands=True):
    """Encode the issue trace; reserve unused moves for the next packet's operands."""
    groups = packets(events)
    plans = [[(0, *e.descriptor()) for e in group] for _, group in groups]
    staged_pairs = zip(plans, plans[1:]) if stage_operands else ()
    for i, (current, following) in enumerate(staged_pairs):
        for j in range(min(4 - len(current), len(following))):
            register = (i + j) % 4
            _, destination, payload = following[j]
            current.append((0, 4 + register, payload))
            following[j] = (1 + register, destination, 0)
    words = []
    for i, (tick, _) in enumerate(groups):
        final = i == len(groups) - 1
        gap = 0 if final else groups[i + 1][0] - tick - 1
        if not 0 <= gap < (1 << 16):
            raise ValueError(f"Issue edges {tick} and {groups[i+1][0]} are {gap+1:,} edges apart; "
                             "the largest encodable spacing is 65,536 edges")
        word = (int(final) << 76) | (gap << 60)
        for slot, (source, dest, value) in enumerate(plans[i]):
            move = (source << 12) | (dest << 9) | value
            word |= move << (slot * 15)
        words.append(word)
    return words


def program_image(events, jobs, *, stage_operands=True):
    """Return the zero-padded 256-word image and number of words to load."""
    base, limit = (0, 64) if jobs == 1 else (64, 256)
    words = compile_tta(events, stage_operands=stage_operands)
    if base + len(words) > limit:
        raise ValueError(f"{jobs}-job schedule needs {len(words)} words; this entry holds {limit-base}")
    image = [0]*256
    image[base:base+len(words)] = words
    return image, len(words)


def fixed_fields(e):
    if e.op in ("fwd", "inv"):
        return [("x_job", e.job), ("x_inv", int(e.op == "inv")),
                ("x_poly", e.row if e.op == "inv" else e.col)]
    if e.op == "mac":
        return [("m_job", e.job), ("m_row", e.row), ("m_col", e.col)]
    return [("s_job", e.job), ("s_row", e.row)]


def fixed_table(events, jobs=1, *, phase=None):
    """Generate hardwired issue cases for one entry, using the same validated events."""
    if phase is not None and phase not in range(4):
        raise ValueError("Four-launch phase must fit two bits")
    bank = int(jobs == 4) if phase is None else phase
    width = 19 if phase is None else 20
    lines = []
    for tick, group in packets(events):
        selector = (bank << 18) | tick
        mask = sum(1 << (e.descriptor()[0] - 1) for e in group)
        fields = [f"mask=3'b{mask:03b};"]
        fields.extend(f"{name}={value};" for e in group for name, value in fixed_fields(e))
        if tick == events[-1].tick:
            fields.append("last_bundle=1;")
        lines.append(f"            {width}'d{selector}: begin {' '.join(fields)} end")
    return lines


def artifacts():
    rom = [0] * 256
    fixed = ["// Generated from algorithm-level engine events for the hardwired controller."]
    count = {}
    for jobs, base, limit in ((1, 0, 64), (4, 64, 256)):
        events = load_events(jobs)
        words = compile_tta(events)
        count[jobs] = len(words)
        if base + len(words) > limit:
            raise ValueError(f"Program for {jobs} jobs exceeds its storage partition")
        rom[base:base + len(words)] = words
        fixed.extend(fixed_table(events, jobs))
    return {
        "vectors/programs.hex": "".join(f"{w:020x}\n" for w in rom),
        "rtl/dedicated_table.svh": "\n".join(fixed) + "\n",
        "tests/programs.svh": (f"`define TTA_COUNT_1 {count[1]}\n"
                               f"`define TTA_BASE_4 64\n`define TTA_COUNT_4 {count[4]}\n"),
    }


def check(write=False):
    for name, content in artifacts().items():
        path = ROOT / name
        if write:
            path.write_bytes(content.encode("ascii"))
        elif path.read_text(encoding="ascii") != content:
            raise ValueError(f"{name} differs from source schedule. Run tools/schedule.py --write.")
    print("Schedules: both timelines verified, both controller encodings reproduced.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true",
                        help="replace the three checked-in generated files after validating both schedules")
    check(parser.parse_args().write)
