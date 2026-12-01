"""Weekly pairing with CP-SAT.

Pure module: no Slack, no DB. The caller supplies everything for one week.

The model picks (pair, day) only: the sole time-based rule is one coffee per
person per day, so the exact slot within a day never affects feasibility. A
concrete slot is chosen from the pair's common slots that day after solving.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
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

Pair = frozenset[str]


def pair_key(a: str, b: str) -> Pair:
    """Unordered pair key used for `forbidden` and `met_weeks_ago`."""
    return frozenset((a, b))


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

    @property
    def pair(self) -> Pair:
        return pair_key(self.a, self.b)


@dataclass
class WeekInput:
    people: list[Person]
    # Pairs that must never meet (RM <-> their own fellows).
    forbidden: set[Pair] = field(default_factory=set)
    # Pair -> weeks since they last had a coffee (absent = never met).
    met_weeks_ago: dict[Pair, int] = field(default_factory=dict)


@dataclass(frozen=True)
class WeekResult:
    matches: list[Match]
    # Person id -> coffees they were due but didn't get (only ids with > 0).
    shortfall: dict[str, int]


class MatchingFailed(RuntimeError):
    """The solver found no solution (e.g. timed out). Not the same as 'nobody matched'."""


def pair_weight(a: Person, b: Person, met_weeks_ago: dict[Pair, int], rng: random.Random) -> int:
    w = MATCH + PRIORITY * (a.priority + b.priority)
    ago = met_weeks_ago.get(pair_key(a.id, b.id))
    w += NEVER_MET if ago is None else min(ago * REPEAT_PER_WEEK, REPEAT_CAP)
    if a.role == "rm" and b.role == "rm":
        w -= RM_RM_PENALTY
    return w + rng.randint(0, NOISE)


def violations(week: WeekInput, matches: list[Match]) -> list[str]:
    """Hard-rule breaches in `matches`. Empty list means valid."""
    people = {p.id: p for p in week.people}
    problems, seen_days = [], set()
    count: dict[str, int] = defaultdict(int)
    for m in matches:
        if m.pair in week.forbidden:
            problems.append(f"{m.a}+{m.b} is a forbidden pair")
        for pid in (m.a, m.b):
            if m.start not in people[pid].free:
                problems.append(f"{pid} is not free at {m.start}")
            if (pid, m.start.date()) in seen_days:
                problems.append(f"{pid} has two coffees on {m.start.date()}")
            seen_days.add((pid, m.start.date()))
            count[pid] += 1
    problems += [f"{pid} got {n} > due {people[pid].due}" for pid, n in count.items() if n > people[pid].due]
    if len({m.pair for m in matches}) < len(matches):
        problems.append("a pair meets twice")
    return problems


def match_week(week: WeekInput, seed: int = 0, time_limit_s: float = 10.0) -> WeekResult:
    rng = random.Random(seed)
    people = sorted((p for p in week.people if p.due > 0), key=lambda p: p.id)

    model = cp_model.CpModel()
    # x[(a, b, day)] = 1 if a and b meet that day.
    x: dict[tuple[str, str, date], cp_model.IntVar] = {}
    by_person_day: dict[tuple[str, date], list[cp_model.IntVar]] = defaultdict(list)
    by_person: dict[str, list[cp_model.IntVar]] = defaultdict(list)
    obj_vars, obj_weights = [], []

    for a, b in combinations(people, 2):
        if pair_key(a.id, b.id) in week.forbidden:
            continue
        days = sorted({s.date() for s in a.free & b.free})
        if not days:
            continue
        w = pair_weight(a, b, week.met_weeks_ago, rng)
        day_vars = []
        for day in days:
            v = model.new_bool_var("")
            x[(a.id, b.id, day)] = v
            day_vars.append(v)
            for pid in (a.id, b.id):
                by_person_day[(pid, day)].append(v)
                by_person[pid].append(v)
            obj_vars.append(v)
            obj_weights.append(w + rng.randint(0, 1))  # spreads coffees across days
        model.add_at_most_one(day_vars)  # a pair meets at most once a week

    for vs in by_person_day.values():
        model.add_at_most_one(vs)  # at most one coffee per person per day
    for p in people:
        model.add(cp_model.LinearExpr.sum(by_person[p.id]) <= p.due)

    model.maximize(cp_model.LinearExpr.weighted_sum(obj_vars, obj_weights))
    solver = cp_model.CpSolver()
    solver.parameters.random_seed = seed
    solver.parameters.num_workers = 1  # deterministic for a given seed
    solver.parameters.max_time_in_seconds = time_limit_s
    if solver.solve(model) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise MatchingFailed(solver.status_name())

    free = {p.id: p.free for p in people}
    matches = []
    for (a, b, day), v in x.items():
        if solver.value(v):
            options = sorted(s for s in free[a] & free[b] if s.date() == day)
            matches.append(Match(a, b, rng.choice(options)))
    matches.sort(key=lambda m: (m.start, m.a, m.b))

    got: dict[str, int] = defaultdict(int)
    for m in matches:
        got[m.a] += 1
        got[m.b] += 1
    shortfall = {p.id: p.due - got[p.id] for p in people if got[p.id] < p.due}
    return WeekResult(matches, shortfall)
