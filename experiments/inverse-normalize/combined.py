"""Run the deferred-inverse datapath with a literal-only, 28-bit writable store."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from run import ROOT, SOURCES, DEFERRED, prepare, simulate_case, executable, execute
from literal_width import apply_one_lane, narrow_word
from map_schedule_control import FLAGS, execute_mapping
from schedule import program_image


def images(work, plans):
    rom = [0]*256
    counts = {}
    for jobs, base in ((1, 0), (4, 64)):
        image, size = program_image(plans[jobs], jobs, stage_operands=False)
        for word in image:
            narrow_word(word, 1)  # Reject additional lanes or operand-register commands.
        rom[base:base+size] = image[base:base+size]
        counts[jobs] = size
    (work / "program.hex").write_bytes("".join(f"{w:020x}\n" for w in rom).encode("ascii"))
    return counts


def measure(work, yosys=None):
    plans, _, bounds = prepare(work, DEFERRED)
    counts = images(work, plans)
    if counts != {1:47, 4:188}:
        raise ValueError("Combined profile needs one issue per occupied clock edge")
    apply_one_lane(work)
    exe = work / "narrow.vvp"
    execute([executable("iverilog"), "-g2012", "-s", "parent_tb", "-Pparent_tb.PROGRAMMABLE=1",
             "-I", ".", "-I", ROOT / "tests", "-o", exe, *SOURCES, ROOT / "tests/parent_tb.sv"], work)
    rows = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        cases = {(jobs, seed): pool.submit(simulate_case, work, exe, plans[jobs], jobs, seed,
                                           counts[jobs], DEFERRED)
                  for jobs in (1, 4) for seed in (0, 1) }
        for (jobs, seed), result in cases.items():
            row = result.result()
            if row["core_cycles"] != bounds[jobs]:
                raise ValueError("Narrowed store changed the transform-chain latency")
            rows[f"{jobs}j_s{seed}"] = row
    report = {"packet_bits": 28, "jobs_seeds": rows}
    if yosys:
        script = f"read_verilog -sv -I. {' '.join(SOURCES)}\nchparam -set PROGRAMMABLE 1 mldsa_parent"
        source_names = [*SOURCES, "dedicated_table.svh", "deferred_store.svh", "inv256.svh"]
        report["mapping"] = execute_mapping(yosys, work, "mldsa_parent", script, source_names)
        report["tool"] = subprocess.check_output([yosys, "-V"], text=True).split(" (")[0].strip()
        report["command"] = f"synth_xilinx {FLAGS} -top mldsa_parent"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", help="also map the combined registered parent to XC7")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--check", action="store_true", help="compare the measured RTL results with the repository")
    args = parser.parse_args()
    yosys = shutil.which(args.yosys) if args.yosys else None
    if args.yosys and not yosys:
        parser.error("Could not find the specified Yosys executable")
    with TemporaryDirectory(prefix="mldsa combined ") as raw:
        report = measure(Path(raw)/"work", yosys)
    if args.check:
        reference = json.loads((ROOT/"evidence"/"combined_profile.json").read_text(encoding="utf8"))
        if report["jobs_seeds"] != reference["jobs_seeds"] or report["packet_bits"] != reference["packet_bits"]:
            raise ValueError("Combined profile differs from the checked-in measurements")
    for case in ("1j_s0", "4j_s0"):
        row = report["jobs_seeds"][case]
        print(f"{case}: {row['core_cycles']:,} core cycles, {row['cold_readback_cycles']:,} cold readback cycles, "
              f"{row['program_words']} program words.")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
