# Driving the registered parent

Instantiate `mldsa_parent` with `PROGRAMMABLE=1` for TTA or `0` for the hardwired controller. All signals use rising edges of `clk`; assert synchronous `reset` and wait for `load_ready` before submitting a job. The host uses separate load, compute and result-read phases. At startup hold reset for at least two clock edges, as in the testbench.

| Host action | Contract |
|---|---|
| Load operands | With `load_ready` high and reset low, present `load_valid`, `load_kind`, `load_addr` and `load_data` together. Each accepted edge transfers one 23-bit word. Kind 0 selects the matrix, 1 the input vector, and 2 the twiddles. Each has its own zero-based word address. |
| Configure TTA | Present `cfg_we`, `cfg_addr` and the 77-bit `cfg_word` while idle. Entry addresses are 0 for one job and 64 for four jobs. The dedicated controller ignores configuration inputs. |
| Start | On a separate idle edge, pulse `start` for one cycle and present `batch4`. The parent closes its load window, then forwards the registered launch to the core one edge later. |
| Consume the stream | On each asserted `out_valid`, consume `out_job`, `out_row`, `out_index` and `out_data` together. The stream has no backpressure. A write is visible one edge after physical commit. |
| Read results | After writes finish, drive `out_read_en` and a word address. The registered response `out_read_valid/out_read_data` arrives two edges later. Address is `job*1536 + row*256 + index`. Reads can issue on consecutive edges. |

`complete` is a drained-job level; a new accepted start clears it. A reset aborts in-flight computation and clears response validity. Reload operands modified by the interrupted job before a general restart. The memories have no reset clear. Inputs presented during a reset or outside their acceptance phase do not queue.

The source and capture registers for the formerly failing address paths are checked in the XC7 mapped netlist. Each of the 13 load bits goes through a host launch register and a core capture register before reaching matrix memory. The high result-read address bits may select among memory banks and the high configuration bits may enable program RAM banks. These are part of the physical address function as well. Re-run `python tools/check_parent_mapping.py` with Yosys and ABC installed to inspect mapped connectivity. Post-route delay and slack come from the separate Vivado flow. [Primitive-level connectivity](../evidence/parent_mapping.json) · [Vivado instructions](../vivado/README.md)
