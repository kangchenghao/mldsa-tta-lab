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
