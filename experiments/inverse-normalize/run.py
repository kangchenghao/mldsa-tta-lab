"""Verify the stock and experimental normalization timings on matched parent interfaces."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from check_identity import check_identity
from normalize_profile import configure_deferred
from reference import Q, coefficients, inverse_weights
from schedule import SERVICE, compile_tta, dependencies, fixed_table, load_events
from verify import execute, executable
from workbench import read_measurement


SOURCES = ("datapath.sv", "dedicated.sv", "tta_control.sv", "mldsa_accel.sv", "parent.sv")
DEFERRED = {**SERVICE, "inv": 1097, "store": 259}


def retime(events, jobs, service):
    """Preserve each engine's command order; dispatch at the first legal edge."""
    graph = dependencies(jobs)
    free, finished, plan = {}, {}, []
    for event in events:
        key = (event.op, event.job, event.row, event.col)
        unit = "transform" if event.op in ("fwd", "inv") else event.op
        earliest_dependency = max((finished[k] for k in graph[key]), default=0)
        tick = max(free.get(unit, 0), earliest_dependency)
        plan.append(replace(event, tick=tick))
        free[unit] = tick + service[event.op]
        finished[key] = free[unit] - 1
    plan.sort(key=lambda e: (e.tick, e.op))
    lower_bound = (jobs * (5 * service["fwd"] + 6 * service["inv"]) +
                   (service["mac"] - 2 if jobs == 1 else 0) + service["store"] - 1)
    if len(plan) != 47 * jobs or max(free.values()) != lower_bound:
        raise ValueError("Schedule did not reach its transform-chain lower bound")
    return plan, lower_bound


def write_images(work, service):
    plans, counts, bounds, table = {}, {}, {}, []
    rom = [0] * 256
    for jobs, base, limit in ((1, 0, 64), (4, 64, 256)):
        plan, bound = retime(load_events(jobs), jobs, service)
        image = compile_tta(plan)
        if base + len(image) > limit:
            raise ValueError("Program image exceeds this entry")
        rom[base:base + len(image)] = image
        table.extend(fixed_table(plan, jobs))
        plans[jobs], counts[jobs], bounds[jobs] = plan, len(image), bound
    (work / "dedicated_table.svh").write_text("\n".join(table) + "\n", encoding="ascii")
    (work / "program.hex").write_text("".join(f"{word:020x}\n" for word in rom), encoding="ascii")
    return plans, counts, bounds


def simulate_case(work, image, plan, jobs, seed, tta_words, service):
    options = [f"+JOBS={jobs}", f"+SEED={seed}", "+WORKBENCH"]
    if tta_words:
        options.extend(("+PROGRAM=program.hex", f"+WORDS={tta_words}"))
    log = execute([executable("vvp"), image, *options], work)
    result = read_measurement(log, plan, jobs, seed, tta_words, 0, service)
    result.pop("intervals")  # The physical issue/done/write trace was checked above.
    return result


def prepare(work, service):
    work.mkdir(parents=True)
    shutil.copytree(ROOT / "vectors", work / "vectors")
    for name in SOURCES:
        shutil.copyfile(ROOT / "rtl" / name, work / name)
    shutil.copyfile(HERE / "inv256.svh", work / "inv256.svh")
    if service == DEFERRED:
        configure_deferred(work)
    return write_images(work, service)


def expect_failure(command, work, message):
    try:
        execute(command, work)
    except RuntimeError as exc:
        if message not in str(exc):
            raise
    else:
        raise ValueError(f"Missing expected failure: {message}")


def check_restart(work, deferred):
    # Low bytes hit zero, one, 255 and wrap boundaries on a complete spectrum.
    spectrum = [((i * 32736 + (i % 4)) * 256 + (0, 1, 128, 255)[i % 4]) % Q for i in range(256)]
    golden = coefficients(spectrum, inverse_weights())
    for name, words in (("spectrum.hex", spectrum), ("inverse-gold.hex", golden)):
        (work / name).write_text("".join(f"{w:06x}\n" for w in words), encoding="ascii")
    image = work / "restart.vvp"
    compile_args = [executable("iverilog"), "-g2012", "-s", "restart_tb", f"-Prestart_tb.DEFERRED={int(deferred)}",
                    "-I", ".", "-o", image, "datapath.sv", HERE / "restart_tb.sv"]
    execute(compile_args, work)
    sim = [executable("vvp"), image]
    for options, marker in (([], "RESTART_PASS inverse_abort=1 store_abort=1 stores=6"),
                            (["+SAME_EDGE_STORE"], "SAME_EDGE_STORE_PASS"),
                            (["+CROSS_JOB_STORES"], "CROSS_JOB_PASS banks=5,6 stores=5 words=1280"),
                            (["+REFILL_LEAD=0"], "REFILL_BOUNDARY_PASS lead=0"),
                            (["+EARLY_TRANSFORM"], "INDEPENDENT_FORWARD_PASS")):
        if marker not in execute([*sim, *options], work):
            raise ValueError(f"Missing directed coverage: {marker}")
    for lead in (1, 2):
        expect_failure([*sim, f"+REFILL_LEAD={lead}"], work, "MAC/store accumulator bank collision")
    if deferred:
        for flag, unit in (("ILLEGAL_MAC", "MAC"), ("ILLEGAL_INVERSE", "inverse")):
            expect_failure([*sim, "+" + flag], work, f"read of unnormalized accumulator by {unit}")
    # Exercise the circuit without its simulation-only bank collision assertion.
    # This diagnostic does not make same-bank busy overlap a supported schedule.
    execute([compile_args[0], "-DSYNTHESIS", *compile_args[1:]], work)
    if "REFILL_BOUNDARY_PASS lead=2" not in execute([*sim, "+REFILL_LEAD=2"], work):
        raise ValueError("Late refill changed the in-flight store representation")


