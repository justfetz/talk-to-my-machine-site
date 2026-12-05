"""How many MSF fit on a truck? A row-pattern integer program for a two-level trailer load.

A *column* is one unit on the floor, optionally with a second unit on top of it.
A *row pattern* is a set of columns standing side by side across the trailer's width.
The trailer is filled front to back with rows, so the question becomes: how many times
should each row pattern be used? That is an integer program, solved here with
Google OR-Tools CP-SAT.

Everything is an integer: inches, pounds and square feet (1 MSF = 1,000 sq ft), so the
solver's arithmetic is exact and the Python, Java and C# versions agree digit for digit.

Every value in the example files is a synthetic assumption, not a plant's data or a
legal limit. Run:  python load_planner.py ../example_trailer.csv ../example_inventory.csv
"""

from __future__ import annotations

import csv
import sys
from dataclasses import dataclass
from fractions import Fraction
from math import factorial
from pathlib import Path

from ortools.sat.python import cp_model


# ---------------------------------------------------------------- the physical model


@dataclass(frozen=True)
class Trailer:
    length: int  # inside length of the floor, in
    width: int  # usable width (inside width or door opening, whichever is narrower), in
    height: int  # height of the door opening, in
    payload: int  # payload limit, lb
    zones: int = 2  # balance extension: equal floor zones
    max_zone_share_pct: int = 52  # balance extension: heaviest share any zone may carry
    kingpin: int = 36  # axle illustration: kingpin distance from the nose, in
    tandem: int = 570  # axle illustration: trailer tandem centre from the nose, in
    clearance: int = 2  # gap kept above a stack for the forklift, in

    @property
    def stack_limit(self) -> int:
        """The tallest unit or two-high stack allowed: the door less the clearance."""
        return self.height - self.clearance


@dataclass(frozen=True)
class Sku:
    name: str
    label: str
    length: int  # along the trailer when not turned, in
    width: int  # across the trailer when not turned, in
    height: int  # unit height including its pallet, in
    sheets: int  # sheets per unit; the sheet is the unit's footprint
    lb_per_msf: int  # board weight per 1,000 sq ft
    pallet_lb: int
    turnable: bool  # may be turned 90 degrees on the floor
    base_ok: bool  # may carry a unit on top of it
    top_ok: bool  # may ride on top of another unit
    available: int  # units on the dock

    @property
    def sqft(self) -> int:
        """Board area in one unit, sq ft (floor division, the same in all three languages)."""
        return self.sheets * self.length * self.width // 144

    @property
    def weight(self) -> int:
        return self.sqft * self.lb_per_msf // 1000 + self.pallet_lb


@dataclass(frozen=True)
class Column:
    base: int  # SKU index of the floor unit
    turned: bool  # floor unit turned 90 degrees
    top: int | None  # SKU index of the unit on top, or None for a single unit
    across: int  # width it takes across the trailer, in
    depth: int  # length it takes along the trailer, in
    height: int


@dataclass(frozen=True)
class Pattern:
    columns: tuple[int, ...]  # column indices, non-decreasing (a multiset)
    counts: tuple[int, ...]  # units of each SKU in one row
    across: int
    depth: int  # the row's length along the trailer: its deepest column
    sqft: int
    weight: int


def footprint(sku: Sku, turned: bool) -> tuple[int, int]:
    """(across, depth) of a unit in the trailer."""
    return (sku.length, sku.width) if turned else (sku.width, sku.length)


def fits_on(top: Sku, across: int, depth: int) -> bool:
    """True if the top unit sits inside the base's footprint, as-is or turned."""
    return (top.width <= across and top.length <= depth) or (
        top.turnable and top.length <= across and top.width <= depth
    )


def orientations(sku: Sku) -> list[bool]:
    """Turning a square unit changes nothing, so it has one orientation."""
    return [False, True] if sku.turnable and sku.length != sku.width else [False]


