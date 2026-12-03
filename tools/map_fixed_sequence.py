"""Compare two hardwired encodings on XC7 with the same schedule and same parent."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from fixed_sequence import SOURCE, stage
from map_schedule_control import FLAGS, execute_mapping
from optimize_schedule import compact
from schedule import ROOT, load_events


def map_variant(yosys, work, seq, parent, flags):
    top = "mldsa_parent" if parent else "dedicated"
    if seq:
        shutil.copyfile(work / SOURCE.name, work / "dedicated.sv")
    else:
        shutil.copyfile(ROOT / "rtl/dedicated.sv", work / "dedicated.sv")
    sources = ["dedicated.sv"]
    if parent:
        others = ["datapath.sv", "tta_control.sv", "mldsa_accel.sv", "parent.sv"]
        for name in others:
            shutil.copyfile(ROOT / "rtl" / name, work / name)
        sources = [others[0], sources[0], *others[1:]]
    defines = "-DMLDSA_SEQUENCE_AS_DEDICATED" if seq else ""
    read = f"read_verilog -sv -I. {defines} {' '.join(sources)}"
    if parent:
        read += "\nchparam -set PROGRAMMABLE 0 mldsa_parent"
    return execute_mapping(yosys, work, top, read,
                           [*sources, "sequence_table.svh" if seq else "dedicated_table.svh"],
                           flags=flags)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--controller-only", action="store_true", help="skip full-parent synthesis")
    parser.add_argument("--no-wide-lut", action="store_true",
                        help="apply synth_xilinx -nowidelut equally to every mapped variant")
    args = parser.parse_args()
    yosys = shutil.which(args.yosys)
    if not yosys:
        parser.error("Specify a Yosys executable with Xilinx support and ABC.")
    stock = {n: load_events(n) for n in (1, 4)}
    variants = {"stock": stock, "packed": {n: compact(plan, n) for n, plan in stock.items()}}
    flags = FLAGS + (" -nowidelut" if args.no_wide_lut else "")
    result = {}
    with TemporaryDirectory(prefix="fixed sequence map ") as raw:
        for label, plans in variants.items():
            for seq in (False, True):
                for parent in ([False] if args.controller_only else [False, True]):
                    name = f"{label}_{'sequence' if seq else 'absolute'}_{'parent' if parent else 'control'}"
                    work = Path(raw) / name
                    stage(work, plans)
                    row = result[name] = map_variant(yosys, work, seq, parent, flags)
                    cells = row["primitive_counts"]
                    lut = sum(cells.get(f"LUT{i}",0) for i in range(1,7))
                    fd = sum(v for k,v in cells.items() if k.startswith("FD"))
                    print(f"{name:30} {lut:5d} logic LUT1-6  {fd:4d} FF  "
                          f"{cells.get('DSP48E1',0)} DSP", flush=True)
    if args.output:
        report = {"scope": "XC7 synthesis before placement; no clock constraint or routed timing. "
                           "Unrestricted top-level ports; both fixed variants implement both table entries.",
                  "flow": f"synth_xilinx {flags} -top <top>",
                  "tool": subprocess.check_output([yosys, "-V"], text=True).strip().split(" (")[0],
                  "variants": result}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
