# Source and evidence

The project implements the ML-DSA-65 matrix product over the ring of polynomials modulo `X^256 + 1` with coefficients modulo 8,380,417. Its hardware input is the expanded 6 × 5 matrix in transform order and four or fewer sets of five time-domain polynomials. The supplied schedules support one or four jobs. NIST describes the algebra and matrix expansion. The RTL covers the matrix-product portion of signing. [FIPS 204](https://csrc.nist.gov/pubs/fips/204/final)

## Where the files came from

| Files | Origin and reproduction |
|---|---|
| `rtl/datapath.sv`, `rtl/mldsa_accel.sv`, `rtl/tta_control.sv`, `rtl/dedicated.sv` | Project-specific SystemVerilog prototype, with a shared modular pipeline and polynomial RAMs inferred from RTL. |
| `schedules/jobs-*.txt` | Release snapshots of the issue timelines selected by the project's ready-operation scheduling search. Each line is an editable dispatch event. |
| `rtl/dedicated_table.svh`, `tests/programs.svh`, `vectors/programs.hex` | Both encodings and their program lengths come from those same events. Run `python tools/schedule.py` to reproduce and compare them. |
| `rtl/parent.sv`, `tests/`, `tools/`, `vivado/` | Experiment-specific interface logic, tests, analysis and tool scripts. The external dependencies are Python, Icarus Verilog and optionally AMD Vivado. |
| Six numerical images in `vectors/` | Generated from the public seeds specified below. Run `python tools/reference.py` to recompute and check every word. |
| Results in `evidence/` | Simulation and implementation measurements are identified by test boundary and tool. A simulation clock count measures edges. A routed timing claim also requires a stated device, clock constraint, setup and hold checks. |

### Numerical inputs and independent checking

The two public `rho` seeds are the little-endian 32-byte encodings of 0 and 1. Matrix coefficients in transform order are obtained by SHAKE128 rejection sampling of `rho || column || row`. Input job `j` is generated with SHAKE256 from the ASCII string `public-ML-DSA-65-matrix-test-v1` followed by `j` as a four-byte little-endian integer. The signed samples range from −524287 through 524288. Hex images contain canonical residues. All jobs use synthetic public data.

The reference reconstructs the coefficient-domain matrix from the evaluations at the 256 odd roots using direct modular interpolation. It then multiplies polynomials by ordinary integer convolution and reduces with `X^256 = −1`. This provides an independent arithmetic path for checking the RTL's forward butterflies, modular MACs and inverse butterflies. The two public matrices and four synthetic input vectors yield 12,288 reference output coefficients. These fixtures are project-generated examples, outside the NIST validation program.

The raw-core scoreboard checks individual command issue and completion edges, every physical result write, and a synchronous RAM readback after the last write. The registered parent has its own host-side scoreboard and separately measures when results become visible at its boundary.

The [shape-switch experiment](shape-switch.md) additionally covers the 4 × 4 matrix dimensions using a resident submatrix. The [tiling experiment](tiling.md) creates two further independent 8 × 7 matrix/vector pairs and checks the joined product against the schoolbook oracle. Each experiment lists its specific inputs, controller variants and timed boundary.

### Authorship and distribution

The project owner selected the comparison and the acceptance criteria. OpenAI Codex assisted with design iteration, implementation, test execution, analysis and documentation. Claude-assisted design reviews contributed suggestions that were checked against the RTL and measured results. The original FPGA implementation measurements were supplied by a collaborator running Vivado. The release contains project-authored logic, generated numerical examples and evidence summaries. The academic standard and development tools are externally maintained. This repository's source files, fixtures and project documentation use the [MIT License](../LICENSE).
