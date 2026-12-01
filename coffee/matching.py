"""Weekly pairing: choose pairs and 30-min slots together with CP-SAT.

Pure module: no Slack, no DB. The caller supplies everything for one week.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from itertools import combinations

from ortools.sat.python import cp_model

# Objective weights. MATCH dominates so that matching someone always beats
# leaving them out (repeats and RM<->RM pairs are a last resort, not forbidden).
MATCH = 1000
PRIORITY = 100  # per priority point, per person in the pair
NEVER_MET = 300
REPEAT_PER_WEEK = 20  # repeat pairs score by how long ago they met...
REPEAT_CAP = 200  # ...always below NEVER_MET
RM_RM_PENALTY = 150
NOISE = 5  # random tie-breaking, varies per seed (re-roll)


@dataclass(frozen=True)
class Person:
    id: str
    role: str  # "fellow" | "rm"
    due: int  # coffees wanted this week: 0, 1 or 2
    free: frozenset[datetime]  # slot starts this week, away dates removed
    priority: int = 0  # weeks due-but-unmatched


@dataclass(frozen=True)
class Match:
    a: str
    b: str
    start: datetime


@dataclass
class WeekInput:
    people: list[Person]
    # Pairs that must never meet (RM <-> their own fellows).
    forbidden: set[frozenset[str]] = field(default_factory=set)
    # Pair -> weeks since they last had a coffee (absent = never met).
    met_weeks_ago: dict[frozenset[str], int] = field(default_factory=dict)


def pair_weight(a: Person, b: Person, week: WeekInput, rng: random.Random) -> int:
    w = MATCH + PRIORITY * (a.priority + b.priority)
    ago = week.met_weeks_ago.get(frozenset((a.id, b.id)))
    w += NEVER_MET if ago is None else min(ago * REPEAT_PER_WEEK, REPEAT_CAP)
    if a.role == "rm" and b.role == "rm":
        w -= RM_RM_PENALTY
    return w + rng.randint(0, NOISE)


def match_week(week: WeekInput, seed: int = 0, time_limit_s: float = 10.0) -> list[Match]:
    rng = random.Random(seed)
    people = sorted((p for p in week.people if p.due > 0), key=lambda p: p.id)

    model = cp_model.CpModel()
    # y[(a, b, slot)] = 1 if a and b meet at slot.
    y: dict[tuple[str, str, datetime], cp_model.IntVar] = {}
    pair_vars: dict[tuple[str, str], list[cp_model.IntVar]] = defaultdict(list)
    by_person_day: dict[tuple[str, object], list[cp_model.IntVar]] = defaultdict(list)
    by_person: dict[str, list[cp_model.IntVar]] = defaultdict(list)
    objective = []

    for a, b in combinations(people, 2):
        if frozenset((a.id, b.id)) in week.forbidden:
            continue
        common = sorted(a.free & b.free)
        if not common:
            continue
        w = pair_weight(a, b, week, rng)
        for slot in common:
            v = model.new_bool_var(f"{a.id}|{b.id}|{slot.isoformat()}")
            y[(a.id, b.id, slot)] = v
            pair_vars[(a.id, b.id)].append(v)
            for pid in (a.id, b.id):
                by_person_day[(pid, slot.date())].append(v)
                by_person[pid].append(v)
            # Tiny per-slot noise spreads coffees across the week.
            objective.append((w + rng.randint(0, 1)) * v)

    for vs in pair_vars.values():
        model.add(sum(vs) <= 1)  # a pair meets at most once a week
    for vs in by_person_day.values():
        model.add(sum(vs) <= 1)  # at most one coffee per person per day
    due = {p.id: p.due for p in people}
    for pid, vs in by_person.items():
        model.add(sum(vs) <= due[pid])

    model.maximize(sum(objective))
    solver = cp_model.CpSolver()
    solver.parameters.random_seed = seed
    solver.parameters.num_workers = 1  # deterministic for a given seed
    solver.parameters.max_time_in_seconds = time_limit_s
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return []

    matches = [Match(a, b, slot) for (a, b, slot), v in y.items() if solver.value(v)]
    return sorted(matches, key=lambda m: (m.start, m.a, m.b))