# [page:patterns]
def enumerate_columns(trailer: Trailer, skus: list[Sku]) -> list[Column]:
    """Every legal single unit or two-high stack, each orientation of the floor unit."""
    cols = []
    for b, base in enumerate(skus):
        for turned in orientations(base):
            across, depth = footprint(base, turned)
            if across > trailer.width or base.height > trailer.stack_limit:
                continue  # too wide or too tall on its own
            cols.append(Column(b, turned, None, across, depth, base.height))
            if not base.base_ok:
                continue  # nothing may ride on this unit
            for t, top in enumerate(skus):
                if (
                    top.top_ok  # the top unit may be stacked
                    and base.height + top.height <= trailer.stack_limit  # fits the door
                    and top.weight <= base.weight  # never heavier on top
                    and fits_on(top, across, depth)  # no overhang
                ):
                    cols.append(Column(b, turned, t, across, depth, base.height + top.height))
    return cols


def enumerate_patterns(trailer: Trailer, skus: list[Sku], cols: list[Column]):
    """Every multiset of columns that fits across the width, then drop dominated rows.

    Order across the width doesn't matter, so columns are chosen in non-decreasing
    index order: each multiset is generated once instead of once per arrangement.
    Weight and area add up, so one row can only dominate another when it carries
    exactly the same units in less depth: keep the shallowest row for each unit mix.
    """
    best: dict[tuple[int, ...], int] = {}  # unit mix -> index into patterns
    patterns: list[Pattern] = []
    stats = {"rows_multisets": 0, "rows_ordered": 0}

    def emit(chosen: list[int]) -> None:
        counts = [0] * len(skus)
        for i in chosen:
            counts[cols[i].base] += 1
            if cols[i].top is not None:
                counts[cols[i].top] += 1
        key = tuple(counts)
        p = Pattern(
            columns=tuple(chosen),
            counts=key,
            across=sum(cols[i].across for i in chosen),
            depth=max(cols[i].depth for i in chosen),
            sqft=sum(c * s.sqft for c, s in zip(key, skus)),
            weight=sum(c * s.weight for c, s in zip(key, skus)),
        )
        stats["rows_multisets"] += 1
        stats["rows_ordered"] += arrangements(chosen)
        if key not in best:
            best[key] = len(patterns)
            patterns.append(p)
        elif p.depth < patterns[best[key]].depth:
            patterns[best[key]] = p  # same units in less depth dominates

    def extend(start: int, width_left: int, chosen: list[int]) -> None:
        for i in range(start, len(cols)):
            if cols[i].across <= width_left:
                chosen.append(i)
                emit(chosen)
                extend(i, width_left - cols[i].across, chosen)
                chosen.pop()

    extend(0, trailer.width, [])
    stats["patterns"] = len(patterns)
    return patterns, stats
# [/page:patterns]


def arrangements(chosen: list[int]) -> int:
    """Left-to-right orders of one multiset: k! / (m1! m2! ...)."""
    n = factorial(len(chosen))
    for i in set(chosen):
        n //= factorial(chosen.count(i))
    return n


def column_census(trailer: Trailer, skus: list[Sku]) -> dict[str, int]:
    """Every (floor unit, orientation, top unit or none, orientation) combination, with the
    first rule that rejects it. Used only to explain the pruning on the page."""
    reasons = {
        "considered": 0,
        "not_turnable": 0,
        "same_as_other_orientation": 0,
        "too_wide": 0,
        "too_tall": 0,
        "stacking_not_allowed": 0,
        "heavier_on_top": 0,
        "overhang": 0,
        "legal": 0,
    }
    for base in skus:
        for turned in (False, True):
            for top_choice in [None] + [(t, tt) for t in skus for tt in (False, True)]:
                reasons["considered"] += 1
                across, depth = footprint(base, turned)
                if turned and not base.turnable:
                    reasons["not_turnable"] += 1
                elif turned and base.length == base.width:
                    reasons["same_as_other_orientation"] += 1
                elif across > trailer.width:
                    reasons["too_wide"] += 1
                elif top_choice is None:
                    if base.height > trailer.stack_limit:
                        reasons["too_tall"] += 1
                    else:
                        reasons["legal"] += 1
                else:
                    top, top_turned = top_choice
                    ta, td = footprint(top, top_turned)
                    as_is_fits = top.width <= across and top.length <= depth
                    if top_turned and not top.turnable:
                        reasons["not_turnable"] += 1
                    elif top_turned and (top.length == top.width or as_is_fits):
                        reasons["same_as_other_orientation"] += 1
                    elif base.height + top.height > trailer.stack_limit:
                        reasons["too_tall"] += 1
                    elif not (base.base_ok and top.top_ok):
                        reasons["stacking_not_allowed"] += 1
                    elif top.weight > base.weight:
                        reasons["heavier_on_top"] += 1
                    elif not (ta <= across and td <= depth):
                        reasons["overhang"] += 1
                    else:
                        reasons["legal"] += 1
    return reasons


