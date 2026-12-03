# Choose which output arrives first

Suppose a downstream stage wants all 256 coefficients of row 5 before it can start. The complete 6 × 5 product, canonical output addresses and numerical precision stay the same. With the shipped program row 5 arrives last. Swapping the row descriptors for rows 0 and 5 in the MAC, inverse-transform and store commands gives that stage its input **6,810 cycles earlier**. Another row takes its place at the end.

```sh
python tools/workbench.py --priority-row 5
```

| Cold, one job | Row 5 ready | Final RAM readback | Compute cycles |
|---|---:|---:|---:|
| Shipped TTA program | 23,438 | 24,976 | 14,178 |
| TTA with row 5 prioritized | 16,628 | 24,976 | 14,178 |
| Shipped fixed controller | 23,396 | 24,934 | 14,178 |
| Fixed controller with a recompiled schedule | 16,586 | 24,934 | 14,178 |
| Shipped fixed controller with host row remapping | 16,586 | 24,934 | 14,178 |

**When row layout is fixed**, the TTA can change the output order by loading new instructions. A dedicated controller with the desired schedule built in achieves the same core timing. **When layout is negotiable**, the host can swap two incoming matrix rows and translate outgoing row tags and read addresses. The shipped dedicated circuit then delivers the same logical row early. The workbench runs that third experiment on the unchanged fixed-controller binary, with the same 1,536 verified logical results and the same number of host transfers. Software address arithmetic, host memory-copy time and downstream compute are outside these FPGA-edge counts.

## Change one issue edge

The default command creates an editable copy at `build/workbench/try-jobs-1.txt`. On its final `store` line, change `13920` to `13928`. Then run:

```sh
python tools/workbench.py --schedule build/workbench/try-jobs-1.txt
```

Both controllers now finish in **14,186** compute cycles. Try `13919` instead and the dependency check identifies the inverse transform that still owns the result. The original schedule and generated production tables stay available for comparison. Subsequent runs preserve your editable copy.

Open `build/workbench/index.html` to compare two measured timelines on the same clock axis. Select a different job or row, hover over a command to see its physical addresses and inclusive edges, or inspect the accessible event table. The adjacent CSV and JSON contain the exact intervals and counters. The viewer runs offline.

Use `--jobs 4` for four products, `--seed 1` for the other independent matrix fixture and `--out DIRECTORY` for a separate report. The TTA simulator compiles once per comparison. Each changed hardwired control table compiles in a temporary directory. All cases use the same parent RTL and arithmetic hardware. [Scheduling format](schedules.md) · [Parent protocol and clock boundaries](parent.md)

Use `--compare serial` to compare the shipped schedule with engines running one at a time. Use `--compare packed` to inspect the retimed schedule with fewer program words. Both use the same viewer and verify the complete experiment on TTA and fixed control. [Packed schedules](packing.md)
