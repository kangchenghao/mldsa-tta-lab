"""Compare absolute-time and event-indexed hardwired controllers on identical packets."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from optimize_schedule import compact
import schedule
from verify import ROOT, RTL, TESTS, VECTORS, execute, executable
from workbench import read_measurement


SOURCE = ROOT / "experiments/fixed-sequence/dedicated_sequence.sv"
FIELDS = (("x_inv", 1), ("x_job", 2), ("x_poly", 3), ("m_job", 2), ("m_row", 3),
          ("m_col", 3), ("s_job", 2), ("s_row", 3))


def encoded_tables(plans):
    """Return a synthesizable lookup table and its generator-level round-trip check."""
    banks = [schedule.packets(plans[jobs]) for jobs in (1, 4)]
    pc_bits = max(1, (max(map(len, banks)) - 1).bit_length())
    gaps = [b[0] - a[0] - 1 for bank in banks for a, b in zip(bank, bank[1:])]
    gap_bits = max(1, max(gaps, default=0).bit_length())
    width = 1 + gap_bits + 3 + sum(n for _, n in FIELDS)
    table = [f"localparam integer PC_BITS={pc_bits}, GAP_BITS={gap_bits}, WORD_BITS={width};",
             "function [WORD_BITS-1:0] lookup(input [PC_BITS:0] address);",
             "    begin", "        case (address)"]
    for bank_id, bank in enumerate(banks):
        tick = 0
        for index, (expected_tick, group) in enumerate(bank):
            if tick != expected_tick or tick >= 2**18:
                raise ValueError(f"Absolute timeline mismatch in bank {bank_id} at {index}")
            final = index == len(bank)-1
            gap = 0 if final else bank[index + 1][0] - expected_tick - 1
            values = dict(field for event in group for field in schedule.fixed_fields(event))
            mask = sum(1 << (event.descriptor()[0] - 1) for event in group)
            word = (int(final) << gap_bits | gap) << 3 | mask
            for field, n in FIELDS:
                word = (word << n) | values.get(field, 0)
            # Decode each descriptor independently using the same socket layout
            # as the TTA; catch a swapped or truncated register in this format.
            remaining = word
            decoded = {}
            for field, n in reversed(FIELDS):
                decoded[field] = remaining & ((1 << n) - 1)
                remaining >>= n
            x = (decoded["x_inv"] << 8) | (decoded["x_job"] << 6) | (decoded["x_poly"] << 3)
            m = (decoded["m_job"] << 6) | (decoded["m_row"] << 3) | decoded["m_col"]
            s = (decoded["s_job"] << 6) | (decoded["s_row"] << 3)
            sockets = [(port, value) for port, value in enumerate((x,m,s), 1)
                       if (remaining & 7) >> (port-1) & 1]
            if sockets != sorted(e.descriptor() for e in group) or bool(remaining >> (3+gap_bits)) != final:
                raise ValueError(f"Descriptor round trip failed in bank {bank_id} at {index}")
            tick += 1 + ((remaining >> 3) & ((1 << gap_bits) - 1))
            address = (bank_id << pc_bits) + index
            table.append(f"            {pc_bits+1}'d{address}: lookup = {width}'h{word:x};")
    table.extend(["            default: lookup = 0;", "        endcase", "    end", "endfunction"])
    return "\n".join(table) + "\n"


def stage(work, plans):
    work.mkdir(parents=True)
    shutil.copyfile(SOURCE, work / SOURCE.name)
    fixed = sum((schedule.fixed_table(plans[n], n) for n in (1, 4)), [])
    (work / "dedicated_table.svh").write_bytes(("\n".join(fixed)+"\n").encode())
    (work / "sequence_table.svh").write_bytes(encoded_tables(plans).encode())


def compare_pins(work, plans):
    image = work / "protocol.vvp"
    execute([executable("iverilog"), "-g2012", "-s", "fixed_sequence_tb", "-I", work,
             "-o", image, RTL / "dedicated.sv", work / SOURCE.name,
             TESTS / "fixed_sequence_tb.sv"], work)
    log = execute([executable("vvp"), image], work)
    got = re.search(r"^SEQUENCER_PASS checks=(\d+) edges=(\d+) bundles=(\d+) stalled=(\d+)$", log, re.M)
    expected_packets = sum(len(schedule.packets(plan)) for plan in plans.values())
    if not got or int(got[3]) != expected_packets or int(got[4]) < expected_packets:
        raise ValueError(f"Control coverage incomplete: {log[-500:]}")
    return dict(zip(("pin_comparisons", "clock_edges", "packets_accepted", "stalled_edges"),
                    map(int, got.groups())))


def compare_parent(work, plans):
    vectors = work / "vectors"
    vectors.mkdir()
    for file in VECTORS.glob("*.hex"):
        shutil.copyfile(file, vectors / file.name)
    images = {}
    for name, ctrl, defines in (("absolute", RTL / "dedicated.sv", []),
                                ("sequence", work / SOURCE.name, ["-DMLDSA_SEQUENCE_AS_DEDICATED"])):
        image = work / (name + ".vvp")
        execute([executable("iverilog"), "-g2012", *defines, "-s", "parent_tb",
                 "-Pparent_tb.PROGRAMMABLE=0", "-I", work, "-I", RTL, "-I", TESTS, "-o", image,
                 RTL / "datapath.sv", ctrl, RTL / "tta_control.sv", RTL / "mldsa_accel.sv",
                 RTL / "parent.sv", TESTS / "parent_tb.sv"], work)
        images[name] = image

    def run(inputs):
        jobs, seed = inputs
        results = []
        for image in images.values():
            log = execute([executable("vvp"), image, f"+JOBS={jobs}", f"+SEED={seed}",
                           "+WORKBENCH", "+HOST_FIRST_ROW=0"], work)
            results.append(read_measurement(log, plans[jobs], jobs, seed, 0, 0))
        if results[0] != results[1]:
            raise ValueError(f"Parent trace mismatch for {jobs} jobs, seed {seed}")
        sample = results[0]
        return dict(jobs=jobs, seed=seed, compute=sample["core_cycles"],
                    cold_readback=sample["cold_readback_cycles"], words=sample["checked_coefficients"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(run, ((j,s) for j in (1, 4) for s in (0, 1))))


def probe_plans():
    # Protocol-only ROM: a one-entry program, an adjacent issue, a 65,535-edge
    # wait and descriptors at the maximum encoded values. No arithmetic run.
    return {1: [schedule.Event(0, "store", 3, 7, -1)],
            4: [schedule.Event(0, "fwd", 3, -1, 7), schedule.Event(0, "mac", 3, 7, 7),
                schedule.Event(1, "store", 3, 7, -1), schedule.Event(65537, "inv", 3, 7, -1)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol-only", action="store_true",
                        help="run the three controller pin/stall checks, skipping parent datapath simulations")
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    stock = {n: schedule.load_events(n) for n in (1, 4)}
    report = {"scope": "After synchronous reset, compare all binary control pins including "
                       "idle/stalled descriptors. The registered-parent runs check arithmetic and timing.",
              "experiments": {}}
    with TemporaryDirectory(prefix="fixed sequence ") as root:
        for name, plans in (("stock", stock), ("packed", {n: compact(plan, n) for n, plan in stock.items()}),
                            ("protocol_boundary", probe_plans())):
            work = Path(root) / name
            stage(work, plans)
            row = {"control": compare_pins(work, plans),
                   "sequence_table_sha256": sha256((work / "sequence_table.svh").read_bytes()).hexdigest()}
            if name != "protocol_boundary" and not options.protocol_only:
                row["parent_pair_runs"] = compare_parent(work, plans)
            report["experiments"][name] = row
            print(f"{name}: {row['control']}", flush=True)
    if options.output:
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
