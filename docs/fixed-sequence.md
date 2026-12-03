# A second hardwired controller for the same timeline

The original fixed controller uses a counter as an absolute timestamp and decodes all issue edges. An alternative stores each distinct event once as a static case entry. An index selects the next event, and a countdown spans the empty edges between events. Both versions issue exactly the same commands on exactly the same edges, including when the datapath stalls.

For the packed one- and four-job tables together, the indexed encoding uses **231 logic LUTs** as a standalone controller versus **476** for the absolute encoding. In the complete registered parent, the absolute implementation uses **6,981** logic LUTs and the indexed version uses **8,538**. The choice for the isolated controller would be different from the choice for this complete mapped design. [Full XC7 synthesis results](../evidence/fixed_sequence_xc7.json)

| Schedules included in each table | Encoding | Standalone logic LUTs / FFs | Parent logic LUTs / FFs | Parent MUXF7 / MUXF8 |
|---|---|---:|---:|---:|
| Shipped, 1 and 4 jobs | Absolute | 558 / 21 | 8,819 / 1,698 | 1,428 / 440 |
| Shipped, 1 and 4 jobs | Event index | 355 / 22 | 8,604 / 1,699 | 1,431 / 440 |
| Packed, 1 and 4 jobs | Absolute | 476 / 21 | 6,981 / 1,698 | 0 / 0 |
| Packed, 1 and 4 jobs | Event index | 231 / 21 | 8,538 / 1,698 | 1,429 / 440 |

These are Yosys 0.70 `synth_xilinx` cell counts for XC7 before placement. Logic LUTs count LUT1 through LUT6. Every parent contains four DSP48E1s, ten RAMB18E1s and 51 RAMB36E1s. Changing the controller can affect optimization throughout the flattened netlist. The mapper reports all primitive counts and input hashes. A clock-frequency or routed utilization comparison would require implementing the alternatives on the target FPGA.

### Does that ranking survive a mapper change?

Yosys 0.70 uses ABC9 in its default XC7 flow. Rerun `python tools/map_fixed_sequence.py --no-wide-lut` to apply `-nowidelut` to every candidate. The flag disables the use of MUXF resources for implementing wide LUTs. With that single change, the packed absolute and indexed parents use **6,975 and 6,704** logic LUTs respectively, reversing their default-flow order. All four alternate-flow parents map to zero MUXF7/MUXF8 primitives and retain the same FF, DSP and block-RAM counts as their original counterparts. The standalone indexed decoder remains smaller in both flows. [Alternate flow and all cell counts](../evidence/fixed_sequence_xc7_nowidelut.json)

| Full parent, logic LUT1–LUT6 | Default flow | `-nowidelut` |
|---|---:|---:|
| Shipped absolute / indexed | 8,819 / 8,604 | 6,982 / 6,769 |
| Packed absolute / indexed | 6,981 / 8,538 | 6,975 / 6,704 |

## Run it

```sh
python tools/fixed_sequence.py
python tools/prove_fixed_sequence.py
python tools/map_fixed_sequence.py
```

The first command needs Icarus Verilog. Its `--protocol-only` option runs the three small signal-level tests. The second command needs Yosys with the SAT pass. The third also needs ABC for Xilinx technology mapping. The Yosys commands accept `--yosys /path/to/yosys` and all commands accept `--output results.json`. Use `--controller-only` with the mapper for a quicker component comparison. The experimental controller and generated tables are built in a temporary directory. [Synthesizable indexed controller](../experiments/fixed-sequence/dedicated_sequence.sv)

## What is verified?

- **Actual workloads.** Each controller runs the shipped and packed tables for one and four jobs on both matrix fixtures. The parent bench and trace checker compare engine commands, completion edges, physical writes, visible row completions and synchronous result reads. For all 16 controller runs, the one-job core/cold-readback result is 14,178 / 24,934 edges and the four-job result is 54,885 / 74,089. [Registered-parent and stall test results](../evidence/fixed_sequence.json)
- **Stalls and restarts.** A signal-level test compares all 23 output bits, including raw descriptors during stalls and idle gaps. Every event is accepted once and tested with every three-engine ready mask. A separate synthetic ROM exercises adjacent packets, a one-entry program, a gap of 65,535 empty edges and maximum descriptor field values.
- **All binary input sequences after synchronous reset.** The SAT harness observes the actual RTL state registers. While the controllers are running, their selected bank and completion state agree, the next event is valid, and `absolute_time + countdown = next_event_tick`. A bound on the countdown keeps the timestamp strictly past the previous event. In idle state all position counters are zero. Three SAT queries prove that one reset edge establishes this relation, every following edge preserves it for arbitrary inputs, and related states yield identical output pins. This proves control equivalence for each tested table pair, including unbounded stalls. The arithmetic datapath is checked separately by RTL simulation. [SAT results and exact source hashes](../evidence/fixed_sequence_proof.json)

The indexed controller still has a fixed schedule. Using new schedules means generating a different table and implementing it. Both fixed encodings pay zero runtime program writes. The writable TTA can load new schedules through its existing configuration interface; the [packing experiment](packing.md) measures that cost.
