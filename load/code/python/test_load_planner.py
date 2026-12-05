"""Tests for load_planner.py. Run from this folder:  python -m pytest -q"""

import dataclasses
import itertools
from pathlib import Path

import pytest

import load_planner as lp

HERE = Path(__file__).resolve().parent.parent
TRAILER = lp.read_trailer(HERE / "example_trailer.csv")
SKUS = lp.read_skus(HERE / "example_inventory.csv")
COLS = lp.enumerate_columns(TRAILER, SKUS)
PATTERNS, STATS = lp.enumerate_patterns(TRAILER, SKUS, COLS)


def as_zoned(use):
    return {(p, 0): n for p, n in use.items()}


def test_every_column_is_legal_and_matches_the_census():
    assert len(COLS) == lp.column_census(TRAILER, SKUS)["legal"]
    for c in COLS:
        base = SKUS[c.base]
        assert c.across <= TRAILER.width and c.height <= TRAILER.height
        if c.top is not None:
            top = SKUS[c.top]
            assert base.base_ok and top.top_ok and top.weight <= base.weight
            assert lp.fits_on(top, c.across, c.depth)


def test_patterns_fit_the_width_and_none_is_dominated():
    mixes = [p.counts for p in PATTERNS]
    assert len(mixes) == len(set(mixes))  # one row per unit mix
    for p in PATTERNS:
        assert p.across <= TRAILER.width
        assert p.depth == max(COLS[i].depth for i in p.columns)
        assert list(p.columns) == sorted(p.columns)


def test_enumeration_is_complete_against_brute_force():
    """Every ordered sequence of columns that fits the width, collapsed to its unit mix,
    must appear with exactly the shallowest depth any arrangement achieves."""
    widest = TRAILER.width // min(c.across for c in COLS)
    shallowest = {}
    ordered = 0
    for k in range(1, widest + 1):
        for seq in itertools.product(range(len(COLS)), repeat=k):
            if sum(COLS[i].across for i in seq) > TRAILER.width:
                continue
            ordered += 1
            counts = [0] * len(SKUS)
            for i in seq:
                counts[COLS[i].base] += 1
                if COLS[i].top is not None:
                    counts[COLS[i].top] += 1
            d = max(COLS[i].depth for i in seq)
            key = tuple(counts)
            shallowest[key] = min(d, shallowest.get(key, d))
    assert ordered == STATS["rows_ordered"]
    assert {p.counts: p.depth for p in PATTERNS} == shallowest


@pytest.mark.parametrize("payload", [30000, 36000, 44000])
def test_greedy_and_optimal_loads_are_legal_and_optimal_wins(payload):
    t = dataclasses.replace(TRAILER, payload=payload)
    g = lp.greedy(t, SKUS, PATTERNS)
    best = lp.solve(t, SKUS, PATTERNS, work_limit=10)
    for use in (as_zoned(g), best.use):
        rows = lp.layout(t, PATTERNS, use)
        assert lp.check_load(t, SKUS, COLS, PATTERNS, rows) == []
    assert best.sqft == lp.totals(PATTERNS, best.use)[0]
    assert best.sqft >= lp.totals(PATTERNS, g)[0]
    assert best.bound >= best.sqft


def test_balanced_load_keeps_every_zone_under_its_share():
    sol = lp.solve(TRAILER, SKUS, PATTERNS, balanced=True)
    rows = lp.layout(TRAILER, PATTERNS, sol.use, TRAILER.zones)
    assert lp.check_load(TRAILER, SKUS, COLS, PATTERNS, rows, TRAILER.zones, TRAILER.max_zone_share_pct) == []
    assert sol.sqft <= lp.solve(TRAILER, SKUS, PATTERNS).sqft  # a constraint can't add MSF