# ---------------------------------------------------------------- the greedy baseline


def greedy(trailer: Trailer, skus: list[Sku], patterns: list[Pattern]) -> dict[int, int]:
    """Rank rows by square feet per inch of floor, then take the best row while it fits.

    This is what a careful planner does by hand: put the densest rows on first. It never
    looks ahead, so it can't trade a little floor for a lot of weight later.
    """
    order = sorted(range(len(patterns)), key=lambda i: (-Fraction(patterns[i].sqft, patterns[i].depth), i))
    use: dict[int, int] = {}
    length_left, weight_left = trailer.length, trailer.payload
    left = [s.available for s in skus]
    for i in order:
        p = patterns[i]
        while (
            p.depth <= length_left
            and p.weight <= weight_left
            and all(c <= l for c, l in zip(p.counts, left))
        ):
            use[i] = use.get(i, 0) + 1
            length_left -= p.depth
            weight_left -= p.weight
            left = [l - c for c, l in zip(p.counts, left)]
    return use


# ---------------------------------------------------------------- the integer program


WORK_LIMIT = 30.0  # CP-SAT deterministic work budget: solver work units, not seconds


@dataclass
class Solution:
    status: str
    sqft: int  # objective: square feet loaded
    bound: int  # the solver's proven upper bound on square feet
    use: dict[tuple[int, int], int]  # (pattern, zone) -> rows
    seconds: float


# [page:model]
def solve(trailer, skus, patterns, balanced=False, work_limit=WORK_LIMIT) -> Solution:
    """Maximize square feet: x[p][z] = how many rows of pattern p stand in zone z.

    Unbalanced, the floor is one zone. Balanced, it is split into equal zones, every row
    sits inside one zone, and no zone carries more than its allowed share of the weight.
    """
    zones = trailer.zones if balanced else 1
    zone_len = trailer.length // zones
    model = cp_model.CpModel()
    x = {}
    for p, pat in enumerate(patterns):
        most = zone_len // pat.depth  # rows of p that fit in one zone
        for s, c in enumerate(pat.counts):
            if c:
                most = min(most, skus[s].available // c)
        for z in range(zones):
            x[p, z] = model.new_int_var(0, most, f"x_{p}_{z}")
    keys = list(x)
    xs = [x[k] for k in keys]

    def total(coef):  # sum over every (pattern, zone) of coef(pattern) * rows
        return cp_model.LinearExpr.weighted_sum(xs, [coef(patterns[p]) for p, _ in keys])

    for z in range(zones):  # rows in each zone fit its floor length
        zk = [k for k in keys if k[1] == z]
        model.add(cp_model.LinearExpr.weighted_sum([x[k] for k in zk], [patterns[k[0]].depth for k in zk]) <= zone_len)
    model.add(total(lambda q: q.weight) <= trailer.payload)  # payload
    for s, sku in enumerate(skus):  # no more units than the dock holds
        model.add(total(lambda q: q.counts[s]) <= sku.available)
    if balanced:  # each zone carries at most its share of the load's weight
        for z in range(zones):
            zk = [k for k in keys if k[1] == z]
            zone_weight = cp_model.LinearExpr.weighted_sum([x[k] for k in zk], [patterns[k[0]].weight for k in zk])
            model.add(100 * zone_weight <= trailer.max_zone_share_pct * total(lambda q: q.weight))
    model.maximize(total(lambda q: q.sqft))

    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1  # one worker and a work budget: the same answer every run
    solver.parameters.max_deterministic_time = work_limit
    status = solver.solve(model)
# [/page:model]
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"no load found: {solver.status_name(status)}")
    use = {k: solver.value(v) for k, v in x.items() if solver.value(v)}
    return Solution(
        status=solver.status_name(status),
        sqft=round(solver.objective_value),
        bound=round(solver.best_objective_bound),
        use=use,
        seconds=solver.wall_time,
    )


