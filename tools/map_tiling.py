"""Map the same unpruned data path and the two 8x7 control choices separately."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from map_schedule_control import FLAGS, execute_mapping, map_controller
from tiling import ROOT, fixed_phase_table, program_plans, reordered_plans


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    yosys = shutil.which(args.yosys)
    if yosys is None:
        parser.error("Install Yosys with ABC and Xilinx support, or supply --yosys.")
    with TemporaryDirectory(prefix="tile mapping ") as tmp:
        work = Path(tmp)
        cells = {"tta": map_controller(yosys, work / "tta", "tta_control")}
        plans = reordered_plans("mixed", program_plans("mixed", 5))
        shutil.copyfile(ROOT / "experiments/tiling/dedicated_phase.sv", work / "dedicated.sv")
        (work / "tile_phases.svh").write_bytes(fixed_phase_table(plans).encode("ascii"))
        cells["fixed_mixed"] = execute_mapping(
            yosys, work, "dedicated", "read_verilog -sv -I. dedicated.sv",
            ["dedicated.sv", "tile_phases.svh"],
        )
        shutil.copyfile(ROOT / "rtl/datapath.sv", work / "datapath.sv")
        cells["shared_datapath"] = execute_mapping(
            yosys, work, "mldsa_datapath", "read_verilog -sv datapath.sv", ["datapath.sv"]
        )
    report = {
        "tool": subprocess.check_output([yosys, "-V"], text=True).strip().split(" (")[0],
        "command": f"synth_xilinx {FLAGS} -top <top>",
        "scope": "Isolated, unplaced modules with all ports exposed. Both controllers share "
        "the same separately mapped datapath. The counts describe independent mappings.",
        "modules": cells,
    }
    for name, item in cells.items():
        print(name, item["primitive_counts"])
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_bytes((json.dumps(report, indent=2) + "\n").encode("utf8"))


if __name__ == "__main__":
    main()
