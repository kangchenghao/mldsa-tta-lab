"""Trace same-clock address paths in two flattened Xilinx 7-series netlists."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SOURCES = "datapath.sv tta_control.sv dedicated.sv mldsa_accel.sv parent.sv"
FLAGS = "-flatten -family xc7 -noiopad -noclkbuf -top mldsa_parent"


def require(condition, context):
    if not condition:
        raise ValueError(context)


class Netlist:
    def __init__(self, top):
        self.cells = top["cells"]
        self.nets = top["netnames"]
        self.ports = top["ports"]
        self.clk = self.ports["clk"]["bits"]
        self.fanout = defaultdict(set)
        for name, cell in self.cells.items():
            for pin, bits in cell["connections"].items():
                if cell["port_directions"][pin] == "input":
                    for bit in bits:
                        if isinstance(bit, int):
                            self.fanout[bit].add((name, pin))

    def sinks(self, wires):
        """Reach sequential pins through combinational logic, stopping at cells."""
        pending = list(wires)
        visited = set()
        found = set()
        while pending:
            bit = pending.pop()
            if bit in visited:
                continue
            visited.add(bit)
            for name, pin in self.fanout[bit]:
                cell = self.cells[name]
                if cell["type"].startswith(("LUT", "MUXF", "CARRY", "INV", "BUF")):
                    for output, bits in cell["connections"].items():
                        if cell["port_directions"][output] == "output":
                            pending.extend(b for b in bits if isinstance(b, int))
                else:
                    found.add((name, pin))
        return found

    def same_clock_ff_q(self, stops, context):
        require(stops, context + ": no register found")
        outputs = set()
        for name, pin in stops:
            cell = self.cells[name]
            require(pin == "D" and cell["type"].startswith("FD") and
                    cell["connections"]["C"] == self.clk, context + ": " + name + "/" + pin)
            outputs.update(cell["connections"]["Q"])
        return outputs

    def ram_pins(self, stops, memory, permitted, clock_pin):
        reached = []
        for name, pin in stops:
            cell = self.cells[name]
            if memory in name and cell["type"].startswith("RAM") and pin in permitted:
                require(cell["connections"][clock_pin] == self.clk, "Unexpected clock at " + name)
                reached.append((name, pin))
        return reached


def trace_group(net, side, port):
    bits = net.ports[port]["bits"]
    if port == "cfg_addr" and side == "dedicated":
        require(all(not net.sinks([b]) for b in bits), "Dedicated unexpectedly has a configuration sink")
        return {"unused_top_bits": len(bits)}
    groups = {}
    host_response = set(net.ports["out_read_data"]["bits"])
    for i, bit in enumerate(bits):
        context = f"{side}/{port}[{i}]"
        launch = net.same_clock_ff_q(net.sinks([bit]), context + " launch")
        require(len(launch) == 1, context + ": launch must have a unique source")
        first = net.sinks(launch)
        if port == "load_addr":
            capture = net.same_clock_ff_q(first, context + " captured loader address")
            require(capture == {net.nets["core.dp.load_address_q"]["bits"][i]},
                    context + ": wrong core address bit")
            hits = net.ram_pins(net.sinks(capture), ".matrix.", {"ADDRARDADDR", "ENARDEN", "WEA"}, "CLKARDCLK")
            route = "launch FF / core loader FF / matrix BRAM"
        elif port == "cfg_addr":
            hits = net.ram_pins(first, ".control_store.", {"ADDRD", "WE"}, "WCLK")
            route = "launch FF / program LUTRAM"
        else:
            hits = net.ram_pins(first, ".output_words.", {"ADDRBWRADDR", "ENBWREN"}, "CLKBWRCLK")
            route = "launch FF / result RAM read port"
            if not hits:
                # Deep logical read ports can map to parallel physical banks.
                # In that layout the higher address bits select registered RAM results.
                bank = net.same_clock_ff_q(first, context + " bank select")
                responders = net.sinks(bank)
                hits = [(n, p) for n, p in responders if p == "D" and net.cells[n]["type"].startswith("FD")
                        and set(net.cells[n]["connections"]["Q"]) & host_response]
                require(net.same_clock_ff_q(hits, context + " response FF") == host_response,
                        context + ": bank select does not reach every output bit")
                route = "launch FF / read bank selector FF / registered result data"
        require(hits, context + ": no expected memory or result-data destination")
        key = (route, tuple(sorted({pin for _, pin in hits})), len({n for n, _ in hits}))
        groups.setdefault(key, []).append(i)
    return {"verified_bits": len(bits), "paths": [
        {"bits": indices, "path": route, "destination_pins": list(pins), "destination_cells_per_bit": count}
        for (route, pins, count), indices in groups.items()]}


def map_side(yosys, directory, side):
    directory.mkdir()
    for name in [*SOURCES.split(), "dedicated_table.svh"]:
        shutil.copyfile(ROOT/"rtl"/name, directory/name)
    script = (f"read_verilog -sv -I. {SOURCES}\n"
              f"chparam -set PROGRAMMABLE {int(side == 'tta')} mldsa_parent\n"
              f"hierarchy -check -top mldsa_parent\nsynth_xilinx {FLAGS}\n"
              "check -assert\nwrite_json mapped.json\n")
    (directory/"map.ys").write_text(script, encoding="ascii")
    logfile = directory/"yosys.log"
    with logfile.open("wb") as stream:
        result = subprocess.run([yosys, "-Q", "-T", "-s", "map.ys"], cwd=directory,
                                stdout=stream, stderr=subprocess.STDOUT, timeout=600)
    if result.returncode:
        raise ValueError(logfile.read_text(encoding="utf8", errors="replace")[-2000:])
    top = json.loads((directory/"mapped.json").read_bytes())["modules"]["mldsa_parent"]
    net = Netlist(top)
    return {port: trace_group(net, side, port) for port in ("load_addr", "cfg_addr", "out_read_addr")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", default="yosys", help="Native yosys or yowasp-yosys executable.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    yosys = shutil.which(args.yosys)
    if not yosys:
        parser.error("Install Yosys with Xilinx/ABC support, or specify --yosys.")
    with tempfile.TemporaryDirectory(prefix="mldsa parent mapping ") as folder:
        with ThreadPoolExecutor(max_workers=2) as pool:
            sides = ("dedicated", "tta")
            systems = dict(zip(sides, pool.map(lambda s: map_side(yosys, Path(folder)/s, s), sides)))
    tool_version = subprocess.check_output([yosys, "-V"], text=True).strip().split(" (")[0]
    source_files = [*SOURCES.split(), "dedicated_table.svh"]
    report = {"tool": tool_version, "flow": "synth_xilinx " + FLAGS,
              "scope": "Pre-placement XC7 primitive connectivity, clock checked at each reported register/memory. Delays require routed STA.",
              "rtl_sha256_lf": {s: sha256((ROOT/"rtl"/s).read_text(encoding="utf8").encode()).hexdigest()
                                 for s in source_files}, "systems": systems}
    print(json.dumps(systems, indent=2))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
