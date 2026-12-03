# ML-DSA TTA Lab

**Run the same lattice matrix product on a four-slot transport-triggered accelerator and a hardwired controller.** Both drive the same polynomial memories, transform engine, modular multiply-accumulate engine and writeback port. Change the schedule, then check exactly which clock edges move.

[中文说明](docs/zh.md) · [Edit a schedule](docs/schedules.md) · [Parent interface](docs/parent.md) · [Run Vivado](vivado/README.md)

## Run the experiment

Install **Python 3.10+** and **Icarus Verilog** with `iverilog` and `vvp` on your PATH. The simulations use only the Python standard library. From the repository root:

```sh
python tools/parallelism.py
```

```text
Identical 1,536 coefficients. One compiled TTA, two program images.
Serialized: 23,185 cycles. Overlapped: 14,178 cycles. Ratio: 1.635x.
```

The script compiles the hardware once and loads two different programs. Both issue five forward transforms, thirty modular accumulation commands, six inverse transforms and six stores. The first timeline below waits for each command to finish. The second starts independent commands as soon as their operands and engines are available. On 774 edges all three engines have a command in flight. Each run checks every coefficient against the reference and reads it back through the result RAM port. [Measured command intervals](evidence/parallelism.json)

![Measured issue-to-completion intervals for all 47 commands. With a common time axis, the overlapped schedule finishes at 14,178 cycles while the serial program takes 23,185.](docs/engine-trace.png)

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

To try a design change, move one store in the [single-job schedule](schedules/jobs-1.txt), regenerate both encodings and predict when the first different write appears. The [walkthrough](docs/schedules.md) includes a change with a known answer. The plot above can be redrawn from fresh simulator output with `python tools/parallelism.py --json build/parallelism.json`, then `python tools/plot_trace.py build/parallelism.json build/trace.png` with Matplotlib installed.

## The 100 MHz test

The earlier bare cores met setup at 10 ns but missed hold on external address inputs. Their worst hold slacks were −1.311 ns for TTA and −1.479 ns for the hardwired core. The new experiment puts both cores behind an identical synchronous parent with actual launch registers for load, program configuration and result-read addresses. The hardwired variant has no program-store sink. The script reports timing from those launch registers separately from the complete parent, including its outer ports.

In **Vivado 2023.2** with Kintex-7 support, change to this repository's root and run `source run_all.tcl`. The flow runs XSim, then places and routes both parent designs targeting `xc7k325tffg676-2`. Return the generated `return_reports/<run-id>` folder. **The registered parent's 100 MHz routed result is pending.** Times in microseconds are populated only after a timing-qualified implementation. [Vivado steps and report interpretation](vivado/README.md)

This experiment covers the matrix–vector kernel used in ML-DSA-65. Key generation, signing, verification, side-channel resistance and FIPS validation are outside its scope. All numerical inputs are synthetic. [Source, authorship and fixture construction](docs/provenance.md) · [MIT license](LICENSE)
