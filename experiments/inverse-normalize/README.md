# Eliminate the inverse normalization pass

**Hypothesis.** The 256-word normalization pass uses an existing pipelined multiplier after all eight inverse butterfly stages. Division by 256 modulo 8,380,417 admits a shift/add implementation. Removing the traversal should reduce the transform's service time while preserving every returned coefficient.

**Acceptance.** Compare the current and experimental datapaths with each controller; both get separately compiled schedules for their own measured engine durations. Hold the operand sets, memory capacities, arithmetic units and host transaction boundary fixed. Check all canonical inputs of the normalization identity against an independent modular inverse. Verify every issue and completion, each physical output write and all synchronous read responses for one and four jobs on both public seeds. Count DSPs and block RAM after XC7 synthesis, record LUTs and registers, and leave elapsed time and maximum clock frequency to a matched routed implementation.

## Where the pass goes

The existing transform engine revisits all 256 coefficients with its modular multiplier after the eighth inverse stage. The experiment completes the inverse on its final butterfly write and records a pending normalization bit for that accumulator row. The next STORE streams the 256 coefficients through one registered constant scaler. Forward transforms and MACs use the same arithmetic and RAM ports as before.

Let `x = 256h + r` and `t = (-r) mod 256`. Since `q = 256 × (2¹⁵ − 2⁵) + 1`, the integer `(x + t q) / 256` equals `h + (t << 15) − (t << 5) + (r != 0)`. Its range is 0 through `q − 1` for canonical input, and multiplying it by 256 recovers `x` modulo `q`. The largest left shift is 8,355,840 and fits in 23 bits. The adder and multiplier feeding the final butterfly both return canonical residues.

Each of the 24 accumulator rows carries its own flag. A plain STORE bypasses the scaler. Repeated stores of a flagged row return the same normalized words. A first-column MAC overwrites the row, including when it starts on the final edge of the preceding inverse. After reset a job must initialize each row again. The matrix workload satisfies this contract. A hand-written program that applies another inverse or a continuing MAC to a flagged row needs a different dataflow. The experimental simulation rejects both reads.

STORE latches its row's representation when accepted. If an inverse commits on that same edge, its flag feeds the latch directly. This keeps the last coefficient on the same path as the first. In both profiles a same-bank refill can start on the final physical STORE write. Starting it one or two edges earlier trips the existing busy-bank assertion. With only simulation guards disabled, the initial live-flag experiment lost the last word on the two-edge-early refill. The revised latch returns all 256 correct words in this extra diagnostic. The supported exclusion rule still applies. A forward transform reads its separate vector bank and can use the same numeric bank index as a flagged accumulator. The transform unit becomes ready on the edge after its own final write.

The cross-job test finishes an inverse in accumulator bank 6 (job 1, row 0) and issues a STORE on that edge. It exercises both bank 6 and plain bank 5 (job 0, row 5) as the STORE target. Two scaled-to-plain STORE pairs issue at the earliest consecutive opportunities. All five polynomials, including their reported job/row, output address, coefficient and write edge, are checked. Loads write the matrix, vector or twiddle memories. Forward-transform writes target the vector or scratch memories. Only a MAC or inverse writes an accumulator row.

## Measured at the registered interface

| Controller | Products | Original core cycles | Deferred core cycles | Original cold readback cycles | Deferred cold readback cycles |
|---|---:|---:|---:|---:|---:|
| Fixed | 1 | 14,178 | 12,589 | 24,934 | 23,345 |
| Four-slot TTA | 1 | 14,178 | 12,589 | 24,981 | 23,392 |
| Fixed | 4 | 54,885 | 48,526 | 74,089 | 67,730 |
| Four-slot TTA | 4 | 54,885 | 48,526 | 74,277 | 67,918 |

Cold readback starts on the first host load and ends on the final registered read response, inclusive. Both controllers load the entire matrix, vectors and public twiddles. TTA additionally loads 47 or 188 instruction words serially. Both profiles use the same earliest-issue scheduling rule, which reaches the compute lower bound for every row in the table. The shipped examples use 42 or 166 words and have a different serial configuration cost. The difference between the two profiles in this table isolates the shared datapath optimization.

