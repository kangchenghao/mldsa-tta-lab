# When one job needs to finish first

Four independent ML-DSA matrix products share a transform engine, a MAC engine and a store engine. Suppose the consumer needs all 1,536 coefficients from one selected product as soon as possible. A different command order gets the selected result **833 compute edges earlier** and finishes the whole batch **264 edges later**. The programmable controller and an individually compiled hardwired controller achieve exactly the same compute times for each schedule.

| Schedule | Selected job, core edges | Four jobs, core edges | TTA program words | Selected job visible, cold TTA | All 6,144 words read, cold TTA |
|---|---:|---:|---:|---:|---:|
| Throughput first | 15,011 | 54,885 | 124 | 28,193 | 74,213 |
| Throughput first, smaller image | 15,012 | 54,885 | 123 | 28,193 | 74,212 |
| Selected job first | 14,178 | 55,149 | 127 | 27,363 | 74,480 |
| Selected job first, smaller image | 14,179 | 55,149 | 126 | 27,363 | 74,479 |

Core counts include the first issue edge and last physical write for the job or batch. The last two columns start at the first external load. The selected job becomes visible when its final coefficient crosses the registered output interface. Full readback includes the subsequent sequential scan of all output RAM. Saving a configuration word pays for the extra compute edge in each smaller image. Two matrix fixtures gave identical timing and correct output at every coefficient in all 16 registered-parent runs. [Measured results and four program-image hashes](../evidence/batch_latency.json)

The hardwired throughput-first table reaches selected-job visibility in 28,069 cold edges and final readback in 74,089. For the selected-job-first table those counts are 27,236 and 74,353. Fixed control benefits from having its program built in. With the writable TTA, software can select a different policy for the next batch by loading its image into the same hardware. A fixed design supporting both policies could choose between built-in schedules at runtime. This experiment measures the four individually compiled fixed schedules. A dual-policy selector would need its own area and timing measurements.

## Why these two compute tradeoffs exhaust the possibilities

Every target job needs five forward transforms of 1,097 edges and six inverses of 1,362 edges, totaling 13,657 occupied edges on the shared transform engine. The last inverse must also drain 257 more edges to finish its store. Consider the point at which the selected job's last inverse finishes.

- If a transform for another job has already run, it costs at least 1,097 edges. The selected result therefore takes at least `13,657 + 1,097 + 257 = 15,011` edges. The four-job lower bound is `4 × 13,657 + 257 = 54,885`. The throughput-first schedule reaches both bounds.
- If all transforms up to that point belong to the selected job, its final forward must complete and a dependent MAC must run before its first inverse. At least 264 transform edges are idle by that point. The selected result takes at least `13,657 + 264 + 257 = 14,178` edges, and the full batch at least `4 × 13,657 + 264 + 257 = 55,149`. The selected-job-first schedule reaches both.

These cases cover the current fixed operation graph, service times and one non-preemptible engine per type. They establish the two undominated pairs for the compute window. The cold columns measure the particular serialized loading and readback protocol above. [Service times and packing bounds](packing.md)

## Reproduce and switch target

Run from the repository root with Python 3.10+ and Icarus Verilog.

```sh
python tools/batch_latency.py
python tools/batch_latency.py --first-job 3 --export-policy early_job --export-schedule early-3.txt --export-image early-3.hex
python tools/workbench.py --jobs 4 --schedule early-3.txt
```

Job IDs run from 0 to 3. The first command checks all four policies on both fixtures and both controllers. The second checks the same cases with job 3 selected and exports a schedule and its complete 256-word ROM. Each exported program word uses 20 lowercase hex digits followed by LF. Use `--output results.json` to save the measurements and SHA-256 digests for all four images.