def test_the_checker_catches_bad_loads():
    deepest = max(range(len(PATTERNS)), key=lambda i: PATTERNS[i].depth)
    too_long = [lp.Row(i * PATTERNS[deepest].depth, deepest) for i in range(TRAILER.length // PATTERNS[deepest].depth + 1)]
    problems = lp.check_load(TRAILER, SKUS, COLS, PATTERNS, too_long)
    assert any("past the floor" in m for m in problems)
    heavy = dataclasses.replace(TRAILER, payload=1000)
    assert any("payload" in m for m in lp.check_load(heavy, SKUS, COLS, PATTERNS, too_long[:2]))
    overlap = [lp.Row(0, deepest), lp.Row(10, deepest)]
    assert any("overlap" in m for m in lp.check_load(TRAILER, SKUS, COLS, PATTERNS, overlap))
    scarce = [dataclasses.replace(s, available=0) for s in SKUS]
    assert any("available" in m for m in lp.check_load(TRAILER, scarce, COLS, PATTERNS, too_long[:1]))


def test_integer_program_matches_brute_force_on_a_small_trailer():
    t = lp.Trailer(length=100, width=100, height=108, payload=4000)
    skus = SKUS[:3]
    cols = lp.enumerate_columns(t, skus)
    pats, _ = lp.enumerate_patterns(t, skus, cols)
    best = 0
    bounds = [t.length // p.depth for p in pats]

    def search(i, length, weight, left, sqft):
        nonlocal best
        best = max(best, sqft)
        for j in range(i, len(pats)):
            p = pats[j]
            if p.depth <= length and p.weight <= weight and all(c <= l for c, l in zip(p.counts, left)):
                search(j, length - p.depth, weight - p.weight, [l - c for c, l in zip(p.counts, left)], sqft + p.sqft)

    assert max(bounds) >= 1
    search(0, t.length, t.payload, [s.available for s in skus], 0)
    assert lp.solve(t, skus, pats).sqft == best


def test_smiths_rule_gives_the_extreme_centres_of_gravity():
    picks = [p for (p, _), n in lp.solve(TRAILER, SKUS, PATTERNS).use.items() for _ in range(n)]
    sample = sorted(set(picks))[:3] * 2  # six rows, a few kinds
    lo, hi = lp.cg_range(PATTERNS, sample)
    seen = []
    for order in set(itertools.permutations(sample)):
        pos, rows = 0, []
        for p in order:
            rows.append(lp.Row(pos, p))
            pos += PATTERNS[p].depth
        seen.append(lp.centre_of_gravity(rows, PATTERNS))
    assert min(seen) == lo and max(seen) == hi


def problems_of(*columns, start=0, zones=1, share=None, rows=None):
    """Check hand-built columns as one row; the checker reads only the SKUs and each column's
    base, top and orientation, never the stored widths or heights."""
    cols = list(columns)
    pat = lp.Pattern(tuple(range(len(cols))), (0,) * len(SKUS), 0, 0, 0, 0)
    return " | ".join(lp.check_load(TRAILER, SKUS, cols, [pat], rows or [lp.Row(start, 0)], zones, share))


def col(base, top=None, turned=False):
    i = {s.name: k for k, s in enumerate(SKUS)}
    return lp.Column(i[base], turned, None if top is None else i[top], 0, 0, 0)


def test_the_checker_catches_each_kind_of_illegal_row():
    assert problems_of(col("A", "A"), col("A", "A")) == ""  # a legal row first
    assert "exceeds width" in problems_of(col("C", turned=True), col("C", turned=True))
    assert "door less clearance" in problems_of(col("C", "C"))
    assert "may not carry" in problems_of(col("H", "A"))
    assert "may not ride on top" in problems_of(col("A", "F"))
    assert "heavier than" in problems_of(col("A", "C"))
    assert "overhangs" in problems_of(col("G", "D"))
    assert "crosses a zone boundary" in problems_of(col("A", "A"), start=TRAILER.length // 2 - 10, zones=2)
    two_front = [lp.Row(0, 0), lp.Row(48, 0)]
    assert "over 52%" in problems_of(col("A", "A"), zones=2, share=52, rows=two_front)


def test_zoned_cg_range_contains_every_layout_it_claims():
    sol = lp.solve(TRAILER, SKUS, PATTERNS, balanced=True)
    lo, hi = lp.cg_range_zoned(TRAILER, PATTERNS, sol.use, TRAILER.zones)
    laid = lp.centre_of_gravity(lp.layout(TRAILER, PATTERNS, sol.use, TRAILER.zones), PATTERNS)
    assert lo <= laid <= hi