def measure_profile(work, service):
    plans, counts, bounds = prepare(work, service)
    check_restart(work, service == DEFERRED)
    tasks = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for tta, kind in enumerate(("dedicated", "tta")):
            image = work / f"{kind}.vvp"
            execute([executable("iverilog"), "-g2012", "-s", "parent_tb", f"-Pparent_tb.PROGRAMMABLE={tta}",
                     "-I", ".", "-I", ROOT / "tests", "-o", image,
                     *SOURCES, ROOT / "tests/parent_tb.sv"], work)
            for jobs in (1, 4):
                for seed in (0, 1):
                    task = pool.submit(simulate_case, work, image, plans[jobs], jobs, seed,
                                       counts[jobs] if tta else 0, service)
                    tasks.append((kind, jobs, seed, task))
    rows = []
    for kind, jobs, seed, task in tasks:
        counters = task.result()
        if counters["core_cycles"] != bounds[jobs]:
            raise ValueError("RTL compute window differs from the service-chain lower bound")
        rows.append({"controller": kind, "jobs": jobs, "seed": seed, **counters})
    return {"service_edges": service, "runs": rows}


def check_word(work):
    image = work / "word.vvp"
    execute([executable("iverilog"), "-g2012", "-s", "word_tb", "-I", HERE, "-o", image, HERE / "word_tb.sv"], work)
    if f"WORD_PASS residues={Q}" not in execute([executable("vvp"), image], work):
        raise ValueError("Missing exhaustive RTL scale result")
    return check_identity()


def check_bad_carry(work):
    # Deliberately break a staged copy of the circuit. The full inverse-store
    # scoreboard must see bad data, even though the plain STORE still passes.
    prepare(work, DEFERRED)
    header = work / "inv256.svh"
    source = header.read_text()
    if source.count("|x[7:0]") != 1:
        raise ValueError("Unexpected carry implementation")
    header.write_text(source.replace("|x[7:0]", "1'b0"), encoding="ascii")
    try:
        check_restart(work, True)
    except RuntimeError as exc:
        if "checked store mismatch" not in str(exc):
            raise
    else:
        raise ValueError("A missing scale carry escaped the store scoreboard")


def run_all(work):
    math = check_word(work)
    result = {name: measure_profile(work / name, service) for name, service in
              (("existing", SERVICE), ("deferred", DEFERRED))}
    check_bad_carry(work / "missing-carry")
    return {"arithmetic": math,
            "controls": {"each_profile": ["abort final inverse round", "abort store with pending writes",
                                          "repeat normalized store", "col0 refill returns raw row",
                                          "col0 refill on inverse completion edge", "store on inverse completion edge",
                                          "refill on final store edge", "early transform cannot reissue before ready",
                                          "forward on separate y bank while accumulator is tagged"],
                         "cross_job_stores_per_profile": {"banks": [5, 6], "words_checked": 1280,
                                                          "same_edge_forwarding": ["match", "mismatch"],
                                                          "adjacent_scaled_to_plain": 2},
                         "same_bank_early_refill": {"before_final_store_edge": [1, 2],
                                                    "normal_simulation": "bank collision rejected",
                                                    "two_edges_early_without_guard": "256 exact store words"},
                         "deferred_expected_failures": ["MAC reads a tagged row", "inverse reads a tagged row",
                                                        "missing carry corrupts a physical output write"]},
            "profiles": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="compare to checked-in RTL evidence")
    group.add_argument("--output", type=Path, help="write the measured JSON")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="mldsa inv norm ") as raw:
        report = run_all(Path(raw))
    if args.check and json.loads((ROOT / "evidence/inverse_normalization.json").read_text()) != report:
        raise SystemExit("Tracked inverse normalization RTL measurements differ")
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    for name, row in report["profiles"].items():
        for case in row["runs"]:
            if case["seed"] == 0:
                print(f"{name:8} {case['controller']:9} {case['jobs']} job(s)  "
                      f"core {case['core_cycles']:,}  cold readback {case['cold_readback_cycles']:,}")
