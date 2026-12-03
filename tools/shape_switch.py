"""Measure four live 6x5 / 4x4 matrix requests on three RTL controllers."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import reference
import schedule
from verify import ROOT, RTL, SOURCES, TESTS, VECTORS, executable, execute


N = reference.N
MODES = ((6, 5), (4, 4), (6, 5), (4, 4))
CONTROLLERS = ("tta", "fixed_both", "fixed_6x5")


def tile_schedule(rows, columns, *, finish=True, forward=True):
    """Issue a single-job tile through the named physical column banks."""
    events = []
    mac_free = 0
    row_ready = [0] * rows
    for position, column in enumerate(columns):
        start = position * schedule.SERVICE["fwd"]
        if forward:
            events.append(schedule.Event(start, "fwd", 0, -1, column))
            mac_free = max(mac_free, start + schedule.SERVICE["fwd"] - 1)
        for row in range(rows):
            events.append(schedule.Event(mac_free, "mac", 0, row, column))
            mac_free += schedule.SERVICE["mac"]
            row_ready[row] = mac_free - 1
    if finish:
        transform_free = len(columns) * schedule.SERVICE["fwd"] if forward else 0
        for row in range(rows):
            start = max(transform_free, row_ready[row])
            events.append(schedule.Event(start, "inv", 0, row, -1))
            transform_free = start + schedule.SERVICE["inv"]
            events.append(schedule.Event(transform_free - 1, "store", 0, row, -1))
    return sorted(events, key=lambda event: event.tick)


def compact_schedule():
    return tile_schedule(4, range(4))


def hex_file(path, words, digits):
    path.write_bytes("".join(f"{word:0{digits}x}\n" for word in words).encode("ascii"))


def fixed_table(plans):
    # These are the stock decoder's two selector keys (batch4=0/1).
    # Both schedules in this experiment operate on a single vector.
    normal, alternate = plans
    return "\n".join(schedule.fixed_table(normal, 1) + schedule.fixed_table(alternate, 4)) + "\n"


def create_control_files(folder, plans=None):
    full, compact = plans or (schedule.load_events(1), compact_schedule())
    rom = [0] * 256
    counts = []
    for base, events in [(0, full), (64, compact)]:
        words = schedule.compile_tta(events)
        if len(words) > (64 if base == 0 else 192):
            raise ValueError("Schedule exceeds the chosen program partition")
        rom[base:base + len(words)] = words
        counts.append(len(words))
    hex_file(folder / "shapes.hex", rom, 20)
    (folder / "dedicated_table.svh").write_text(fixed_table((full, compact)), encoding="ascii")
    return counts


def compact_inputs(request):
    """Synthetic four-polynomial input within the ML-DSA-44 mask coefficient bounds."""
    label = b"mldsa-tta-lab:4x4:" + bytes([request])
    raw = hashlib.shake_256(label).digest(4 * N * 4)
    words = [(1 << 17) - (int.from_bytes(raw[i:i + 4], "little") & ((1 << 18) - 1))
             for i in range(0, len(raw), 4)]
    return [words[i:i + N] for i in range(0, len(words), N)]


def make_inputs(folder, seed, weights):
    # A common rho and fixed row stride mean the 4x4 matrix is the upper-left
    # block of the resident 6x5 matrix. A shape change needs no matrix reload here.
    rows = [[reference.coefficients(reference.matrix_entry(seed, r, c), weights)
             for c in range(5)] for r in range(6)]
    vectors, answers = [], []
    for request, (_, columns) in enumerate(MODES):
        if columns == 5:
            y = reference.input_vector(request // 2)
        else:
            y = compact_inputs(request) + [[0] * N]
        vectors.extend(word % reference.Q for poly in y for word in poly)
        # Include the two rows discarded by the frozen 6x5 controller as an
        # additional check. Only requested rows count as useful output.
        answers.extend(word for row in rows for word in reference.schoolbook(row, y))
    hex_file(folder / f"inputs-{seed}.hex", vectors, 6)
    hex_file(folder / f"gold-{seed}.hex", answers, 6)


FIELDS = ("request", "loads", "config", "compute", "first_requested_write",
          "last_requested_write", "readback", "ready_for_next", "writes", "reads",
          "fwd", "inverse", "mac", "store")


def simulate(folder, controller, counts, seed):
    sim = folder / f"{controller}.vvp"
    # Paths to readmemh files are relative; this also supports checkout paths with spaces.
    cmd = [executable("vvp"), sim, f"+SEED={seed}", f"+FULL_WORDS={counts[0]}",
           f"+SMALL_WORDS={counts[1]}"]
    log = execute(cmd, folder)
    result = []
    for line in log.splitlines():
        if line.startswith("SHAPE "):
            fields = dict(zip(FIELDS, map(int, line.split()[1:]), strict=True))
            result.append(fields)
    if len(result) != len(MODES) or "SHAPES_PASS" not in log.splitlines():
        raise ValueError(f"{controller}: incomplete simulator output for seed {seed}")
    for i, (entry, (rows, cols)) in enumerate(zip(result, MODES, strict=True)):
        pad = controller == "fixed_6x5"
        actual_rows, actual_cols = (6, 5) if pad else (rows, cols)
        expected = {"request": i, "loads": actual_cols * N + (7936 if i == 0 else 0),
                    "config": counts[i] if controller == "tta" and i < 2 else 0,
                    "writes": actual_rows * N, "reads": rows * N, "fwd": actual_cols,
                    "inverse": actual_rows, "mac": actual_rows * actual_cols, "store": actual_rows}
        if any(entry[k] != v for k, v in expected.items()):
            raise ValueError(f"{controller} request {i}: expected {expected}, measured {entry}")
        if entry["compute"] != (14178 if actual_rows == 6 else 10357):
            raise ValueError(f"Unexpected full-operation duration: {entry}")
        if entry["ready_for_next"] < entry["readback"]:
            raise ValueError(f"Inconsistent request boundaries: {entry}")
    return result


def run(seeds):
    with TemporaryDirectory(prefix="shape switch ") as tmp:
        work = Path(tmp)
        counts = create_control_files(work)
        weights = reference.inverse_weights()
        for seed in seeds:
            make_inputs(work, seed, weights)
            shutil.copyfile(VECTORS / f"matrix-{seed}.hex", work / f"matrix-{seed}.hex")
        shutil.copyfile(VECTORS / "zetas.hex", work / "twiddles.hex")
        for number, name in enumerate(CONTROLLERS):
            # Only the matched fixed comparator substitutes this generated include.
            include_dirs = [work, RTL] if name == "fixed_both" else [RTL]
            includes = [item for path in include_dirs for item in ("-I", path)]
            execute([executable("iverilog"), "-g2012", "-s", "shape_switch_tb",
                     f"-Pshape_switch_tb.CONTROLLER={number}", *includes, "-o",
                     work / f"{name}.vvp", *SOURCES, RTL / "parent.sv",
                     TESTS / "shape_switch_tb.sv"], ROOT)
        cases = [(c, s) for c in CONTROLLERS for s in seeds]
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {(c, s): pool.submit(simulate, work, c, counts, s) for c, s in cases}
            outputs = {k: f.result() for k, f in jobs.items()}
        for seed in seeds:
            for tta, fixed in zip(outputs["tta", seed], outputs["fixed_both", seed], strict=True):
                if any(tta[k] != fixed[k] for k in ("compute", "first_requested_write",
                                                     "last_requested_write", "reads", "writes")):
                    raise ValueError("Matched fixed and programmable compute measurements differ")
                if tta["readback"] != fixed["readback"] + tta["config"]:
                    raise ValueError("Matched end-to-end difference is not explained by config")
        report = {"schema": 1, "scope": "registered-parent RTL simulation, inclusive edges",
                  "sequence": ["6x5", "4x4", "6x5", "4x4"], "seeds": list(seeds),
                  "cases": {c: outputs[c, seeds[0]] for c in CONTROLLERS}}
        for c in CONTROLLERS:
            if any(outputs[c, s] != report["cases"][c] for s in seeds):
                raise ValueError(f"Cycle counts for {c} depend on data")
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-seeds", action="store_true", help="verify both resident matrix images")
    parser.add_argument("--json", type=Path, help="save measured transfer, operation and cycle counts")
    args = parser.parse_args()
    report = run((0, 1) if args.all_seeds else (0,))
    print("Controller  shape   loads config  compute  last read  ready next")
    for control, cases in report["cases"].items():
        for shape, row in zip(report["sequence"], cases, strict=True):
            print(f"{control:10} {shape:>5} {row['loads']:7} {row['config']:5} "
                  f"{row['compute']:8} {row['readback']:10} {row['ready_for_next']:11}")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
