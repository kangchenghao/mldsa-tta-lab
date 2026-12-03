"""Map the shape-switch controllers alone and inside the common Xilinx 7-series parent."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from map_schedule_control import FLAGS, execute_mapping, map_controller
from schedule import ROOT, load_events
from shape_switch import compact_schedule, fixed_table


SOURCES = ("datapath.sv", "dedicated.sv", "tta_control.sv", "mldsa_accel.sv", "parent.sv")


def map_parent(yosys, folder, programmable, table):
    folder.mkdir()
    for source in SOURCES:
        shutil.copyfile(ROOT / "rtl" / source, folder / source)
    (folder / "dedicated_table.svh").write_bytes(table.encode("ascii"))
    read = (f"read_verilog -sv -I. {' '.join(SOURCES)}\n"
            f"chparam -set PROGRAMMABLE {int(programmable)} mldsa_parent\n")
    return execute_mapping(yosys, folder, "mldsa_parent", read, [*SOURCES, "dedicated_table.svh"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", default="yosys", help="native or yowasp-yosys with ABC support")
    parser.add_argument("--json", type=Path, help="save all primitive counts and input checksums")
    args = parser.parse_args()
    yosys = shutil.which(args.yosys)
    if not yosys:
        parser.error("Install Yosys with ABC and Xilinx support, or supply --yosys.")
    full = load_events(1)
    stock = (ROOT / "rtl" / "dedicated_table.svh").read_text(encoding="ascii")
    # Give the single-shape fixed decoder no unreachable four-job table.
    # Duplicating the truth table for the selector lets synthesis remove it.
    variants = {"tta": stock, "fixed_both": fixed_table((full, compact_schedule())),
                "fixed_6x5_only": fixed_table((full, full)), "fixed_stock_one_or_four_jobs": stock}
    report = {"tool": subprocess.check_output([yosys, "-V"], text=True).strip().split(" (")[0],
              "command": f"synth_xilinx {FLAGS} -top <top>",
              "scope": "XC7 pre-placement; report both the isolated controller and the flattened "
                       "registered parent with unrestricted host inputs. Fixed control can prune "
                       "datapath address banks outside its reachable schedules.",
              "variants": {}}
    with TemporaryDirectory(prefix="shape mapping ") as tmp:
        for name, table in variants.items():
            programmable = name == "tta"
            top = "tta_control" if programmable else "dedicated"
            print(f"Mapping {name}", flush=True)
            folder = Path(tmp) / name
            folder.mkdir()
            report["variants"][name] = {
                "controller": map_controller(yosys, folder / "control", top,
                                             None if programmable else table),
                "parent": map_parent(yosys, folder / "parent", programmable, table)}
    print("Variant                     Boundary    LUT1-6   FD*  DSP48    RAMB18    RAMB36")
    for name, pair in report["variants"].items():
        for group, mapped in pair.items():
            cells = mapped["primitive_counts"]
            lut = sum(cells.get(f"LUT{i}", 0) for i in range(1, 7))
            ff = sum(n for k, n in cells.items() if k.startswith("FD"))
            print(f"{name:28} {group:10} {lut:6} {ff:5} {cells.get('DSP48E1', 0):6} "
                  f"{cells.get('RAMB18E1', 0):8} {cells.get('RAMB36E1', 0):9}")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
