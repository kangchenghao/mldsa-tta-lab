"""Map the runtime-writable controller and three fixed tables to XC7 primitives."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from optimize_schedule import compact
from schedule import ROOT, fixed_table, load_events


FLAGS = "-family xc7 -flatten -noiopad -noclkbuf"


def execute_mapping(yosys, work, top, read_script, inputs, *, timeout=600, flags=FLAGS):
    """Map staged sources in work with identical XC7 options and collect actual cell types."""
    script = (f"{read_script.rstrip()}\nhierarchy -check -top {top}\n"
              f"synth_xilinx {flags} -top {top}\ncheck -assert\nwrite_json map.json\n")
    (work / "map.ys").write_bytes(script.encode("ascii"))
    run = subprocess.run([yosys, "-Q", "-T", "-s", "map.ys"], cwd=work, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout)
    if run.returncode:
        raise RuntimeError(run.stdout[-2000:])
    cells = json.loads((work / "map.json").read_bytes())["modules"][top]["cells"].values()
    physical = Counter(c["type"] for c in cells if c["type"] != "$scopeinfo")
    return {"top": top, "primitive_counts": dict(sorted(physical.items())),
            "source_sha256_lf": {f: sha256((work / f).read_text(encoding="utf8").encode()).hexdigest()
                                 for f in inputs}}


def map_controller(yosys, work, top, table=None):
    work.mkdir()
    source = f"{top}.sv"
    shutil.copyfile(ROOT / "rtl" / source, work / source)
    inputs = [source]
    if table is not None:
        include = "dedicated_table.svh"
        (work / include).write_bytes(table.encode("ascii"))
        inputs.append(include)
    return execute_mapping(yosys, work, top, f"read_verilog -sv -I. {source}", inputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", default="yosys", help="native Yosys or yowasp-yosys")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    yosys = shutil.which(args.yosys)
    if yosys is None:
        parser.error("Yosys with ABC and Xilinx support is required for this experiment.")
    sources = {n: load_events(n) for n in (1, 4)}
    with TemporaryDirectory(prefix="mldsa control mapping ") as raw:
        work = Path(raw)
        mapped = {"tta_all_images": map_controller(yosys, work / "tta", "tta_control")}
        for label in ("stock", "fixed_writes", "packed"):
            lines = ["// Generated from algorithm-level engine events for the hardwired controller."]
            for jobs, stock in sources.items():
                events = stock if label == "stock" else compact(
                    stock, jobs, keep_write_times=(label == "fixed_writes"))
                lines.extend(fixed_table(events, jobs))
            table = "\n".join(lines) + "\n"
            if label == "stock" and table != (ROOT / "rtl/dedicated_table.svh").read_text():
                raise ValueError("The regenerated baseline differs from the shipped table")
            mapped["fixed_" + label] = map_controller(yosys, work / label, "dedicated", table)
    report = {"tool": subprocess.check_output([yosys, "-V"], text=True).strip().split(" (")[0],
              "command": "synth_xilinx " + FLAGS + " -top <controller>",
              "scope": "Controller alone with all ports exposed; XC7 pre-placement primitives. "
                       "Each fixed table supports both one and four jobs. "
                       "The single writable TTA netlist accepts all program images.",
              "controllers": mapped}
    print("Controller               Logic LUT1-6   RAM primitives   Flip-flops")
    for label, row in mapped.items():
        cells = row["primitive_counts"]
        lut = sum(cells.get(f"LUT{i}", 0) for i in range(1, 7))
        ram = sum(n for cell, n in cells.items() if cell.startswith("RAM"))
        ff = sum(n for cell, n in cells.items() if cell.startswith("FD"))
        print(f"{label:22} {lut:14d} {ram:16d} {ff:12d}")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