Inverse service drops from 1,362 to 1,097 edges, saving 265. A same-row STORE can issue on the final inverse write edge, at inverse issue +1,096. A flagged STORE commits its first physical write at store issue +3 and its last at +258. Its inclusive service is 259 edges. A plain STORE retains its 258-edge service. For a four-product batch the 24 inverses save 6,360 edges, and the final store adds one exposed edge.

The TTA saves 6.36% of the cold cycles for one product and 8.56% for four. The fixed controller receives the same absolute savings. With these serial host transfers, the four-product candidate requires a clock above 91.44% of the original clock to improve elapsed time. Both full routed frequencies must be measured for a speed claim. These workloads cover the preexpanded matrix product in ML-DSA-65. They exclude hashing, matrix expansion, rejection sampling and the rest of a signature.

| Full registered parent, Yosys 0.70 XC7 mapping | Logic LUT1–6 | Flip-flops | DSP48E1 | RAMB36E1 + RAMB18E1 |
|---|---:|---:|---:|---:|
| Fixed, original | 7,037 | 1,698 | 4 | 51 + 10 |
| Fixed, deferred | 7,144 | 1,754 | 4 | 51 + 10 |
| TTA, original | 6,820 | 1,825 | 4 | 51 + 10 |
| TTA, deferred | 6,879 | 1,881 | 4 | 51 + 10 |

Both TTA images also use 104 RAM64M primitives for their writable control store. The fixed logic includes a newly compiled constant issue table in each profile. Each parent adds 56 flip-flops. The fixed parent adds 107 logic LUTs and the programmable parent adds 59. The standalone registered scale operation maps to 31 logic LUTs, eight CARRY4 primitives and 23 flip-flops. These are pre-placement primitive counts. [XC7 mapping record](../../evidence/inverse_normalization_xc7.json)

## Reproduce

From the repository root, with Python 3.10+ and Icarus available on PATH, run

```sh
python experiments/inverse-normalize/run.py --check
python experiments/inverse-normalize/map_xc7.py --yosys yosys --output inv-xc7.json
python experiments/inverse-normalize/export_vivado.py build/norm-vivado
```

The RTL run exhausts all 8,380,417 canonical inputs in both Python and SystemVerilog. It checks both controllers, both public matrix seeds, and both batch sizes against the independent schoolbook fixtures. A directed datapath bench aborts an inverse and a pending store, tests raw and repeated stores and refills a row on the inverse completion edge. A missing carry in a temporary mutant must corrupt a physical output write. The `--check` run compares its live measurements to [the RTL record](../../evidence/inverse_normalization.json).

### Combine it with the 28-bit control store

```sh
python experiments/inverse-normalize/combined.py --check
```

The two deferred-inverse programs issue one literal move per occupied edge. All four registered-parent cases pass using the [28-bit writable store](../../docs/issue-width.md). The four-job compute and full readback remain **48,526** and **67,918** cycles. Its complete parent maps to **6,561 logic LUTs, 1,796 FFs and 40 RAM64M**, compared with 6,879, 1,881 and 104 for the full-width deferred TTA. Both use four DSP48E1, ten RAMB18E1 and 51 RAMB36E1. Pass `--yosys yosys --json build/combined.json` to reproduce the mapping. [Combined profile measurements](../../evidence/combined_profile.json)

### Run Vivado on both datapaths

The export creates two standalone directories, `existing` and `deferred`. Run `vivado -mode batch -source run_all.tcl` from each directory under Vivado 2023.2 with Kintex-7 support and return both complete `return_reports` folders. Each tests eight XSim cases and implements the two registered parents at 10 ns on `xc7k325tffg676-2`. The experiment applies a guarded overlay in the exported copy, so other project entry points continue to use their original RTL. [Vivado report guide](../../vivado/README.md)
