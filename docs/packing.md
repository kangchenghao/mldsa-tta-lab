# How small can a fastest schedule be?

The shipped schedules already achieve the shortest possible compute window for this accelerator and these commands. They still contain instructions that can move together. For four jobs, retiming the very same 188 engine commands reduces the TTA image from **166 to 123 words**. The datapath still finishes in **54,885 edges**, and the final RAM read reaches the host **43 edges sooner** on a cold load.

Run both RTL controllers on both matrix fixtures:

```sh
python tools/verify_packing.py
```

| Jobs | Schedule | Core edges, either control | TTA words | Cold edges through final readback, TTA / hardwired |
|---:|---|---:|---:|---:|
| 1 | Shipped | 14,178 | 42 | 24,976 / 24,934 |
| 1 | Preserve every output edge | 14,178 | 35 | 24,969 / 24,934 |
| 1 | Minimum words at minimum latency | 14,178 | 34 | 24,968 / 24,934 |
| 1 | Allow one extra compute edge | 14,179 | 33 | 24,968 / 24,935 |
| 4 | Shipped | 54,885 | 166 | 74,255 / 74,089 |
| 4 | Preserve every output edge | 54,885 | 127 | 74,216 / 74,089 |
| 4 | Minimum words at minimum latency | 54,885 | 123 | 74,212 / 74,089 |

Each run checks actual command issue and completion, every RAM write, the registered output stream and final synchronous readback. There are 1,536 coefficients per job. The hardwired controller gets the same candidate schedule compiled into its decode table. For the minimum-latency packed images, one row in the one-job run and four rows in the four-job run finish one compute edge later than in the shipped schedule. Under the measured sequential cold-load protocol every row reaches the host earlier on TTA because it starts work after fewer program writes. Once a program is resident, those configuration savings have already been realized. [28 RTL runs and changed rows](../evidence/optimized_schedules.json)

## Two lower bounds you can check by hand

Count from the first issue edge through the final physical write, including both edges. Each job needs five forward transforms, six inverse transforms, 30 MAC commands and six stores. A forward and an inverse occupy the same transform engine for 1,097 and 1,362 edges, respectively. A MAC takes 266 edges and a store takes 258. A different engine can consume a result on the producer's last edge. These assumptions come from the implemented unit interfaces and are checked against the RTL in every run.

1. **Compute time.** The transform engine must spend at least `5 × 1,097 + 6 × 1,362 = 13,657` edges per job. Its final operation is an inverse, followed by at least 257 more edges to finish its row's store. With four jobs that gives `4 × 13,657 + 257 = 54,885`. With one job every row depends on all five forward transforms. After the last forward, at least one MAC using its result must complete before the first inverse. Sharing the completion edge at each end of the 266-edge MAC leaves 264 unoccupied transform edges, so the bound becomes `13,657 + 264 + 257 = 14,178`.
2. **Program words at that time.** Each MAC uses a distinct issue edge on the single MAC engine. The first forward has no input-ready MAC to issue with it. All MACs must already be finished by the last inverse. The last store needs another later edge. This gives at least `120 + 3 = 123` words for four jobs. For one job to reach the compute bound, the first inverse must issue on the completion edge of the MAC that consumed the last forward. A second MAC can issue only on the following edge. This adds one more non-MAC issue edge, for at least `30 + 3 + 1 = 34` words.

The measured packed schedules meet both bounds. The proof covers these commands, the single non-reentrant engine of each type, and this ISA's one program word per distinct issue edge. A different algorithm, arithmetic engine or packet encoding changes the optimization problem. To see how the optimum changes when a consumer needs one complete job early, compare the two possible [first-job and full-batch compute tradeoffs](batch-latency.md).

### What does one extra compute edge buy?

```sh
python tools/optimize_schedule.py --jobs 1 --delay-first-inverse 1 --write one-extra.txt
python tools/workbench.py --jobs 1 --schedule one-extra.txt
```

Delaying the earliest inverse by one edge lets it issue with the next MAC. The single-job image shrinks to **33 words**. On a cold load, the one saved program write pays for the extra compute edge exactly. If the program is already resident, the 34-word image finishes one edge sooner.

These runs also certify the lowest cold latency for the measured host protocol. The protocol serially loads the full matrix, vector, twiddles and program at one word per edge, then computes and performs a full address-ordered readback. At one job, a schedule taking 14,178 compute edges needs at least 34 program words; any slower schedule takes at least 14,179 edges and at least 33 words. The fixed host and scan cost is 10,756 edges, so both candidates attain the minimum of **24,968**. For four jobs the compute and unrestricted packet lower bounds are both met by one program, giving **19,204 + 54,885 + 123 = 74,212**. A host that overlaps configuration with operand loading, caches inputs or requests only a subset of the results has a different timing boundary.

## Reproduce the packing on an editable schedule

```sh
python tools/optimize_schedule.py --jobs 4 --write packed-4.txt
python tools/workbench.py --jobs 4 --schedule packed-4.txt
```

Pass `--input my-schedule.txt` to the first command to start from a different schedule. Use `--keep-write-times` to pin every store to its original issue edge. Output row order and each physical write edge then stay identical when measured from core start. Both modes retain the original order of commands on each engine.

The packer fixes two engines and considers the issue window of each command on the third. A dynamic program tracks how many commands can share an existing issue edge. At any fixed score, earlier completion admits all future choices available to a later completion. Trying the earliest legal edge and earliest legal shared edge therefore solves this single-engine subproblem. The packer tries each engine order and both scan directions, keeping the smallest legal program. Ties favor earlier output rows. The global certificate above applies to the two supplied workloads; for an edited workload the packer returns a feasible candidate.

## Does a smaller table use less logic?

Optional, with Yosys and ABC installed:

```sh
python tools/map_schedule_control.py
```

| Standalone controller mapped to Xilinx 7-series primitives | Logic LUT1–LUT6 | RAM64M | Flip-flops |
|---|---:|---:|---:|
| Hardwired, shipped table | 558 | 0 | 21 |
| Hardwired, preserved write edges | 529 | 0 | 21 |
| Hardwired, packed table | 476 | 0 | 21 |
| Writable TTA, all images | 386 | 104 | 62 |

Both one- and four-job entries are present in every fixed table. The TTA program store retains its 256 × 77-bit capacity for every image. Each column counts a different primitive type, so the logic-LUT column alone excludes part of the TTA implementation. The numbers come from Yosys 0.70 synthesis before placement. Routed slice counts, clock frequency and energy require separate measurements. [Exact mapping command, cell types and source hashes](../evidence/optimized_control_xc7.json)
