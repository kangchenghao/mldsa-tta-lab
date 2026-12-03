# Running an 8 × 7 matrix through a 6 × 5 data path

**Hypothesis.** Matrix tiles can share an unfinished transform-domain row sum between two launches. The first program should drain its engines without storing an output. The second should continue the same sums and pay for a single inverse transform per output row. This should save engine cycles, transfers, and host arithmetic relative to returning and adding every time-domain partial product.

**Acceptance.** Compare a full 8 × 7 result for two public matrix seeds with independent integer schoolbook convolution. Observe all tile launches, accepted transfers, physical writes and host read responses on a single registered-parent instance without a reset between tiles. Run the identical plans on a hardwired two-entry controller, compare with the shipping 6 × 5 controller using legal padded tilings, and account for host-side additions and temporary state. A negative test must detect accidental reinitialization of the carry between column tiles.

## Reproduce the experiment

The best tested schedule uses **45,022 clocks** from the first operand transfer through the final synchronous readback. A four-phase hardwired controller runs the same schedule in **45,022 clocks**. The TTA uses its existing writable program memory to deploy the schedule. Its 80 accepted instruction writes overlap operand transfers on a separate interface. The end-to-end gain comes from keeping row sums and transformed vector polynomials on chip and overlapping independent operations.

```sh
python tools/tiling.py --quick --check evidence/tiling.json
python tools/tiling.py --all-seeds --all-splits --json build/tiling.json
```

The quick run compiles and simulates 12 cases on one seed, checks all 2,048 final coefficients for each implementation, runs a deliberately incorrect program and verifies the measured counters against the saved run. The full run covers 94 cases per seed across two independent matrix/vector pairs, totaling 752 successful tile launches. Per seed, 40 cases use the fixed 6 × 5 table, 40 use the pre-existing controller with both 4 × 4 and 6 × 5 tables, and 14 pair the seven experimental schedules with both controller implementations. Both pre-existing controllers can use the 6 × 5 table for any of the 40 traversals. The two-table controller uses its smaller table when the tile fits in 4 × 4. The sweep covers first row-block sizes 2 through 6, first column-block sizes 2 through 5, and row-major and column-major orders. Both commands require Python and Icarus Verilog. [Measured counters, output hashes and negative controls](../evidence/tiling.json)

