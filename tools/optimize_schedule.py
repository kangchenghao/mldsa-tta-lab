"""Find a smaller TTA image at a fixed deadline by retiming shared-engine commands."""

import argparse
from bisect import bisect_left
from dataclasses import replace
from itertools import permutations
from pathlib import Path

from schedule import SERVICE, dependencies, load_events, packets, validate


def engine(op):
    return "transform" if op in ("fwd", "inv") else op


def key(event):
    return event.op, event.job, event.row, event.col


def makespan(events):
    return max(e.tick + SERVICE[e.op] for e in events)


def delay_first_inverse(events, edges):
    """Insert a gap before the first inverse, preserving all later relative distances."""
    if edges < 0:
        raise ValueError("The inserted gap must be nonnegative")
    start = next(e.tick for e in events if e.op == "inv")
    return [replace(e, tick=e.tick + edges) if e.tick >= start else e for e in events]


def compute_lower_bound(jobs):
    """Inclusive core start to final write, for this command DAG and service times."""
    transform = jobs * (5 * SERVICE["fwd"] + 6 * SERVICE["inv"])
    # With one job the last forward must feed at least one MAC before *any*
    # inverse is ready. Consumers can issue on the producer's completion edge.
    startup_bubble = SERVICE["mac"] - 2 if jobs == 1 else 0
    # The last transform is an inverse; its dependent store must still drain.
    return transform + startup_bubble + SERVICE["store"] - 1


def packet_lower_bound(jobs):
    """Lower bound on packet count at minimum compute latency, without row deadlines."""
    # First transform, last inverse and final store are separate non-MAC edges.
    # At the one-job compute bound the first inverse must issue on the previous
    # MAC's completion edge, one edge too early for another MAC to join it.
    return 30 * jobs + 3 + int(jobs == 1)


def retime_one(events, jobs, which, deadline, reverse, job_deadlines=None):
    """Maximize issue coincidences for one engine, fixing the other two and command order."""
    graph = dependencies(jobs)
    by_key = {key(e): e for e in events}
    commands = [e for e in events if engine(e.op) == which]
    anchors = sorted({e.tick for e in events if engine(e.op) != which})
    releases = {key(e): 0 for e in commands}
    latest = {key(e): deadline - SERVICE[e.op] for e in commands}
    if which == "store" and job_deadlines:
        for event in commands:
            latest[key(event)] = min(deadline, job_deadlines.get(event.job, deadline)) - SERVICE["store"]
    if commands[0].tick == 0:
        latest[key(commands[0])] = 0  # The controller starts by issuing the first packet.
    for child, parents in graph.items():
        for parent in parents:
            if engine(parent[0]) == engine(child[0]):
                continue  # Engine order and full service already enforce this edge.
            delay = SERVICE[parent[0]] - 1
            if child in releases:
                releases[child] = max(releases[child], by_key[parent].tick + delay)
            if parent in latest:
                latest[parent] = min(latest[parent], by_key[child].tick - delay)

    # In reversed time every start t maps to -t. The gap between two starts
    # is still the service time of the earlier command in *forward* time.
    if reverse:
        commands.reverse()
        anchors = [-t for t in reversed(anchors)]
    states = {0: (-deadline - 1, ())}
    for i, event in enumerate(commands):
        op = key(event)
        low, high = releases[op], latest[op]
        if reverse:
            low, high = -high, -low
        gap = SERVICE[event.op if reverse else commands[i - 1].op] if i else 0
        next_states = {}
        for count, (prev, route) in states.items():
            first = max(low, prev + gap)
            if first > high:
                continue
            # At a given score, an earlier finish can take every continuation
            # that a later one can. Only ASAP and the earliest anchor matter.
            pos = bisect_left(anchors, first)
            choices = [(first, count)]
            if pos < len(anchors) and anchors[pos] <= high:
                if anchors[pos] == first:
                    choices.clear()
                choices.append((anchors[pos], count + 1))
            for tick, score in choices:
                if score not in next_states or tick < next_states[score][0]:
                    next_states[score] = tick, route + (tick,)
        states = next_states
    if not states:
        raise ValueError("No feasible retiming; the input order already exceeds the deadline")
    route = states[max(states)][1]
    times = {key(e): (-t if reverse else t) for e, t in zip(commands, route, strict=True)}
    return sorted((replace(e, tick=times.get(key(e), e.tick)) for e in events),
                  key=lambda e: (e.tick, e.op, e.job, e.row, e.col))


def compact(events, jobs, *, keep_write_times=False, job_deadlines=None):
    """Minimize packet count heuristically, breaking ties toward earlier row visibility."""
    validate(events, jobs)
    if job_deadlines and any(e.tick + SERVICE["store"] > job_deadlines[e.job]
                             for e in events if e.op == "store" and e.job in job_deadlines):
        raise ValueError("The supplied schedule must already meet the requested job deadlines")
    deadline = makespan(events)
    def rank(plan):
        return len(packets(plan)), makespan(plan), tuple(e.tick for e in plan if e.op == "store")

    best = events
    engines = ("transform", "mac") if keep_write_times else ("transform", "mac", "store")
    for order in permutations(engines):
        for reverse in (False, True):
            plan = events
            previous = len(packets(plan))
            while True:
                for which in order:
                    plan = retime_one(plan, jobs, which, deadline, reverse, job_deadlines)
                size = len(packets(plan))
                if rank(plan) < rank(best):
                    validate(plan, jobs)
                    best = plan
                if size >= previous:
                    break
                previous = size
    return best


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, choices=(1, 4), default=1)
    parser.add_argument("--input", type=Path, help="start from this validated schedule instead of the shipped one")
    parser.add_argument("--delay-first-inverse", type=int, default=0, metavar="EDGES",
                        help="insert a gap before the first inverse, then pack against that deadline")
    parser.add_argument("--keep-write-times", action="store_true",
                        help="preserve the exact issue edge of every output store")
    parser.add_argument("--write", type=Path, help="write the retimed issue schedule to this file")
    args = parser.parse_args()
    original = load_events(args.jobs, args.input)
    if args.delay_first_inverse < 0:
        parser.error("--delay-first-inverse must be nonnegative")
    delayed = delay_first_inverse(original, args.delay_first_inverse)
    result = compact(delayed, args.jobs, keep_write_times=args.keep_write_times)
    print(f"{args.jobs} job(s): {len(packets(original))} -> {len(packets(result))} program words; "
          f"{makespan(result):,} compute cycles. Lower bounds: {compute_lower_bound(args.jobs):,} "
          f"cycles and {packet_lower_bound(args.jobs)} words at that latency without extra row deadlines.")
    if args.write:
        text = "# issue_edge operation job row column\n"
        text += "".join(f"{e.tick:10d} {e.op:5s} {e.job:3d} {e.row:3d} {e.col:3d}\n"
                        for e in result)
        args.write.write_text(text, encoding="ascii")


if __name__ == "__main__":
    main()
