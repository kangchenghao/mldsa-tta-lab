"""Run an 8x7 polynomial product through four launches of the original matrix datapath."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import reference
import schedule
from shape_switch import FIELDS, create_control_files, hex_file, tile_schedule
from verify import ROOT, RTL, SOURCES, TESTS, VECTORS, executable, execute


N, Q = reference.N, reference.Q
ZERO = [0] * N
CARRY = {"carry", "serpentine", "mixed"}
REORDERED = {"serpentine", "mixed"}


class Problem:
    def __init__(self, seed, weights):
        self.seed = seed
        self.matrix = [[reference.matrix_entry(seed, r, c) for c in range(7)] for r in range(8)]
        rows = [[reference.coefficients(poly, weights) for poly in row] for row in self.matrix]
        raw = hashlib.shake_256(b"mldsa-tta-lab:8x7:" + bytes([seed])).digest(7 * N * 4)
        words = [
            (1 << 19) - (int.from_bytes(raw[i : i + 4], "little") & ((1 << 20) - 1))
            for i in range(0, len(raw), 4)
        ]
        self.y = [words[i : i + N] for i in range(0, len(words), N)]
        # Full seven-column schoolbook product is the independent end check.
        self.expected = [reference.schoolbook(row, self.y) for row in rows]
        # Cache individual terms for the per-tile scoreboard, including padded rows.
        self.terms = {
            (r, c, c): reference.schoolbook([rows[r][c]], [self.y[c]])
            for r in range(8)
            for c in range(7)
        }
        self.rows = rows

    def partial(self, matrix_indices, y_indices):
        result = [0] * N
        for a, y in zip(matrix_indices, y_indices, strict=True):
            if a is None or y is None:
                continue
            row, col = a
            key = row, col, y
            if key not in self.terms:
                self.terms[key] = reference.schoolbook([self.rows[row][col]], [self.y[y]])
            result = [(x + term) % Q for x, term in zip(result, self.terms[key], strict=True)]
        return result


@dataclass(frozen=True)
class Tile:
    row: int
    rows: int
    col: int
    cols: int


def tiles(row_cut=4, col_cut=4, column_outer=False):
    bands = [(0, row_cut), (row_cut, 8 - row_cut)]
    columns = [(0, col_cut), (col_cut, 7 - col_cut)]
    result = [Tile(r, h, c, w) for r, h in bands for c, w in columns]
    return sorted(result, key=lambda t: (t.col, t.row)) if column_outer else result


def program_plans(kind, col_cut=4, *, misclear=False):
    if kind == "cached4":
        return tile_schedule(4, range(4)), tile_schedule(4, range(4), forward=False)
    if kind == "existing":
        return schedule.load_events(1), tile_schedule(4, range(4))
    carry = kind in CARRY
    first_bank = int(carry and not misclear)
    return (
        tile_schedule(4, range(col_cut), finish=not carry),
        tile_schedule(4, range(first_bank, first_bank + 7 - col_cut)),
    )


def make_transfer(kind, base, words):
    return [(kind << 36) | ((base + i) << 23) | (w % Q) for i, w in enumerate(words)]


def mixed_tail():
    """Use resident columns 3/4 while the transform pipe converts missing columns 1/2."""
    fwd = schedule.SERVICE["fwd"]
    events = [schedule.Event(0, "fwd", 0, -1, 1), schedule.Event(fwd, "fwd", 0, -1, 2)]
    available = {1: fwd - 1, 2: 2 * fwd - 1, 3: 0, 4: 0}
    # Finish the first row when column 2 becomes available. Other rows can
    # then accumulate concurrently with its inverse on the transform unit.
    order = [
        (0, 3),
        (0, 4),
        (1, 3),
        (1, 4),
        (2, 3),
        (0, 1),
        (2, 4),
        (1, 1),
        (0, 2),
        (1, 2),
        (2, 1),
        (2, 2),
        (3, 3),
        (3, 4),
        (3, 1),
        (3, 2),
    ]
    ready = [0] * 4
    mac = 0
    for row, column in order:
        start = max(mac, available[column])
        events.append(schedule.Event(start, "mac", 0, row, column))
        mac = start + schedule.SERVICE["mac"]
        ready[row] = mac - 1
    xf = 2 * fwd
    for row in range(4):
        start = max(xf, ready[row])
        events.append(schedule.Event(start, "inv", 0, row, -1))
        xf = start + schedule.SERVICE["inv"]
        events.append(schedule.Event(xf - 1, "store", 0, row, -1))
    return sorted(events, key=lambda e: e.tick)


def operand_layout(tile, launch, kind, misclear=False):
    """Map physical y banks to global matrix columns and identify the resident transforms."""
    first_bank = int(kind in CARRY and tile.col != 0 and not misclear)
    columns = {first_bank + i: tile.col + i for i in range(tile.cols)}
    if kind in REORDERED and launch == 2:
        retained = (0, 5, 6) if kind == "mixed" else (0, 5, 6, 3, 4)
        columns = dict(enumerate(retained))
        return columns, set(columns)
    if kind in REORDERED and launch == 3:
        if kind == "mixed":
            return {1: 1, 2: 2, 3: 3, 4: 4}, {3, 4}
        return {1: 1, 2: 2}, set()
    if kind == "cached4" and tile.row:
        return columns, set(range(4))
    return columns, set()


def prepare_run(work, problem, order, kind, counts, stack, *, misclear=False):
    """Emit actual host traffic. Keep matrix banks with unchanged contents and known zero y banks."""
    carry = kind in CARRY
    resident = {}  # physical matrix bank -> (global row, column) or zero
    zero_y = set()
    already_configured = set()
    metadata, expected, transfer_counts = [], [], []
    for k, t in enumerate(order):
        second = int(t.col != 0)
        partial_only = carry and not second
        y_map, resident_y = operand_layout(t, k, kind, misclear)
        req_rows = 0 if partial_only else t.rows
        frozen = kind == "padded"
        fixed_four = kind == "cached4" or (kind == "existing" and t.rows <= 4 and t.cols <= 4)
        fixed_six = frozen or (kind == "existing" and not fixed_four)
        emitted_rows = 6 if fixed_six else 4 if fixed_four else req_rows
        executed_cols = range(5) if fixed_six else range(4) if fixed_four else y_map.keys()
        writes = []
        # Only the requested rows need defined mathematical outputs. A fixed
        # unit may store discarded rows from untouched physical RAM banks.
        for r in range(t.rows):
            for c in executed_cols:
                slot = r * 5 + c
                useful = r < t.rows and c in y_map
                a = (t.row + r, y_map[c]) if useful else resident.get(slot)
                if slot not in resident or a != resident[slot]:
                    resident[slot] = a
                    poly = ZERO if a is None else problem.matrix[a[0]][a[1]]
                    writes.extend(make_transfer(0, slot * N, poly))
        matrix_words = len(writes)
        for c in executed_cols:
            if c in resident_y:
                continue
            y = y_map.get(c)
            if y is None and c in zero_y:
                continue
            writes.extend(make_transfer(1, c * N, ZERO if y is None else problem.y[y]))
            if y is None:
                zero_y.add(c)
            else:
                zero_y.discard(c)
        y_words = len(writes) - matrix_words
        if k == 0:
            twiddles = [int(w, 16) for w in (VECTORS / "zetas.hex").read_text().splitlines()]
            writes.extend(make_transfer(2, 0, twiddles))
        if kind == "cached4":
            selection = int(bool(resident_y))
        elif kind == "existing":
            selection = int(fixed_four)
        else:
            selection = 0 if frozen else second
        config = counts[selection] if stack == "tta" and selection not in already_configured else 0
        if stack == "tta" and kind in REORDERED and 2 <= k < len(counts):
            config = counts[k]
        already_configured.add(selection)
        metadata.append(f"{req_rows * N} {emitted_rows * N} {selection} {config} {len(writes)}")
        hex_file(work / f"loads-{k}.hex", writes, 10)
        transfer_counts.append(
            {"matrix": matrix_words, "y": y_words, "twiddles": N if k == 0 else 0}
        )
        for r in range(6):
            if r >= emitted_rows:
                expected.extend(ZERO)
            elif carry:
                expected.extend(problem.expected[t.row + r])
            else:
                banks = [resident.get(r * 5 + c) for c in range(5)]
                expected.extend(problem.partial(banks, [y_map.get(c) for c in range(5)]))
    hex_file(work / f"gold-{problem.seed}.hex", expected, 6)
    (work / "transactions.txt").write_bytes(("\n".join(metadata) + "\n").encode("ascii"))
    return transfer_counts


def simulate(work, problem, order, kind, stack, image, counts):
    work.mkdir()
    (work / "shapes.hex").write_bytes((image.parent / "shapes.hex").read_bytes())
    args = []
    if kind in ("padded", "existing"):
        args.append("+DISCARD_PADDING")
    if kind in REORDERED and stack == "tta":
        for phase in range(2, len(counts)):
            patch = f"phase{phase}.hex"
            (work / patch).write_bytes((image.parent / patch).read_bytes())
        args.append("+REPLACE_ENTRY")
    traffic = prepare_run(work, problem, order, kind, counts, stack)
    log = execute(
        [
            executable("vvp"),
            image,
            "+TILES",
            *args,
            f"+SEED={problem.seed}",
            f"+FULL_WORDS={counts[0]}",
            f"+SMALL_WORDS={counts[1]}",
        ],
        work,
    )
    if "SHAPES_PASS" not in log.splitlines():
        raise ValueError("Missing completion on all four launches")
    rows = []
    result = [None] * (8 * N)
    additions = 0
    for line in log.splitlines():
        if line.startswith("SHAPE "):
            summary = dict(zip(FIELDS, map(int, line.split()[1:]), strict=True))
            rows.append(summary)
        elif line.startswith("R "):
            _, launch, index, hex_word = line.split()
            tile = order[int(launch)]
            address = tile.row * N + int(index)
            value = int(hex_word, 16)
            if result[address] is None:
                result[address] = value
            else:
                result[address] = (result[address] + value) % Q
                additions += 1
    if result != [v for row in problem.expected for v in row]:
        raise ValueError("Final 8x7 physical readbacks differ from full schoolbook product")
    if len(rows) != 4 or [r["request"] for r in rows] != list(range(4)):
        raise ValueError("Invalid launch count or ordering")
    carry = kind in CARRY
    if additions != (0 if carry else 2048):
        raise ValueError("Host reduction operation count mismatch")
    for tile, r, loads in zip(order, rows, traffic, strict=True):
        phase1 = carry and tile.col == 0
        mapping, retained = operand_layout(tile, r["request"], kind)
        if kind == "padded" or (kind == "existing" and (tile.rows > 4 or tile.cols > 4)):
            row_count, col_count = 6, 5
        elif kind in ("cached4", "existing"):
            row_count, col_count = 4, 4
        else:
            row_count, col_count = tile.rows, len(mapping)
        forwards = col_count - len(retained)
        operations = (
            forwards,
            0 if phase1 else row_count,
            row_count * col_count,
            0 if phase1 else row_count,
        )
        if tuple(r[k] for k in ("fwd", "inverse", "mac", "store")) != operations:
            raise ValueError("Engine operation count mismatch")
        if (
            r["loads"] != sum(loads.values())
            or r["reads"] != (0 if phase1 else tile.rows * N)
            or r["writes"] != operations[3] * N
        ):
            raise ValueError("Traffic or write scoreboard mismatch")
    totals = {
        key: sum(r[key] for r in rows)
        for key in (
            "loads",
            "config",
            "compute",
            "ready_for_next",
            "writes",
            "reads",
            "fwd",
            "inverse",
            "mac",
            "store",
        )
    }
    totals.update({f"{section}_words": sum(r[section] for r in traffic) for section in traffic[0]})
    totals["host_modular_adds"] = additions
    # The destination doubles as partial scratch. Report peak live unfinished words.
    unfinished = set()
    peak = 0
    if not carry:
        for tile in order:
            for r in range(tile.row, tile.row + tile.rows):
                if r in unfinished:
                    unfinished.remove(r)
                else:
                    unfinished.add(r)
            peak = max(peak, len(unfinished) * N)
    totals["peak_partial_words"] = peak
    totals["last_readback"] = sum(r["ready_for_next"] for r in rows[:-1]) + rows[-1]["readback"]
    return {
        "totals": totals,
        "tiles": [
            {
                "row_start": tile.row,
                "row_count": tile.rows,
                "bank_to_global_column": operand_layout(tile, count["request"], kind)[0],
                **count,
                **loaded,
            }
            for tile, count, loaded in zip(order, rows, traffic, strict=True)
        ],
    }


def reordered_plans(kind, plans):
    cached = tile_schedule(4, range(3 if kind == "mixed" else 5), finish=False, forward=False)
    return (*plans, cached, mixed_tail() if kind == "mixed" else plans[1])


def fixed_phase_table(plans):
    return "".join(
        line + "\n"
        for phase, plan in enumerate(plans)
        for line in schedule.fixed_table(plan, phase=phase)
    )


def compile_images(work, kind, col_cut=4):
    work.mkdir()
    plans = program_plans(kind, col_cut)
    counts = create_control_files(work, plans)
    if kind in REORDERED:
        phases = reordered_plans(kind, plans)
        for phase, plan in enumerate(phases[2:4 if kind == "mixed" else 3], start=2):
            replacement = schedule.compile_tta(plan)
            counts.append(len(replacement))
            hex_file(work / f"phase{phase}.hex", replacement, 20)
        (work / "tile_phases.svh").write_text(fixed_phase_table(phases), encoding="ascii")
    variants = ("fixed",) if kind in ("padded", "existing") else ("tta", "fixed")
    images = {}
    for stack in variants:
        number = 0 if stack == "tta" else (2 if kind == "padded" else 1)
        include = RTL if kind == "padded" else work
        out = work / f"{stack}.vvp"
        sources = SOURCES
        if kind in REORDERED and stack == "fixed":
            sources = [
                ROOT / "experiments/tiling/dedicated_phase.sv" if p.name == "dedicated.sv" else p
                for p in SOURCES
            ]
        execute(
            [
                executable("iverilog"),
                "-g2012",
                "-s",
                "shape_switch_tb",
                f"-Pshape_switch_tb.CONTROLLER={number}",
                "-I",
                include,
                "-I",
                RTL,
                "-o",
                out,
                *sources,
                RTL / "parent.sv",
                TESTS / "shape_switch_tb.sv",
            ],
            ROOT,
        )
        images[stack] = out
    return counts, images


def reject_cleared_accumulator(folder, problem, image):
    """Map identical second-block operands AND commands to bank zero instead of bank one."""
    folder.mkdir()
    counts = create_control_files(folder, program_plans("carry", misclear=True))
    prepare_run(folder, problem, tiles(), "carry", counts, "tta", misclear=True)
    try:
        execute(
            [
                executable("vvp"),
                image,
                "+TILES",
                f"+SEED={problem.seed}",
                f"+FULL_WORDS={counts[0]}",
                f"+SMALL_WORDS={counts[1]}",
            ],
            folder,
        )
    except RuntimeError as exc:
        match = re.search(
            r"incorrect physical write request 1 address 0 expected=([0-9a-f]+) got=([0-9a-f]+)",
            str(exc),
            flags=re.IGNORECASE,
        )
        if match:
            wanted, observed = (int(word, 16) for word in match.groups())
            second_only = sum(problem.terms[0, col, col][0] for col in (4, 5, 6)) % Q
            if wanted == problem.expected[0][0] and observed == second_only and wanted != observed:
                return {
                    "launch": 1,
                    "coefficient": 0,
                    "expected": wanted,
                    "observed": observed,
                    "independent_second_tile_only": second_only,
                }
        raise
    raise ValueError("The deliberately cleared accumulator incorrectly passed")


def run(seeds, *, all_splits=False, quick=False):
    report = {
        "schema": 1,
        "scope": "registered-parent RTL, inclusive clock edges through host readback; "
        "host additions are counted operations",
        "matrix_shape": [8, 7],
        "seeds": list(seeds),
        "sha256_u32le": {},
        "negative_control": {},
    }
    records = {}
    weights = reference.inverse_weights()
    with TemporaryDirectory(prefix="mldsa tiles ") as tmp:
        work = Path(tmp)
        choices = [(kind, 4) for kind in ("padded", "existing", "partials", "cached4", "carry")]
        choices += [("serpentine", 5), ("mixed", 5)]
        if not quick:
            choices += [("carry", 3), ("carry", 5)]
        builds = {
            (kind, cut): compile_images(work / f"{kind}-{cut}", kind, cut) for kind, cut in choices
        }
        for seed in seeds:
            problem = Problem(seed, weights)
            data = b"".join(x.to_bytes(4, "little") for row in problem.expected for x in row)
            report["sha256_u32le"][str(seed)] = hashlib.sha256(data).hexdigest()
            cases = []
            for (kind, cut), (counts, images) in builds.items():
                splits = [(4, cut, False)]
                if kind == "cached4":
                    splits = [(4, 4, True)]
                if kind in ("padded", "existing"):
                    rows = range(2, 7) if all_splits else (4, 6)
                    cols = range(2, 6) if all_splits else (4, 5)
                    splits = [(r, c, outer) for r in rows for c in cols for outer in (False, True)]
                    if quick:
                        splits = [(5, 5, True)] if kind == "padded" else [(4, 4, True)]
                for r, c, outer in splits:
                    for stack, image in images.items():
                        label = f"{kind}-{stack}-r{r}-c{c}-{'columns' if outer else 'rows'}"
                        cases.append(
                            (
                                label,
                                (
                                    work / f"{label}-seed{seed}",
                                    problem,
                                    tiles(r, c, outer),
                                    kind,
                                    stack,
                                    image,
                                    counts,
                                ),
                            )
                        )
            with ThreadPoolExecutor(max_workers=3) as pool:
                jobs = {label: pool.submit(simulate, *args) for label, args in cases}
                current = {label: job.result() for label, job in jobs.items()}
            if records and current != records:
                raise ValueError("Data-dependent cycle or operation counts")
            records = current
            report["negative_control"][str(seed)] = reject_cleared_accumulator(
                work / f"negative-{seed}", problem, builds["carry", 4][1]["tta"]
            )
        for kind, cut in choices:
            if kind in ("padded", "existing"):
                continue
            order = "columns" if kind == "cached4" else "rows"
            a = records[f"{kind}-tta-r4-c{cut}-{order}"]["totals"]
            b = records[f"{kind}-fixed-r4-c{cut}-{order}"]["totals"]
            if any(a[k] != b[k] for k in a if k != "config"):
                raise ValueError(
                    "The matched fixed and runtime controls differ beyond configuration"
                )
    report["cases"] = {label: row["totals"] for label, row in records.items()}
    # Preserve all measured totals; include per-launch details once for each
    # benchmark policy, selecting the fastest readback for each padding policy.
    examples = [
        min(
            (k for k in records if k.startswith(kind + "-")),
            key=lambda k: records[k]["totals"]["last_readback"],
        )
        for kind in ("padded", "existing")
    ]
    examples += [
        "partials-tta-r4-c4-rows",
        "cached4-tta-r4-c4-columns",
        "carry-tta-r4-c4-rows",
        "serpentine-tta-r4-c5-rows",
        "mixed-tta-r4-c5-rows",
    ]
    report["launches"] = {label: records[label]["tiles"] for label in examples}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all-seeds", action="store_true", help="verify independent 8x7 products on both seeds"
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--all-splits",
        action="store_true",
        help="test all 40 two-by-two padded row/column partitions and traversal orders",
    )
    scope.add_argument(
        "--quick",
        action="store_true",
        help="run one representative split per policy and the accumulator negative control",
    )
    parser.add_argument("--json", type=Path, help="write measured per-launch counters")
    parser.add_argument(
        "--check", type=Path,
        help="compare all selected cycle counts, output hashes and negative tests with a saved full run",
    )
    args = parser.parse_args()
    measured = run((0, 1) if args.all_seeds else (0,), all_splits=args.all_splits, quick=args.quick)
    if args.check:
        saved = json.loads(args.check.read_bytes())
        for field in ("sha256_u32le", "negative_control", "cases"):
            for key, value in measured[field].items():
                if saved[field].get(key) != value:
                    raise ValueError(f"Recorded evidence differs for {field}/{key}")
    print("Case                               Compute   Last read   Ready next   Host modular adds")
    for label, r in measured["cases"].items():
        print(
            f"{label:33} {r['compute']:8} {r['last_readback']:11} {r['ready_for_next']:12} {r['host_modular_adds']:19}"
        )
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_bytes((json.dumps(measured, indent=2) + "\n").encode("utf8"))


if __name__ == "__main__":
    main()
