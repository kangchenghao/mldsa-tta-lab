# How many transport slots does this kernel actually need?

**One active transport slot reaches the minimum compute time in both batch sizes.** A forward transform occupies its engine for 1,097 cycles. The next edge is free to launch a MAC or a store using the same slot. Three engines can therefore be busy while each individual instruction launches at most one of them.

The four-slot RTL is identical in every run. The experiment changes the program. In the literal-only cases it sets all unused lanes to zero and directly supplies each engine descriptor, with zero register-file moves. The verifier decodes every instruction word to check those restrictions. It then measures command acceptance, completion, physical writes, registered output and synchronous readback on real RTL. Both matrix fixtures pass. A freshly compiled hardwired table receives the identical issue schedule for each case.

| Active move lanes used | One job: core / program words / cold read | Four jobs: core / program words / cold read |
|---|---:|---:|
| Shipped program, up to 4 including descriptor staging | 14,178 / 42 / 24,976 | 54,885 / 166 / 74,255 |
| 1, literals only | 14,178 / 47 / 24,981 | 54,885 / 188 / 74,277 |
| 2, literals only | 14,178 / 38 / 24,972 | 54,885 / 145 / 74,234 |
| 3, literals only | 14,178 / 34 / 24,968 | 54,885 / 123 / 74,212 |

Cold read counts from the first operand load to the last registered RAM response, with consecutive operand loads followed by program writes. For each row the matched hardwired controller completes this window in 24,934 or 74,089 cycles. Shorter programs reduce configuration traffic. A host with independent data and configuration ports can also [hide the configuration clocks](residency.md).

Run `python tools/issue_width.py` to reproduce the table. The search holds each engine's original operation order, retimes dependency-ready commands and tries each of the six inter-engine tie orders. It ranks candidates by compute cycles and then program length. The [latency certificate](packing.md) proves the compute optimum; the two-lane program lengths are measured solutions without a claim of minimality. A physically narrower instruction memory or decoder would be a different circuit requiring separate area and timing measurements. [Measured counters](../evidence/issue_width.json)

## Give the literal-only profile a narrower store

Each literal move needs two destination bits and nine immediate bits. Each word also needs seventeen bits for the delay and final-word marker. That gives 28, 39 or 50 bits of writable storage per word. The experiment keeps the production controller's iterator, ready handshake and register semantics in a temporary source copy. It explicitly narrows the configuration port and RAM declaration and expands bits for decoding after the read.

An input adapter that ties bits low **still maps 104 RAM64M primitives** in this build. Changing the stored word itself reduces that count. These standalone XC7 maps use the same Yosys flow and preserve all 256 instruction addresses.

| Controller | Stored bits per word | Logic LUT1–6 | RAM64M | FF |
|---|---:|---:|---:|---:|
| Original TTA, four general slots | 77 | 386 | 104 | 62 |
| One literal lane | 28 | 118 | 40 | 26 |
| Two literal lanes | 39 | 139 | 52 | 26 |
| Three literal lanes | 50 | 157 | 68 | 26 |
| Fixed, same one-lane schedule | — | 575 | 0 | 21 |
| Fixed, same two-lane schedule | — | 542 | 0 | 21 |
| Fixed, same three-lane schedule | — | 476 | 0 | 21 |

Use `python tools/literal_width.py` to run the pin comparison with readiness stalls. Add `--parent` to check the 28-bit configuration store in the full parent on both seeds and batch sizes. Add `--yosys yosys --map-parents --json build/literal-width.json` for all primitive counts. The full 28-bit parent maps to **6,582 logic LUTs and 1,740 FFs**, down from 6,820 and 1,825. Both use four DSP48E1, ten RAMB18E1 and 51 RAMB36E1. The XC7 flow compares mapped programmable parents with the same outer interface and data memories.

The fixed table with an event index is another strong baseline. On the packed case it maps to 231 logic LUTs and 21 FFs when measured alone. RAM64M and logic LUTs are distinct columns, and these counts precede placement. [Narrow-store evidence](../evidence/literal_width_xc7.json) · [Fixed control maps](fixed-sequence.md)

For four jobs the full program contains 12,782 encoded bits. The 28-bit profile needs 5,264 even though it uses more words. If every word is byte-aligned, those images need 1,660 and 752 bytes, respectively. If every word starts on a 32-bit boundary, they need 498 and 188 words. The measured parent still accepts one configuration word per edge. A 32-bit host adapter would require its own transfer measurement.
