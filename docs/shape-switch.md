# Switching matrix dimensions on a live accelerator

**Hypothesis.** A 4 × 4 matrix-vector request should finish earlier on a 4 × 4 schedule than when padded into the 6 × 5 schedule. A dedicated controller that already knows both schedules should match the programmable controller's compute time. The runtime-loadable program should cost host transfers the first time it is used.

**Acceptance.** Alternate 6 × 5 and 4 × 4 requests without resetting the registered parent. Use the same matrix, vector, arithmetic pipelines and data memories for each corresponding request across three controllers. Check every physical result write and every requested synchronous read response against schoolbook arithmetic. Include operand and program transfers in end-to-end cycles. Let the fixed 6 × 5 fallback start reading as soon as all requested rows are visible, even if discarded rows are still in flight. Record the end of readback and the earliest safe next request separately.

## Reproduce the switch

```sh
python tools/shape_switch.py --all-seeds --json build/shapes.json
```

The command compiles three parents and launches four requests on each instance: **6 × 5 → 4 × 4 → 6 × 5 → 4 × 4**. These are the matrix dimensions used by ML-DSA-65 and ML-DSA-44. The experiment exercises the matrix-vector product over the negacyclic polynomial ring, one arithmetic step within signing. Each 4 × 4 synthetic vector uses the coefficient interval `[-131071, 131072]`. [FIPS 204, Table 1](https://nvlpubs.nist.gov/nistpubs/fips/NIST.FIPS.204.pdf#page=25)

| Warm 4 × 4 request | Physical outputs | Compute to final physical write | First input to requested readback | First input to safe next request |
|---|---:|---:|---:|---:|
| Existing 6 × 5 table, padded input | 1,536 | 14,178 | 13,763 | 15,460 |
| Fixed schedule for each shape | 1,024 | 10,357 | 12,409 | 12,409 |
| TTA with both programs resident | 1,024 | 10,357 | 12,409 | 12,409 |

All times are measured in inclusive clock edges. Compute starts when the core accepts the registered start. Both end-to-end columns start when the host sends the first word of that request. The host issues consecutive synchronous reads starting immediately after **all requested output** is visible. The last column ends when both the final read has returned and the load port is open for the next transaction. This lets the padded baseline read its useful rows while the engine computes two discarded rows. A host streaming reads one row or coefficient at a time would have a different latency.

On first use of 4 × 4 the TTA accepts **28 program words** through its 77-bit config port. That request takes **12,437** edges through readback. The 6 × 5 program loads once at startup (**42** words). The dual-mode fixed controller has both schedules wired in advance and pays zero program-transfer cycles. All three parents run the same compute and memory RTL; fixed controls may specialize differently during synthesis. [Measured counts for every request](../evidence/shape_switch.json)

## What changes when the shape changes?

The standard library reference generates one 6 × 5 matrix per public seed. Both shapes use the same `rho` and the hardware's five-column row stride. The 4 × 4 request uses the first four columns of the first four rows. The transform-domain matrix and twiddles stay resident through the sequence. Each request loads a fresh coefficient-domain input vector. Real workloads that rotate `rho` must account for that matrix traffic.

* The frozen controller transforms five vectors, runs 30 MAC commands, performs six inverse transforms and stores six rows. To serve a 4 × 4 request the host loads a zero polynomial in column five and reads only the first 1,024 coefficients.
* Both shape-specific schedules transform four vectors, run 16 MACs, perform four inverses and store four rows. The TTA runs the same compiled design throughout; it receives the second program at run time. The dual-mode fixed build includes the same issue timetable at synthesis.
* Only inside this experiment, `batch4` selects the 4 × 4 entry at address 64. The entry at address 0 holds one 6 × 5 product. Thus these two simultaneously resident images occupy the selector normally used for **one versus four jobs**. The shipping schedules and RTL are untouched.

The fixed 4 × 4 schedule matches the TTA during computation. The concrete benefit over the already deployed 6 × 5 schedule is the ability to remove work by loading a new program. One new mode carries 28 transfers; its first request already ends 1,326 edges earlier than padding. The ability to install a program after synthesis matters when the deployed design lacks the exact schedule the caller needs. A dedicated design that anticipates both shapes reaches the same warm timing.

The 4 × 4 comparator reaches a compute lower bound for the measured engines and this command graph. With command acceptance at edge zero, the shared transform unit's fourth forward transform can finish no earlier than edge 4,387. Every row needs that column. Even the first inverse must wait for a MAC finishing at edge 4,652. Four inverse transforms occupy the same unit for 1,362 edges each; the last can finish at edge 10,099. A store starting on that very edge finishes at 10,356, giving **10,357 inclusive edges**. The trace attains this bound on both controllers. A different datapath or finer-grained dependencies change the bound.

The benchmark checks 24 requests across two matrix seeds. Every emitted word, including discarded rows on the padded hardware, is matched to the physical result RAM and an independent integer polynomial product. The host also reads and validates all requested words through the registered interface (32,768 physical writes; 30,720 requested synchronous reads). Repeated shapes get different vectors, so residual output from the previous run cannot satisfy the scoreboard.

## How much logic do these two shapes cost?

```sh
python tools/map_shapes.py --yosys yosys --json build/shape-xc7.json
```

Yosys mapped the same four controller choices in isolation and within the registered parent using `synth_xilinx -family xc7 -flatten -noiopad -noclkbuf`. All primitive counts include unrestricted top-level inputs. The single-shape truth table supplies its 6 × 5 schedule for either selector value, allowing synthesis to optimize the redundant choice.

| Build | Controller LUT1–6 / FF | Parent LUT1–6 / FF | Parent DSP48E1 | Parent RAMB18E1 / RAMB36E1 |
|---|---:|---:|---:|---:|
| Runtime-loaded TTA | 386 / 62 | 6,820 / 1,825 | 4 | 10 / 51 |
| Fixed, 6 × 5 and 4 × 4 | 190 / 21 | 3,409 / 922 | 4 | 10 / 19 |
| Fixed, 6 × 5 only | 178 / 20 | 3,368 / 922 | 4 | 10 / 19 |
| Stock fixed, one or four full jobs | 558 / 21 | 8,819 / 1,698 | 4 | 10 / 51 |

The TTA controller additionally maps 104 distributed-RAM primitives for its writable program; they are separate from the LUT1–6 column. In isolation the two-shape fixed decoder uses 12 more logic LUTs than the single-shape fixed decoder. At the full-parent boundary both shape-specific fixed decoders address job zero exclusively, and the mapper leaves 32 fewer RAMB36 primitives than in the runtime-programmable or stock batch-capable designs. All four simulate the same memory declarations. The **mapped** storage capacities differ, so subtracting full-parent totals would mix control cost with datapath specialization. These pre-placement estimates do not measure clock frequency. [Primitive counts, source hashes and tool version](../evidence/shape_xc7.json)