The matrix dimensions match ML-DSA-87. Each public input pair uses 56 matrix polynomials from the SHAKE-based matrix expansion and seven independently generated synthetic vector polynomials with coefficients in `[-524287, 524288]`. Each polynomial has 256 coefficients. The oracle converts the matrix into coefficient representation and multiplies all seven terms of each row using integer negacyclic schoolbook convolution modulo 8,380,417. The measured operation covers this matrix-vector product only. Matrix expansion, signature generation, verification and rejection sampling lie outside the timing window. [FIPS 204, Table 1](https://nvlpubs.nist.gov/nistpubs/fips/NIST.FIPS.204.pdf#page=25)

## Which work disappears?

| Four-launch policy | Forward / inverse transforms | Polynomial MACs / stores | Core clocks | First input through final read | Synchronous reads | Host modular adds |
|---|---:|---:|---:|---:|---:|---:|
| Fixed 6 × 5, best split (5+3 rows and 5+2 columns, column-major) | 20 / 24 | 120 / 24 | 56,712 | 72,349 | 4,096 | 2,048 |
| Pre-existing fixed 4 × 4 and 6 × 5 tables, best split | 16 / 16 | 64 / 16 | 41,428 | 63,972 | 4,096 | 2,048 |
| Tile-sized time-domain partials | 14 / 16 | 56 / 16 | 39,234 | 61,522 | 4,096 | 2,048 |
| Reuse transformed vector across row blocks, 4 × 4 tiles | 8 / 16 | 64 / 16 | 39,038 | 59,790 | 4,096 | 2,048 |
| Retain transform-domain row sums between column tiles | 14 / 8 | 56 / 8 | 29,422 | 49,658 | 2,048 | 0 |
| Also reuse five transformed vector polynomials across row blocks | 9 / 8 | 56 / 8 | 28,194 | 47,150 | 2,048 | 0 |
| Overlap transforms of missing columns with MACs on resident columns | 9 / 8 | 56 / 8 | **26,066** | **45,022** | **2,048** | **0** |

Every row starting with tile-sized partials was run with both runtime-loaded TTA control and a fixed controller implementing the same engine issue times. Each pair tied on core clocks and end-to-end clocks. The fixed controller for the last two rows has a two-bit hardwired phase counter and four compiled schedules. The two-entry comparisons use the same external selector as the TTA. All designs have identical production arithmetic and data RAM declarations. Mapping the complete designs can prune different unreachable banks. [Shape-controller synthesis results](shape-switch.md)

Time-domain schedules return two contributions per output coefficient. The host actually adds each pair modulo the field and checks the resulting 2,048 words. The clock counts stop at the final read and exclude the 2,048 host additions. An implementation can use the final destination as partial-sum scratch. It holds up to 1,024 unfinished coefficients with the tested equal-height row-major traversal, or 2,048 with column-major traversal. Accumulating on the FPGA removes these host operations and leaves only the final destination. The fixed padding runs initialize and verify useful rows, count all physical writes and allow unrequested padding rows to have unspecified values. They read the useful rows once those are all visible, including while discarded rows are still computing.

## How the four launches share state

The RTL starts a new row accumulation when the MAC command uses physical column zero. Any nonzero physical column adds its product to the retained accumulator bank. A new matrix/vector pair can therefore use a different physical column to continue the same row sum. The harness waits for the controller and all three engines to finish before loading the next tile. This is especially important for launches with no output store. Only the accepted data/program writes for the next phase change the live instance.

| Launch | Output rows | Global columns, in physical bank order | Operation | Core clocks |
|---|---|---|---|---:|
| 1 | 0–3 | 0, 1, 2, 3, 4 → banks 0–4 | Transform all five vectors and start four sums. Keep all results on chip. | 6,548 |
| 2 | 0–3 | 5, 6 → banks 1, 2 | Continue each sum, inverse-transform it, and read the upper four rows. | 8,163 |
| 3 | 4–7 | 0, 5, 6 → banks 0, 1, 2 | Start four fresh sums from already transformed vectors. | 3,192 |
| 4 | 4–7 | 1, 2, 3, 4 → banks 1–4 | Reload and transform 1 and 2 while the MAC consumes resident 3 and 4. Finish and read the lower four rows. | 8,163 |

These four phases load 14,336 matrix words, 2,304 vector words and 256 twiddles. Only two vector polynomials need reloading after the upper four rows complete. The mixed last phase saves 2,128 clocks relative to the preceding reuse policy despite equal transform counts, MAC counts, operand traffic and output traffic. Its useful change is the order in which the independent engines can issue.

The negative test uses the simpler 4+3 column split. It maps both the second tile's command and its actual operands to physical column zero, deliberately clearing the retained sum. At the first physical output the faulty circuit returns 447,005 on seed 0 and 5,357,207 on seed 1. Those match an independent computation using only global columns 4–6. The complete expected coefficients are 6,434,745 and 2,066,874 respectively.

## Cost of a writable schedule

```sh
python tools/map_tiling.py --json build/tiling-xc7.json
```

Yosys mapped the unrestricted common datapath once and each controller separately with identical XC7 options and all module ports exposed. This holds the mapped arithmetic and data memory constant for the controller comparison.

| Isolated module | Logic LUT1–6 | Flip-flops | RAM64M | DSP48E1 | RAMB18E1 / RAMB36E1 |
|---|---:|---:|---:|---:|---:|
| Common datapath | 8,355 | 1,560 | 0 | 4 | 10 / 51 |
| Four-phase hardwired controller | 216 | 22 | 0 | 0 | 0 / 0 |
| Runtime-loaded TTA controller | 386 | 62 | 104 | 0 | 0 / 0 |

Runtime programmability costs 170 additional logic LUTs, 40 flip-flops and 104 distributed program-RAM primitives at this boundary. Integrating the modules can specialize constant addresses and alter the resulting circuit, so module totals only describe these isolated mappings. The linked evidence also records carry chains, multiplexer and shift-register primitives. [Mapping options, primitive counts and input hashes](../evidence/tiling_xc7.json)

All clock counts are Icarus RTL measurements. Core time sums the four registered starts through their final physical writes, or through engine drain for a phase with no store. End-to-end time includes serial operand loads, accepted configuration, inter-tile drain and synchronous readback through the registered parent. A host that serializes the separate configuration and operand interfaces would incur additional time. FPGA frequency, power, host arithmetic time and board I/O are unmeasured for these schedules.
