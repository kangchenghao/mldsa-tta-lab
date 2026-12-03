# Edit a schedule

Each line in `schedules/jobs-1.txt` or `schedules/jobs-4.txt` specifies an issue edge, operation, job, row and column. Edge 0 is the core start edge. A `-1` index means that the operation does not use that dimension. Several lines may share the same edge if they target distinct engines.

| Operation | Input and output | Earliest next issue on this engine |
|---|---|---:|
| `fwd` | Transform input column `col` of one job | 1,097 edges |
| `mac` | Accumulate column `col` into output row `row` | 266 edges |
| `inv` | Inverse transform an accumulated row, then scale | 1,362 edges |
| `store` | Write the 256 canonical output coefficients of a row | 258 edges |

The forward and inverse transforms use the same engine. A consumer on a different engine can accept its command on the producer's last-write edge; it reads its operands later. For example, a forward command at edge 0 allows a dependent MAC at edge 1,096 and the next forward command at edge 1,097.

The programmable controller issues up to four moves in a 77-bit word. Each move selects a 9-bit literal or register value and one socket or descriptor register. The compiler fills spare slots with operands for the following packet. Sixteen bits encode the wait between packets, and one bit ends the program. The dedicated controller maps the same issue edges directly to hardware enables and descriptor fields.

## A one-minute experiment

1. Open `schedules/jobs-1.txt` in a disposable checkout. Add eight to the edge of its final `store` line. Keep all other rows at their current edges.
2. Run `python tools/schedule.py --write`. Both hardware control representations are regenerated after resource, dependency and capacity checks.
3. Run `python tools/verify.py`. The raw-core scoreboards should still agree on every coefficient. Both computations take eight additional edges. The default run checks the single-job schedule on seed 0.

Use `python tools/schedule.py` without options to check that the current source events and generated files agree. This checks the supplied schedule's legality and reproducibility. The previous implementation reports apply to the original, unmodified release schedule.
