# What can a schedule change?

The baseline runs the same six-row matrix product on one transform, one modular MAC and one writeback engine. Each candidate below either preserves that boundary or labels the hardware and workload that change.

| Order | Hypothesis to test | Evidence and acceptance |
|---:|---|---|
| 1 | More overlap can cut the complete core window. | Reproduce sequential and overlapped traces. Compare work and derive a bound from engine service times and dependencies. [Schedules and bound](packing.md) |
| 2 | Multiple issue slots are needed to sustain overlap. | Restrict literal-only images to one, two or three lanes, decode every word, and measure active engines. [Issue-width ablation](issue-width.md) |
| 3 | A different schedule can favor a downstream row without changing the interface or total work. | Swap two logical rows in the program. Compare against a fixed schedule and the existing fixed table with host address remapping. [Workbench](workbench.md) |
| 4 | Host transfers can erase a measured compute advantage. | Count accepted operands and program words, verify early reads on already-written addresses, and reject invalid reuse. [Host policies](residency.md) |
| 5 | Runtime programming can serve a shape absent from the original fixed build. | Exercise live shape changes and compare the same two shapes built into a fixed controller, plus a fixed 6 × 5 schedule with padding. [Shape switching](shape-switch.md) |
| 6 | A fairer fixed controller can use a compact sequence of events. | Check the absolute-time and event-index decoders for equivalent external behavior under stalls. Compare mapped primitive counts for each controller and each full parent. [Fixed sequence](fixed-sequence.md) |
| 7 | Retaining unfinished sums allows the same datapath to run a larger matrix without host arithmetic. | Check an 8 × 7 result against schoolbook convolution. Compare TTA, an equivalent fixed schedule and the original controller with padding. [Tiling](tiling.md) |
| 8 | The transform engine can skip a full inverse scaling pass. | Move scaling to the store pipe. Verify the constant arithmetic exhaustively and rerun both controllers on both matrix fixtures. [Inverse normalization](../experiments/inverse-normalize/README.md) |

The programmed and matched fixed controls produce identical data and reach the same core bounds. Tests counter two simple explanations for a TTA speedup. A fourth move slot is unnecessary to achieve the reported compute bound, and a host layout change can reproduce the row-priority improvement. The workbench makes these alternatives directly testable.

Program words and commands are distinct. The runtime controller may combine several commands in one word and can write program memory through a separate host port. A change that reduces only serial program writes saves fewer clock edges when that port is used in parallel.

Registered-parent RTL timings count clock edges. The XC7 mapping experiments count mapped primitives at an explicitly stated boundary. For the 100 MHz claim, run the [Vivado flow](../vivado/README.md) on the source of the relevant benchmark and inspect its routed setup, hold and clock-coverage reports. Earlier routed measurements used bare cores.
