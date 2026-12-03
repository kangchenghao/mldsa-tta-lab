"""Prove the two fixed controllers agree for arbitrary binary inputs after reset."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from fixed_sequence import SOURCE, probe_plans, stage
from optimize_schedule import compact
from schedule import ROOT, load_events, packets


def miter_source(plans):
    banks = [packets(plans[jobs]) for jobs in (1, 4)]
    pc_bits = max(1, (max(map(len,banks))-1).bit_length())
    lookup = []
    for bank_id, bank in enumerate(banks):
        for index, (tick, _) in enumerate(bank):
            max_gap = tick - bank[index-1][0] - 1 if index else 0
            address = (bank_id << pc_bits) + index
            lookup.append(f"            {pc_bits+1}'d{address}: begin present=1; "
                          f"target={tick}; max_wait={max_gap}; end")
    gap_bits = max(1, max((b[0]-a[0]-1 for bank in banks for a,b in zip(bank,bank[1:])),
                          default=0).bit_length())
    return f"""module comparison(input clk,reset,start,batch4,input [2:0] ready,
                     output pins_equal,related);
    wire [22:0] a,b;
    wire ra,rb,sa,sb;
    wire [17:0] time_a;
    wire [{pc_bits-1}:0] pc_b;
    wire [{gap_bits-1}:0] gap_b;
    dedicated absolute(.clk(clk),.reset(reset),.start(start),.batch4(batch4),.ready(ready),
        .issue(a[22:20]),.x_inv(a[19]),.x_job(a[18:17]),.x_poly(a[16:14]),
        .m_job(a[13:12]),.m_row(a[11:9]),.m_col(a[8:6]),.s_job(a[5:4]),.s_row(a[3:1]),
        .done(a[0]),.timeline(time_a),.running(ra),.saved_batch(sa));
    dedicated_sequence sequence_ctrl(.clk(clk),.reset(reset),.start(start),.batch4(batch4),.ready(ready),
        .issue(b[22:20]),.x_inv(b[19]),.x_job(b[18:17]),.x_poly(b[16:14]),
        .m_job(b[13:12]),.m_row(b[11:9]),.m_col(b[8:6]),.s_job(b[5:4]),.s_row(b[3:1]),
        .done(b[0]),.pc(pc_b),.gap_left(gap_b),.running(rb),.saved_batch(sb));
    reg present;
    reg [17:0] target, max_wait;
    always @* begin
        present=0; target=0; max_wait=0;
        case ({{sb,pc_b}})
{chr(10).join(lookup)}
            default: ;
        endcase
    end
    // The extra sum bit prevents wraparound from admitting a spurious state.
    wire [18:0] target_sum = {{1'b0,time_a}} + gap_b;
    assign pins_equal = a == b;
    assign related = (ra==rb && sa==sb && a[0]==b[0]) &&
                     (ra ? (present && gap_b<=max_wait && target_sum==target) :
                           (time_a==0 && pc_b==0 && gap_b==0));
endmodule
"""


def prove(yosys, work, plans, *, negative_control=False):
    stage(work, plans)
    if negative_control:
        source = work / SOURCE.name
        text = source.read_text(encoding="utf8")
        correct = "gap_left <= gap_after;"
        if text.count(correct) != 1:
            raise ValueError("Could not inject the intended off-by-one fault")
        source.write_bytes(text.replace(correct, "gap_left <= gap_after + 1'b1;").encode())
    shutil.copyfile(ROOT / "rtl/dedicated.sv", work / "dedicated.sv")
    miter = miter_source(plans)
    (work / "comparison.sv").write_bytes(miter.encode())
    # expose adds observation ports. The original state registers retain
    # their drivers; neither design is cut or given symbolic next-state logic.
    prelude = """read_verilog -sv -I. dedicated.sv dedicated_sequence.sv
proc
expose dedicated/w:running dedicated/w:saved_batch dedicated/w:timeline
expose dedicated_sequence/w:running dedicated_sequence/w:saved_batch dedicated_sequence/w:pc dedicated_sequence/w:gap_left
read_verilog -sv comparison.sv
prep -top comparison -flatten
memory_map
opt -full
check -assert
"""
    obligations = {
        "reset_establishes_relation": "-seq 2 -set-at 1 reset 1 -prove-skip 1 -prove related 1",
        "relation_preserved_by_one_edge": "-seq 2 -set-at 1 related 1 -prove-skip 1 -prove related 1",
        "related_states_have_equal_output_pins": "-seq 1 -set-at 1 related 1 -prove pins_equal 1",
    }
    commands = [f"sat -verify -timeout 150 {query}" for query in obligations.values()]
    if negative_control:
        # Demand a counterexample to the induction step itself.
        commands = ["sat -falsify -timeout 150 " + obligations["relation_preserved_by_one_edge"]]
    script = prelude + "\n".join(commands) + "\n"
    (work / "prove.ys").write_bytes(script.encode())
    run = subprocess.run([yosys, "-Q", "-T", "-s", "prove.ys"], cwd=work, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace", timeout=500)
    if negative_control:
        if run.returncode or "SAT proof finished - model found: FAIL!" not in run.stdout:
            raise ValueError("Injected counter bug did not yield the expected SAT counterexample")
        return {"injected_fault": "extra gap edge after an accepted packet in a temporary copy",
                "result": "counterexample to one-step preservation"}
    if run.returncode or run.stdout.count("SAT proof finished - no model found: SUCCESS!") != len(obligations):
        raise ValueError(f"SAT proof did not verify every obligation\n{run.stdout[-3000:]}")
    return {"proved": list(obligations), "miter_sha256": sha256(miter.encode()).hexdigest(),
            "inputs_sha256_lf": {name: sha256((work / name).read_text(encoding="utf8").encode()).hexdigest()
                                 for name in ("dedicated.sv", SOURCE.name, "dedicated_table.svh",
                                              "sequence_table.svh")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", default="yosys", help="native Yosys or yowasp-yosys")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--variant", choices=("stock","packed","protocol_boundary"), action="append",
                        help="limit to this table pair; repeat for several variants")
    args = parser.parse_args()
    yosys = shutil.which(args.yosys)
    if yosys is None:
        parser.error("Yosys with SAT support is required.")
    stock = {n: load_events(n) for n in (1,4)}
    plans = {"stock": stock, "packed": {n: compact(p,n) for n,p in stock.items()},
             "protocol_boundary": probe_plans()}
    rows = {}
    with TemporaryDirectory(prefix="fixed sequence SAT ") as raw:
        for label in args.variant or plans:
            print(f"Proving {label}...", flush=True)
            rows[label] = prove(yosys, Path(raw) / label, plans[label])
            print(f"{label}: all three SAT obligations passed", flush=True)
        fault = prove(yosys, Path(raw) / "off-by-one", plans["protocol_boundary"], negative_control=True)
        print("Injected counter fault: counterexample found")
    if args.output:
        report = {"scope": "Unbounded sequential equivalence of the 23 output pins of the two "
                           "hardwired controllers after one synchronous reset, for arbitrary binary "
                           "start, batch4, ready and reset. Each table pair proved independently.",
                  "tool": subprocess.check_output([yosys, "-V"], text=True).strip().split(" (")[0],
                  "variants": rows, "negative_control": fault}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
