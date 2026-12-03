# ML-DSA TTA Lab

**Change an FPGA accelerator's schedule and see which results arrive earlier.** This lab runs the same ML-DSA polynomial matrix product on a programmable four-slot TTA and a hardwired controller. Both drive the same memories, transform, modular multiply-accumulate and writeback engines.

[中文说明](docs/zh.md) · [Schedule workbench](docs/workbench.md) · [Parent interface](docs/parent.md) · [Run Vivado](vivado/README.md)

## Run the experiment

Install **Python 3.10+** and **Icarus Verilog** with `iverilog` and `vvp` on your PATH. The simulations use only the Python standard library. From the repository root:

```sh
python tools/workbench.py --priority-row 5
```

**Row 5 reaches the host 6,810 cycles earlier.** Both schedules deliver the complete result in the same number of cycles. A fixed controller with the new schedule matches the compute trace. If the host can change matrix layout and translate row addresses, the original fixed circuit can deliver the same row early.

![Prioritizing row 5 advances its visible completion from 23,438 to 16,628 cycles. Both full readbacks finish at cycle 24,976.](docs/row-priority.png)

Open `build/workbench/index.html` to explore the three engines on a shared clock axis. Change `13920` to `13928` on the final `store` line of `build/workbench/try-jobs-1.txt`, then run `python tools/workbench.py --schedule build/workbench/try-jobs-1.txt`. Both cores take eight more cycles. The tool checks every physical write and synchronous read against the same 1,536 golden coefficients. [Edit and compare schedules](docs/workbench.md)

## What the comparisons show

| Experiment | Measured result |
|---|---|
| [Engine overlap](evidence/parallelism.json) | One TTA image executes the commands sequentially in 23,185 cycles. An overlapped image takes 14,178, as does hardwired control of the same schedule. |
| [Active slots](docs/issue-width.md) | One active move lane can maintain three engines in flight and reach 14,178 / 54,885 compute cycles for one / four jobs. |
| [Pack the program](docs/packing.md) | Four jobs need 123 program words instead of 166 at the same minimum compute latency. Serial configuration saves 43 host cycles. |
| [Prioritize one complete product](docs/batch-latency.md) | One selected job finishes 833 core cycles sooner. The batch finishes 264 cycles later. Either controller reaches both endpoints. |
| [Switch matrix shapes live](docs/shape-switch.md) | A 4 × 4 request takes 12,409 warm cycles through readback on both shape-aware controllers, versus 13,763 on a padded fixed 6 × 5 engine. |
| [Keep data resident](docs/residency.md) | Reusing loaded operands, overlapping configuration and reading results as they arrive brings both controllers to 77,468 host cycles for four requests. |
| [Strengthen the fixed control](docs/fixed-sequence.md) | A fixed table indexed by event rather than absolute time preserves the output pins and their timing. Which version maps to fewer logic LUTs depends on the schedule and synthesis boundary. |
| [Go beyond the resident matrix shape](docs/tiling.md) | Run an 8 × 7 product on the 6 × 5 datapath. Retain partial sums and transformed input vectors across launches. The TTA and a matching four-phase fixed controller each take 45,022 cycles through final readback. |
| [Remove the inverse scaling pass](experiments/inverse-normalize/README.md) | Both controls take 48,526 compute cycles for four products, down from 54,885. An isolated datapath profile moves normalization into the store pipeline. |

The recurring benefit of TTA is changing the schedule of an already-built accelerator while keeping the same compute fabric. The strongest fixed baselines receive each known schedule and share its throughput. Hardware that only has to support one known workload can use a smaller controller.

[Experiment hypotheses, controls and scope](docs/experiments.md)

## Does programmability cost cycles?

Against a **hardwired controller with the same overlapped schedule**, the TTA ties on computation. At the single-job setting it loads 42 additional program words. The hardwired schedule is compiled into FPGA logic. Both controllers receive the same pre-expanded 6 × 5 matrix and five 256-coefficient input polynomials per job.

| Registered-parent RTL measurements, inclusive clock edges | One job | Four jobs |
|---|---:|---:|
| Core start to last physical write, either controller | 14,178 | 54,885 |
| Host start to final visible coefficient, either controller | 14,180 | 54,887 |
| First host load to final visible coefficient, hardwired / TTA | 23,396 / 23,438 | 67,943 / 68,109 |
| First host load to final RAM readback, hardwired / TTA | 24,934 / 24,976 | 74,089 / 74,255 |

Hardware cost depends on the baseline. In one **bare-core** Kintex-7 implementation, the TTA controller used **820 LUTs** including its program store, versus **956 LUTs** for the hardwired schedule table. Whole accelerators used 4,921 and 5,068 LUTs respectively, both with four DSPs. The TTA used 33 more flip-flops. These numbers apply to these schedules, controls and FPGA tool settings. [Routed bare-core evidence](evidence/core_ooc.json) · [Parent simulation measurements](evidence/parent_sim.json)

## Reproduce or change the result

| Command | What it checks |
|---|---|
| `python tools/verify.py` | Regenerate numerical references, validate both controller encodings, exercise 65,860 modular products and run both cores on a single job. |
| `python tools/verify.py --full --trace-dir build/traces` | Run both cores for two matrix seeds and both batch sizes. Save issue, completion and physical-write logs. |
| `python tools/trace.py build/traces/tta-j4-rho0.log` | Export the measured four-job command timeline as CSV on stdout. |
| `python tools/verify_parent.py` | Run eight host-interface comparisons and check RAM writes, registered output, and synchronous readback. |
| `python tools/reference.py` | Check the numerical fixtures using direct interpolation and schoolbook negacyclic multiplication. No HDL tools required. |

The [schedule format](docs/schedules.md) describes operand descriptors, dependency edges and how both encodings are generated. To regenerate the figure, run `python tools/plot_row_priority.py build/workbench/measurements.json docs/row-priority.png` with Matplotlib after the default workbench command.

## The 100 MHz test

The earlier bare cores met setup at 10 ns but missed hold on external address inputs. Their worst hold slacks were −1.311 ns for TTA and −1.479 ns for the hardwired core. The new experiment puts both cores behind an identical synchronous parent with actual launch registers for load, program configuration and result-read addresses. The hardwired variant has no program-store sink. The script reports timing from those launch registers separately from the complete parent, including its outer ports.

In **Vivado 2023.2** with Kintex-7 support, change to this repository's root and run `source run_all.tcl`. The flow runs XSim, then places and routes both parent designs targeting `xc7k325tffg676-2`. Return the generated `return_reports/<run-id>` folder. **The registered parent's 100 MHz routed result is pending.** Times in microseconds are populated only after a timing-qualified implementation. [Vivado steps and report interpretation](vivado/README.md)

The base experiment covers the ML-DSA-65 matrix–vector kernel. The shape-switch and tiling tests use the dimensions of ML-DSA-44 and ML-DSA-87. All inputs are synthetic. The measured scope is polynomial matrix arithmetic. [Source, authorship and fixture construction](docs/provenance.md) · [MIT license](LICENSE)