# ---------------------------------------------------------------- layout and checks


@dataclass(frozen=True)
class Row:
    start: int  # distance of the row's front face from the trailer nose, in
    pattern: int


def layout(trailer: Trailer, patterns: list[Pattern], use: dict, zones: int = 1) -> list[Row]:
    """Place rows nose first. Each zone starts at its own front edge; inside a zone the rows
    go in pattern order. Any order inside a zone satisfies the model."""
    zone_len = trailer.length // zones
    rows = []
    for z in range(zones):
        pos = z * zone_len
        for p in sorted(p for (p, zz) in use if zz == z):
            for _ in range(use[p, z]):
                rows.append(Row(pos, p))
                pos += patterns[p].depth
    return rows


def centre_of_gravity(rows: list[Row], patterns: list[Pattern]) -> Fraction:
    """Weighted mean of row centres, in from the nose."""
    w = sum(patterns[r.pattern].weight for r in rows)
    m = sum(patterns[r.pattern].weight * Fraction(2 * r.start + patterns[r.pattern].depth, 2) for r in rows)
    return m / w


def cg_range(patterns: list[Pattern], picks: list[int]) -> tuple[Fraction, Fraction]:
    """Lowest and highest centre of gravity over every nose-first order of the same rows.

    Sorting rows by weight per inch of depth, heaviest first, minimizes the moment: this is
    Smith's rule from single-machine scheduling, with depth as processing time and weight
    as the job's weight. Reversing the order maximizes it.
    """
    def cg_of(order):
        pos, rows = 0, []
        for p in order:
            rows.append(Row(pos, p))
            pos += patterns[p].depth
        return centre_of_gravity(rows, patterns)

    by_density = sorted(picks, key=lambda p: (-Fraction(patterns[p].weight, patterns[p].depth), p))
    return cg_of(by_density), cg_of(list(reversed(by_density)))


def cg_range_zoned(trailer: Trailer, patterns: list[Pattern], use: dict, zones: int) -> tuple[Fraction, Fraction]:
    """Lowest and highest centre of gravity over every legal layout of a zoned plan: inside each
    zone, any order of its rows, pushed to the zone's front edge or to its back edge."""
    zone_len = trailer.length // zones
    lo = hi = Fraction(0)
    total = 0
    for z in range(zones):
        rows = [p for (p, zz), k in use.items() if zz == z for _ in range(k)]
        if not rows:
            continue
        slack = zone_len - sum(patterns[p].depth for p in rows)
        heavy_first = sorted(rows, key=lambda p: (-Fraction(patterns[p].weight, patterns[p].depth), p))
        for order, shift, acc in ((heavy_first, 0, "lo"), (heavy_first[::-1], slack, "hi")):
            pos = z * zone_len + shift
            m = Fraction(0)
            for p in order:
                m += patterns[p].weight * Fraction(2 * pos + patterns[p].depth, 2)
                pos += patterns[p].depth
            if acc == "lo":
                lo += m
            else:
                hi += m
        total += sum(patterns[p].weight for p in rows)
    return lo / total, hi / total


