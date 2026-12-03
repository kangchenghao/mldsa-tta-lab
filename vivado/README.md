# Test the registered parent in Vivado

Use Vivado 2023.2 with Kintex-7 support. Unzip the project into a writable folder. Open the Tcl Console and run these lines, replacing the example directory with the one containing `run_all.tcl`.

```tcl
cd {D:/fpga/mldsa-tta-lab}
source run_all.tcl
```

The script runs eight parent testbench simulations, then routes the dedicated and programmable versions of the same registered parent. Both use one implementation thread, the same `xc7k325tffg676-2`, a 10 ns clock and a single external BUFG site. The 0 ns minimum and 2 ns maximum interface delays apply to the outer parent ports. There are no false-path or multicycle exceptions. The launch registers and the accelerator use the same clock.

**Return the entire `return_reports/<run-id>` folder**, including when a case fails. It contains the raw timing, utilization and DRC reports, input constraints, simulation logs and two summaries. Keep `input_sources.tsv` in the returned folder so byte counts and CRC32 can tie the run to the source archive even on machines without Git. Large routed checkpoints stay under `runs/<run-id>`.

## Read the measurements

- In `dedicated/summary.tsv` and `tta/summary.tsv`, `parent_address_paths` covers setup and hold on the registered loading and readback addresses, plus the configuration address on TTA. `address_bits.tsv` lists the actual launch cells, worst setup and hold endpoints and clock pair for each bit. The dedicated controller has no program RAM and uses 26 address bits; TTA uses 34.
- `parent_to_core_*_hold.rpt` follows the launches to the core's load capture registers, result RAM address pins and TTA program RAM address pins. `parent_*_all_hold.rpt` includes bank selection and other fanout from those same address registers. Corresponding setup reports use the `_setup` suffix. A renamed or unobserved target is marked for review.
- `outer_to_parent_*_hold.rpt` covers the outer input ports to the launch registers. The separate whole-parent `status` includes those ports and every other timed path. If `parent_address_paths=MET` and `status=NOT_MET`, the selected internal paths passed; the complete parent still missed the clock target. Use `all_hold.rpt`, `all_setup.rpt` and `timing_summary.rpt` to find the remaining endpoints.
- Incomplete routing or route errors force the address result to `REVIEW_REQUIRED`. You can exercise these verdict rules without an FPGA toolchain by running `tclsh tests/test_timing.tcl` from the repository root (Tcl 8.6 or later).
- `simulation/summary.csv` reports cycle counts including both the first and last edges. The physical write occurs in the core; the visible stream reaches the host one edge later. The readback column includes reading every result through the parent's synchronous RAM interface. Each testbench verifies the physical write, the registered stream, and the independent RAM readback against the expected words.
- `timing_and_latency.csv` combines the XSim counts and the whole-parent implementation status. Converted microseconds are populated only for a routed target passing all checks. They describe the tested OOC clock point; a complete board and its external interfaces require a separate implementation.

The parent build uses Vivado's timing-path objects for launch, capture and worst-slack queries. The OOC clock budget models a synchronous parent environment. [Vivado timing path queries](https://docs.amd.com/r/2023.2-English/ug835-vivado-tcl-commands/get_timing_paths) · [OOC timing constraints](https://docs.amd.com/r/2023.2-English/ug905-vivado-hierarchical-design/Timing-Constraints)
