"""Apply changing matrices to a repeated vector with a runtime-loaded second schedule."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from residency import Request, check_stale, compile_parents, measure, report
from schedule import Event, SERVICE, compile_tta, fixed_table, load_events


def cached_schedule():
    """The five input banks already contain the NTT of the requested vector."""
    events = []
    mac_free = inverse_free = store_free = 0
    for row in range(6):
        for col in range(5):
            events.append(Event(mac_free, "mac", 0, row, col))
            mac_free += SERVICE["mac"]
        # A dependent engine may accept at its predecessor's completion edge.
        inverse = max(mac_free - 1, inverse_free)
        events.append(Event(inverse, "inv", 0, row, -1))
        inverse_free = inverse + SERVICE["inv"]
        store = max(inverse_free - 1, store_free)
        events.append(Event(store, "store", 0, row, -1))
        store_free = store + SERVICE["store"]
    return sorted(events, key=lambda e: e.tick)


def experiment(work, iverilog, vvp):
    full, cached = load_events(1), cached_schedule()
    # The normal batch selector gets two single-job meanings in this experiment.
    # The fixed table has both schedules from fabrication. TTA builds the same
    # second schedule but loads those words only when the host first needs it.
    table = fixed_table(full, 1) + fixed_table(cached, 4)
    compile_parents(work, iverilog, "\n".join(table) + "\n")
    full_words, cached_words = compile_tta(full), compile_tta(cached)
    if len(full_words) > 64 or len(cached_words) > 192:
        raise ValueError("Program does not fit the existing entry partition")
    image = [0] * 256
    image[:len(full_words)] = full_words
    image[64:64+len(cached_words)] = cached_words
    program = "matrix-sweep.hex"
    (work / program).write_text("".join(f"{word:020x}\n" for word in image), encoding="ascii")
    cached_cycles = cached[-1].tick + SERVICE["store"]
    # First inverse waits for one chain of five MACs. Six inverses share one
    # engine. The last inverse must drain before its 256-word store can finish.
    lower_bound = 5 * SERVICE["mac"] - 1 + 6 * SERVICE["inv"] - 1 + SERVICE["store"]
    if cached_cycles != lower_bound:
        raise ValueError("Cached schedule misses the current service-time lower bound")
    # Vectors change halfway through; each matrix differs from its predecessor.
    full_plan = [Request(i % 2, i // 2, load_twiddles=(i == 0),
                         primary_words=len(full_words) if i == 0 else 0) for i in range(4)]
    reuse_plan = list(full_plan)
    for i in (1, 3):
        reuse_plan[i] = replace(full_plan[i], load_input=False, secondary_entry=True,
                                secondary_words=len(cached_words) if i == 1 else 0)
    wrong_key = list(reuse_plan)
    wrong_key[2] = replace(reuse_plan[2], load_input=False, secondary_entry=True)
    # Same TTA will also accept either program at address zero on demand. Both
    # images have to be sent again when alternating. Entry 64 is never written.
    rewrite_plan = [replace(request, primary_words=0 if request.secondary_entry else len(full_words),
                            secondary_words=len(cached_words) if request.secondary_entry else 0,
                            rewrite_primary=True) for request in reuse_plan]
    with ThreadPoolExecutor(max_workers=4) as pool:
        cases = [pool.submit(measure, work, vvp, name, policy, plan, program, cached_cycles)
                 for name in ("dedicated", "tta")
                 for policy, plan in (("always_transform", full_plan), ("reuse_unchanged_vector", reuse_plan))]
        cases.append(pool.submit(measure, work, vvp, "tta", "rewrite_single_entry",
                                 rewrite_plan, program, cached_cycles))
        faults = [pool.submit(check_stale, work, vvp, name, "USE_PREVIOUS_VECTOR", wrong_key, 2, program)
                  for name in ("dedicated", "tta")]
    return {
        "schema": 1,
        "requests": [{"matrix_seed": r.matrix_seed, "input_vector": r.input_vector} for r in full_plan],
        "program_words": {"full": len(full_words), "transformed_vector": len(cached_words)},
        "cached_compute_lower_bound_cycles": lower_bound,
        "cases": [future.result() for future in cases],
        "negative_controls": [future.result() for future in faults],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, help="save request counters as JSON")
    parser.add_argument("--check", action="store_true", help="compare all measurements to checked-in evidence")
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="mldsa repeated vector ") as folder:
        result = experiment(Path(folder), args.iverilog, args.vvp)
    print("Two vector pairs, four changing matrices, all 6,144 result words checked per sequence.")
    print(f"{'controller':12} {'policy':23} {'core cycles by request':30} {'end-to-end':>10}")
    for case in result["cases"]:
        compute = ", ".join(str(r["core_cycles"]) for r in case["requests"])
        print(f"{case['controller']:12} {case['policy']:23} {compute:30} {case['sequence_cycles']:10,d}")
    report(result, "cached_vector", args)


if __name__ == "__main__":
    main()
