# Four requests on one loaded accelerator

Run `python tools/residency.py` with Icarus Verilog on your PATH. All four host policies use the existing accelerator, program and registered parent. The command rebuilds both controllers, executes the four-request sequence for each policy, and checks every coefficient on three interfaces. The optional `--json report.json` records the counter values for each request.

| Four successive single-job requests | Dedicated cycles | TTA cycles |
|---|---:|---:|
| Reload every region and program, then scan the result RAM | 99,736 | 99,904 |
| Retain the unchanged matrix, twiddles and program | 83,608 | 83,650 |
| Also submit program words alongside operand loads | 83,608 | 83,608 |
| Also issue each result RAM read as its stream word arrives | 77,468 | 77,468 |

Configuration costs 42 host transfers per single-job program load. When program and operand ports are both available, these transfers occupy the same 42 clock edges. TTA still requires its program store, configuration path and host bandwidth. A host restricted to one combined transfer per edge should use the second row for retained operands. The dedicated controller takes no configuration words.

Each core compute window stayed at 14,178 cycles. Keeping the matrix for requests 1 and 3 saved two 7,680-word loads; the three later requests kept the 256 twiddles. The four inputs were distinct. On request 2 the matrix seed changed, so the full new matrix was loaded. The last row also avoids 1,535 cycles of trailing scan per request. There are still 1,536 separate RAM read requests and 1,536 checked responses per product. The host uses the address signalled by the registered stream; a system requiring a different response order must add suitable storage or keep the sequential scan.

For example, results of the second request with a resident matrix first reach the host's RAM-response port on inclusive edge 8,398 with live reads; the deferred scan gives edge 15,463. The final responses arrive on edges 15,463 and 16,998 respectively. Each time starts at that request's first accepted operand. These are clock counts from RTL simulation; system DMA, host software and FPGA routing are outside this timing window. [Per-request counters](../evidence/residency.json)

## Hypotheses and acceptance criteria

1. Each request uses a fresh five-polynomial input vector. The forward transform overwrites its input banks; all 1,280 input words must therefore be submitted on every request. An unchanged pre-expanded matrix, public twiddles, and TTA program should survive without another load.
2. During the idle phase configuration and operand loading have separate one-word ports. Submitting configuration alongside operands should hide the single-job program's load latency. Total traffic on both ports must still be recorded.
3. The registered result stream identifies a word that has already reached the result RAM. A host can use the stream address to issue an independent RAM read while later coefficients are still being computed. This should reduce time through the final RAM response, and the first response should arrive earlier. The host must accept one stream word and one read response per clock with no backpressure.

Use the same four requests for both controllers. The matrix seed and public input-vector number are (0,0), (0,1), (1,2), and (1,3). Each request computes all six rows. Check every physical result RAM write, registered stream word, and synchronous read response against the schoolbook fixture for that pair. Count edges inclusively, from the first accepted host transfer to the last RAM response; issue the next request on the immediately following edge, without reset. All policies must produce the same 6,144 coefficients and the same compute-window length. Test the policies separately so each change has a measured control.

Two deliberate faults test the reuse assumptions. Skipping the fresh input on request 1 feeds old transformed data into the forward transform. Keeping matrix seed 0 when request 2 asks for seed 1 produces a matrix mismatch. In both tests the simulation must reject the first wrong physical write on the affected request, for each controller.

## Follow-up hypothesis: change the matrix, keep the vector

If two different matrix products request exactly the same vector, its already transformed representation should survive the first product in the five input banks. A second program that skips the five forward transforms should save the 1,280-word vector reload and reduce core cycles. Compare against an equally capable fixed schedule with both modes and against a full-transform baseline on both controllers. Still load every changed matrix, count all program words, and collect every result through the physical write, registered stream and independent RAM read. Test a changed vector after a cached request, and deliberately reuse the wrong vector as a negative control.

Run `python tools/cached_vector.py --check`. The request pairs (matrix seed, vector number) are (0,0), (1,0), (0,1), (1,1). Each transfer loads the next 7,680 matrix words. The two equal-vector pairs occur in an alternating matrix test such as replaying a known input against candidate matrices. Ordinary requests with independently changing vectors cannot use this shortcut. The workload covers the matrix product only; it gives no total signature latency.

| Same four logical products | Core cycles per request | Total host cycles | TTA program transfers |
|---|---|---:|---:|
| TTA or fixed, always recompute the transform | 14,178 / 14,178 / 14,178 / 14,178 | 92,828 | 42 |
| Two-entry TTA or equally capable two-mode fixed controller | 14,178 / 9,758 / 14,178 / 9,758 | 81,428 | 84 |
| TTA, overwrite entry zero on each mode change | 14,178 / 9,758 / 14,178 / 9,758 | 81,428 | 168 |

For a reused vector, five forward commands disappear. All six inverse transforms, 30 MAC commands and six stores remain. A hot request takes 17,443 cycles including loading its new matrix and reading every result, compared with 23,143 when reloading and transforming the same vector. The difference consists of 4,420 compute cycles and 1,280 input-load cycles. Request 2 needs a different vector, so both policies restore the input and run its forward transforms. Forcing the cached mode on request 2 fails on the first output word with either controller. [Per-request counters and negative controls](../evidence/cached_vector.json)

The host tracks which vector version the five banks contain and whether its forward transforms finished. A write to one of those banks or an aborted transform invalidates that record. The prototype has no hardware cache tags.

With the existing command durations, 9,758 compute cycles is also a lower bound for this six-row product with transformed inputs. The first inverse can start no earlier than edge `5 × 266 − 1 = 1,329` after five MACs on its row. The six inverse transforms share one engine for `6 × 1,362` edges. The final store can start at its inverse's completion edge and occupies 258 edges. Counting the two shared completion/issue edges gives `5 × 266 − 1 + 6 × 1,362 − 1 + 258 = 9,758`. The row-major cached schedule attains the bound in RTL. A change to the hardware service times changes the bound.

Both controllers have identical arithmetic, memories and parent interfaces. For the two-entry comparison both selectors now choose between two single-vector schedules; this experimental fixed table replaces the stock four-job selection. The fixed side has both policies compiled in. On TTA the host adds the cached program when request 1 needs it, over the existing configuration port while loading the matrix. The single-entry variant also rewrites the original program for request 2 and the cached version for request 3. Its scoreboard checks that every configuration write stays below address 64, leaving the other entry untouched. Overlapping configuration with matrix loading explains the equal elapsed times despite different transfer counts. No resource or frequency numbers have been measured for the experimental fixed table.