def check_load(trailer, skus, cols, patterns, rows, zones=1, max_share_pct=None) -> list[str]:
    """Re-check a placed load from the SKU data alone. Returns every violation found."""
    bad = []
    used = [0] * len(skus)
    weight = 0
    zone_len = trailer.length // zones
    zone_weight = [0] * zones
    spans = []
    for r in rows:
        pat = patterns[r.pattern]
        across = 0
        depth = 0
        row_weight = 0
        for ci in pat.columns:
            c = cols[ci]
            base = skus[c.base]
            if c.turned and not base.turnable:
                bad.append(f"row at {r.start}: {base.name} turned but not turnable")
            a, d = footprint(base, c.turned)
            across += a
            depth = max(depth, d)
            h = base.height
            used[c.base] += 1
            row_weight += base.weight
            if c.top is not None:
                top = skus[c.top]
                h += top.height
                used[c.top] += 1
                row_weight += top.weight
                if not base.base_ok:
                    bad.append(f"row at {r.start}: {base.name} may not carry a unit")
                if not top.top_ok:
                    bad.append(f"row at {r.start}: {top.name} may not ride on top")
                if top.weight > base.weight:
                    bad.append(f"row at {r.start}: {top.name} heavier than {base.name}")
                if not fits_on(top, a, d):
                    bad.append(f"row at {r.start}: {top.name} overhangs {base.name}")
            if h > trailer.stack_limit:
                bad.append(f"row at {r.start}: stack {h} in exceeds the door less clearance")
        if across > trailer.width:
            bad.append(f"row at {r.start}: {across} in exceeds width")
        if r.start < 0 or r.start + depth > trailer.length:
            bad.append(f"row at {r.start}: runs past the floor")
        z = r.start // zone_len if zones > 1 else 0
        if zones > 1 and (r.start + depth > (z + 1) * zone_len):
            bad.append(f"row at {r.start}: crosses a zone boundary")
        zone_weight[min(z, zones - 1)] += row_weight
        weight += row_weight
        spans.append((r.start, r.start + depth))
    spans.sort()
    for (a0, a1), (b0, _) in zip(spans, spans[1:]):
        if b0 < a1:
            bad.append(f"rows at {a0} and {b0} overlap")
    if weight > trailer.payload:
        bad.append(f"weight {weight} lb exceeds payload")
    for s, sku in enumerate(skus):
        if used[s] > sku.available:
            bad.append(f"{sku.name}: {used[s]} loaded, {sku.available} available")
    if max_share_pct is not None:
        for z, zw in enumerate(zone_weight):
            if 100 * zw > max_share_pct * weight:
                bad.append(f"zone {z}: {zw} of {weight} lb is over {max_share_pct}%")
    return bad


# ---------------------------------------------------------------- reading the example


def read_trailer(path: str | Path) -> Trailer:
    with open(path, newline="") as f:
        v = {row["key"]: int(row["value"]) for row in csv.DictReader(f)}
    return Trailer(
        v["length_in"], v["width_in"], v["door_height_in"], v["payload_lb"],
        v["zones"], v["max_zone_share_pct"], v["kingpin_in"], v["tandem_in"], v["clearance_in"],
    )


def read_skus(path: str | Path) -> list[Sku]:
    with open(path, newline="") as f:
        return [
            Sku(
                r["sku"], r["label"], int(r["length_in"]), int(r["width_in"]), int(r["height_in"]),
                int(r["sheets"]), int(r["lb_per_msf"]), int(r["pallet_lb"]),
                r["turnable"] == "1", r["base_ok"] == "1", r["top_ok"] == "1", int(r["available"]),
            )
            for r in csv.DictReader(f)
        ]


def totals(patterns: list[Pattern], use: dict) -> tuple[int, int, int]:
    """(sq ft, lb, floor inches) of a {pattern or (pattern, zone): rows} plan."""
    sq = lb = inch = 0
    for k, n in use.items():
        p = patterns[k[0] if isinstance(k, tuple) else k]
        sq += n * p.sqft
        lb += n * p.weight
        inch += n * p.depth
    return sq, lb, inch


def main(argv: list[str]) -> None:
    here = Path(__file__).resolve().parent.parent
    trailer = read_trailer(argv[1] if len(argv) > 1 else here / "example_trailer.csv")
    skus = read_skus(argv[2] if len(argv) > 2 else here / "example_inventory.csv")
    cols = enumerate_columns(trailer, skus)
    patterns, stats = enumerate_patterns(trailer, skus, cols)
    g = greedy(trailer, skus, patterns)
    best = solve(trailer, skus, patterns)
    bal = solve(trailer, skus, patterns, balanced=True)
    print(f"columns {len(cols)}")
    print(f"row multisets {stats['rows_multisets']}, ordered rows {stats['rows_ordered']}")
    print(f"patterns {len(patterns)}")
    print(f"greedy sqft {totals(patterns, g)[0]}")
    print(f"optimal sqft {best.sqft} ({best.status}, bound {best.bound})")
    print(f"balanced sqft {bal.sqft} ({bal.status}, bound {bal.bound})")


if __name__ == "__main__":
    main(sys.argv)
