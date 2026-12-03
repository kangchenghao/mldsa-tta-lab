"""Map both full registered parents for a normalization profile, before placement."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from run import DEFERRED, HERE, SERVICE, SOURCES, prepare
from map_schedule_control import FLAGS, execute_mapping


def map_word(work, yosys):
    work.mkdir(parents=True)
    shutil.copyfile(HERE / "inv256.svh", work / "inv256.svh")
    wrapper = """module scale_word(input wire clk, input wire [22:0] x, output reg [22:0] y);
`include "inv256.svh"
always @(posedge clk) y <= normalize_256(x);
endmodule
"""
    (work / "scale_word.sv").write_text(wrapper, encoding="ascii")
    return execute_mapping(yosys, work, "scale_word", "read_verilog -sv -I. scale_word.sv",
                           ["inv256.svh", "scale_word.sv"])


def map_profile(work, yosys, service):
    results = {}
    for tta, name in enumerate(("dedicated", "tta")):
        folder = work / name
        prepare(folder, service)
        read = (f"read_verilog -sv -I. {' '.join(SOURCES)}\n"
                f"chparam -set PROGRAMMABLE {tta} mldsa_parent")
        inputs = [*SOURCES, "dedicated_table.svh"]
        if service == DEFERRED:
            inputs.extend(("deferred_store.svh", "inv256.svh"))
        results[name] = execute_mapping(yosys, folder, "mldsa_parent", read, inputs)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    ys = shutil.which(args.yosys)
    if not ys:
        parser.error("provide a Yosys executable with the Xilinx flow and ABC")
    with TemporaryDirectory(prefix="mldsa inv map ") as raw:
        work = Path(raw)
        word = map_word(work / "scale_word", ys)
        profiles = {name: map_profile(work / name, ys, service) for name, service in
                    (("existing", SERVICE), ("deferred", DEFERRED))}
    report = {"tool": subprocess.check_output([ys, "-V"], text=True).strip().split(" (")[0],
              "command": "synth_xilinx " + FLAGS + " -top mldsa_parent",
              "scope": "XC7 before placement. Both parents run the same retimed tables per profile. "
                       "The separate scale_word count includes its 23-bit output register.",
              "scale_word": word, "profiles": profiles}
    for name, sides in profiles.items():
        for side, row in sides.items():
            cells = row["primitive_counts"]
            print(name, side, {key: cells.get(key, 0) for key in ("DSP48E1", "RAMB36E1", "RAMB18E1")},
                  "logic LUT", sum(cells.get(f"LUT{i}", 0) for i in range(1, 7)),
                  "FF", sum(n for kind, n in cells.items() if kind.startswith("FD")))
            if [cells.get(k, 0) for k in ("DSP48E1", "RAMB36E1", "RAMB18E1")] != [4, 51, 10]:
                raise SystemExit("Inspect the changed DSP/BRAM mapping before claiming the same resource budget")
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
