"""Compare narrower literal packet formats using the same TTA controller RTL."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from issue_width import choose_plans
from map_schedule_control import FLAGS, execute_mapping, map_controller
from schedule import fixed_table, program_image
from verify import ROOT, RTL, TESTS, executable, execute
from workbench import measure


SOURCE = ROOT / "experiments" / "literal-width" / "tta_literal.sv"


def native_source(lanes):
    """Keep the production state machine and narrow the store at its declaration."""
    source = (RTL / "tta_control.sv").read_text(encoding="utf8")
    high = 17 + 11*lanes - 1
    expanded = ["    wire [76:0] instruction;",
                f"    assign instruction[76:60] = control_store[address][{high} -: 17];"]
    for lane in range(4):
        fields = "{4'b0, control_store[address][%d +: 11]}" % (11*lane) if lane < lanes else "15'b0"
        expanded.append(f"    assign instruction[{15*lane} +: 15] = {fields};")
    for old, new in (
            ("module tta_control(", "module tta_literal_native("),
            ("[76:0] cfg_word", f"[{high}:0] cfg_word"),
            ("[76:0] control_store", f"[{high}:0] control_store"),
            ("    wire [76:0] instruction = control_store[address];", "\n".join(expanded))):
        if source.count(old) != 1:
            raise ValueError(f"Production controller does not have the expected declaration: {old}")
        source = source.replace(old, new)
    return source


def narrow_word(word, lanes):
    narrow = (word >> 60) << (11*lanes)
    for lane in range(4):
        move = (word >> (15*lane)) & 0x7fff
        if (move and lane >= lanes) or move >> 11:
            raise ValueError(f"Slot {lane} does not fit the literal format: {move:04x}")
        narrow |= move << (11*lane)
    return narrow


def files(work, plans, lanes):
    words = [0]*256
    counts = {}
    for jobs, base in ((1, 0), (4, 64)):
        rom, count = program_image(plans[jobs][f"literal-{lanes}"], jobs, stage_operands=False)
        words[base:base+count] = rom[base:base+count]
        counts[jobs] = count
    for name, entries, digits in (
            ("expanded", words, 20),
            ("literal", [narrow_word(w, lanes) for w in words], (17+11*lanes+3)//4)):
        (work / (name + ".hex")).write_bytes("".join(f"{w:0{digits}x}\n" for w in entries).encode("ascii"))
    return counts


def check_protocol(work, lanes, plans):
    counts = files(work, plans, lanes)
    image = work / "protocol.vvp"
    native = work / "tta_literal_native.sv"
    native.write_bytes(native_source(lanes).encode("utf8"))
    execute([executable("iverilog"), "-g2012", "-s", "literal_width_tb",
             f"-Pliteral_width_tb.LANES={lanes}", "-o", image,
             RTL / "tta_control.sv", SOURCE, native, TESTS / "literal_width_tb.sv"], work)
    log = execute([executable("vvp"), image], work)
    summary = re.findall(r"^LITERAL_PASS lanes=(\d+) checks=(\d+)$", log, re.M)
    completed = dict((int(j), int(n)) for j, n in re.findall(r"^LITERAL_DONE jobs=(\d+) packets=(\d+)$", log, re.M))
    if len(summary) != 1 or int(summary[0][0]) != lanes or counts != completed:
        raise ValueError("Masked and full controller run incomplete")
    width = 17 + 11*lanes
    return dict(packet_bits=width, issued_packets=counts, compared_clock_edges=int(summary[0][1]),
                encoded_program_bits={j:width*n for j,n in counts.items()})


def mapping(yosys, work, lanes):
    names = ["tta_control.sv", SOURCE.name]
    shutil.copyfile(RTL / names[0], work / names[0])
    shutil.copyfile(SOURCE, work / SOURCE.name)
    setup = f"read_verilog -sv {' '.join(names)}\nchparam -set LANES {lanes} tta_literal"
    return execute_mapping(yosys, work, "tta_literal", setup, names)


def apply_one_lane(rtl):
    """Replace the programmable controller and its config link in a staged parent."""
    control = native_source(1).replace("tta_literal_native", "tta_control", 1)
    (rtl / "tta_control.sv").write_bytes(control.encode("utf8"))
    accel_path = rtl / "mldsa_accel.sv"
    accel = accel_path.read_text(encoding="utf8")
    original_link = ".cfg_word(cfg_word)"
    if accel.count(original_link) != 1:
        raise ValueError("Could not identify the TTA programming port")
    accel_path.write_bytes(
        accel.replace(original_link, ".cfg_word({cfg_word[76:60],cfg_word[10:0]})").encode("utf8"))


def stage_one_lane_parent(rtl):
    rtl.mkdir()
    for name in ("datapath.sv", "dedicated.sv", "dedicated_table.svh", "mldsa_accel.sv", "parent.sv"):
        shutil.copyfile(RTL / name, rtl / name)
    apply_one_lane(rtl)


def map_parent_pair(root, yosys):
    names = ["datapath.sv", "dedicated.sv", "tta_control.sv", "mldsa_accel.sv", "parent.sv"]
    sources = [*names, "dedicated_table.svh"]
    full, narrow = root / "full", root / "narrow"
    root.mkdir()
    full.mkdir()
    for name in sources:
        shutil.copyfile(RTL / name, full / name)
    stage_one_lane_parent(narrow)
    script = f"read_verilog -sv -I. {' '.join(names)}\nchparam -set PROGRAMMABLE 1 mldsa_parent"
    return {label:execute_mapping(yosys, path, "mldsa_parent", script, sources)
            for label,path in (("full",full),("narrow",narrow))}


def check_one_lane_parent(root, plans):
    rtl = root / "rtl"
    stage_one_lane_parent(rtl)
    result = {}
    for jobs in (1,4):
        seeds = []
        for seed in (0,1):
            test = {"literal-1": plans[jobs]["literal-1"]}
            pair = measure(root / f"j{jobs}-s{seed}", test, jobs, seed,
                           literal_plans=test, tta_rtl=rtl)["literal-1"]
            keys = ("core_cycles", "program_words", "cold_readback_cycles", "checked_coefficients")
            seeds.append({side:{k:values[k] for k in keys} for side,values in pair.items()})
        if seeds[0] != seeds[1]:
            raise ValueError("Narrow store timings differ across matrix fixtures")
        result[jobs] = seeds[0]
    return dict(matrix_seed_indices=[0,1], jobs=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", help="map standalone controllers to XC7 using this Yosys executable")
    parser.add_argument("--parent", action="store_true",
                        help="check the 28-bit control store in both complete parent workloads")
    parser.add_argument("--map-parents", action="store_true",
                        help="also map both programmable parent variants (requires --yosys)")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    yosys = shutil.which(args.yosys) if args.yosys else None
    if args.yosys and not yosys:
        parser.error("Could not find the specified Yosys executable")
    if args.map_parents and not yosys:
        parser.error("--map-parents requires --yosys")
    plans = {jobs:choose_plans(jobs) for jobs in (1,4)}
    report = {"scope":"Original, port adapter and narrower store compared on identical legal literal words. "
                       "Each optional map is a standalone XC7 controller before placement.",
              "profiles":{}}
    with TemporaryDirectory(prefix="tta literal width ") as raw:
        root = Path(raw)
        if yosys:
            report["tool"] = subprocess.check_output([yosys,"-V"],text=True).split(" (")[0].strip()
            report["command"] = "synth_xilinx " + FLAGS + " -top <controller>"
            report["full_width_map"] = map_controller(yosys, root/"four", "tta_control")
            stock = (RTL / "dedicated_table.svh").read_text(encoding="ascii")
            report["fixed_stock_map"] = map_controller(yosys, root/"fixed", "dedicated", stock)
        for lanes in (1,2,3):
            work = root / str(lanes)
            work.mkdir()
            row = check_protocol(work, lanes, plans)
            if yosys:
                row["port_adapter_mapping"] = mapping(yosys, work, lanes)
                name = "tta_literal_native.sv"
                row["narrow_store_mapping"] = execute_mapping(
                    yosys, work, "tta_literal_native", "read_verilog -sv " + name, [name])
                fixed = [line for jobs in (1,4)
                         for line in fixed_table(plans[jobs][f"literal-{lanes}"], jobs)]
                row["matched_fixed_mapping"] = map_controller(
                    yosys, root/f"fixed-{lanes}", "dedicated", "\n".join(fixed)+"\n")
            report["profiles"][lanes] = row
            print(f"{lanes} lanes, {row['packet_bits']} bits/word: "
                  f"{row['issued_packets'][1]} / {row['issued_packets'][4]} words, "
                  f"{row['compared_clock_edges']:,} pin comparisons under stalls.")
        if args.parent:
            report["narrow_1_lane_parent_rtl"] = check_one_lane_parent(root, plans)
            print("28-bit store: both fixtures and batch sizes passed complete parent RTL and readback.")
        if args.map_parents:
            report["registered_parent_mapping"] = map_parent_pair(root / "parents", yosys)
    if args.json:
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")


if __name__ == "__main__":
    main()
