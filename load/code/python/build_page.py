"""Write every number, table, figure and code excerpt in load/index.html from the code.

The page holds markers; this script fills them:
  <!--g:key-->value<!--/g-->           an inline value
  <!--gen:name-->...<!--/gen:name-->   a generated block (table, SVG, code)
It also writes load/results.json. Nothing on the page is typed by hand.

  python build_page.py           rewrite the page and results.json
  python build_page.py --check   exit 1 if either is out of date
"""

from __future__ import annotations

import dataclasses
import html
import json
import re
import sys
import textwrap
from fractions import Fraction
from pathlib import Path

import load_planner as lp

HERE = Path(__file__).resolve().parent
CODE = HERE.parent
LOAD = CODE.parent
PAGE = LOAD / "index.html"
RESULTS = LOAD / "results.json"

INK, LINE, MUTED = "#2b2013", "#6a573f", "#5f5038"
COLOR = {
    "A": "#d9b48a", "B": "#a7b59a", "C": "#c98f63", "D": "#e4cfa3",
    "E": "#9fb8b5", "F": "#b7a58f", "G": "#d6a36b", "H": "#d2a6a0",
}
SENSITIVITY_PAYLOADS = [30000, 34000, 36000, 40000, 44000]
BALANCE_RULES = [(2, 55), (2, 52), (2, 50), (3, 36)]
WORK = 10.0  # CP-SAT deterministic work budget for the side tables


def n(x) -> str:
    return f"{x:,}"


def msf(sqft: int) -> str:
    return f"{sqft / 1000:,.1f}"


def pct(a, b, digits=1) -> str:
    return f"{100 * a / b:.{digits}f}%"


def esc(s: str) -> str:
    return html.escape(s, quote=False)


# ---------------------------------------------------------------- compute


def compute():
    t = lp.read_trailer(CODE / "example_trailer.csv")
    skus = lp.read_skus(CODE / "example_inventory.csv")
    cols = lp.enumerate_columns(t, skus)
    pats, stats = lp.enumerate_patterns(t, skus, cols)
    census = lp.column_census(t, skus)
    assert census["legal"] == len(cols)

    g = lp.greedy(t, skus, pats)
    g_use = {(p, 0): k for p, k in g.items()}
    opt = lp.solve(t, skus, pats)
    bal = lp.solve(t, skus, pats, balanced=True)
    plans = {
        "greedy": (g_use, 1, None, None),
        "optimal": (opt.use, 1, None, opt),
        "balanced": (bal.use, t.zones, t.max_zone_share_pct, bal),
    }
    out = {}
    for name, (use, zones, share, sol) in plans.items():
        rows = lp.layout(t, pats, use, zones)
        problems = lp.check_load(t, skus, cols, pats, rows, zones, share)
        assert problems == [], (name, problems)
        sq, lb, inch = lp.totals(pats, use)
        units = sum(k * sum(pats[p].counts) for (p, _), k in use.items())
        used = [sum(k * pats[p].counts[s] for (p, _), k in use.items()) for s in range(len(skus))]
        out[name] = {
            "use": use, "rows": rows, "zones": zones, "sqft": sq, "lb": lb, "floor": inch,
            "units": units, "row_count": sum(use.values()), "used_by_sku": used,
            "status": sol.status if sol else None, "bound": sol.bound if sol else None,
        }
    assert out["optimal"]["sqft"] >= out["greedy"]["sqft"]

    sens = []
    for pay in SENSITIVITY_PAYLOADS:
        tt = dataclasses.replace(t, payload=pay)
        s = lp.solve(tt, skus, pats, work_limit=WORK)
        gg = lp.greedy(tt, skus, pats)
        sens.append({
            "payload": pay, "sqft": s.sqft, "bound": s.bound, "status": s.status,
            "lb": lp.totals(pats, s.use)[1], "greedy_sqft": lp.totals(pats, gg)[0],
        })

    balance = [{"zones": 1, "share": None, "sqft": opt.sqft, "bound": opt.bound, "status": opt.status}]
    for zones, share in BALANCE_RULES:
        tt = dataclasses.replace(t, zones=zones, max_zone_share_pct=share)
        s = lp.solve(tt, skus, pats, balanced=True, work_limit=WORK)
        rows = lp.layout(tt, pats, s.use, zones)
        assert lp.check_load(tt, skus, cols, pats, rows, zones, share) == []
        balance.append({"zones": zones, "share": share, "sqft": s.sqft, "bound": s.bound, "status": s.status})

    picks = [p for (p, _), k in opt.use.items() for _ in range(k)]
    cg_lo, cg_hi = lp.cg_range(pats, picks)
    bal_rows = out["balanced"]["rows"]
    zone_len = t.length // t.zones
    zone_lb = [0] * t.zones
    for r in bal_rows:
        zone_lb[r.start // zone_len] += pats[r.pattern].weight
    cg_bal = lp.centre_of_gravity(bal_rows, pats)
    return t, skus, cols, pats, stats, census, out, sens, balance, (cg_lo, cg_hi, cg_bal, zone_lb)


def tandem_share(t, cg: Fraction) -> Fraction:
    """Lever rule: the share of the load's weight carried by the trailer tandem."""
    return (cg - t.kingpin) / (t.tandem - t.kingpin)


# ---------------------------------------------------------------- describing patterns


def column_text(c: lp.Column, skus) -> str:
    base = skus[c.base].name + (" (turned)" if c.turned else "")
    return f"{skus[c.top].name} on {base}" if c.top is not None else base


def pattern_text(p: lp.Pattern, cols, skus) -> str:
    parts = [column_text(cols[i], skus) for i in p.columns]
    out, i = [], 0
    while i < len(parts):
        j = i
        while j < len(parts) and parts[j] == parts[i]:
            j += 1
        out.append(parts[i] + (f" ×{j - i}" if j - i > 1 else ""))
        i = j
    return " · ".join(out)


def plan_patterns(use) -> list[tuple[int, int]]:
    """[(pattern, rows)] merged over zones, in pattern order."""
    merged = {}
    for (p, _), k in use.items():
        merged[p] = merged.get(p, 0) + k
    return sorted(merged.items())


# ---------------------------------------------------------------- tables


def table(head: list[str], rows: list[list[str]], numeric: set[int] = frozenset()) -> str:
    th = "".join(f"<th{' class=\"num\"' if i in numeric else ''}>{h}</th>" for i, h in enumerate(head))
    body = "".join(
        "<tr>" + "".join(f"<td{' class=\"num\"' if i in numeric else ''}>{c}</td>" for i, c in enumerate(r)) + "</tr>"
        for r in rows
    )
    return f'<div class="tbl"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def trailer_table(t) -> str:
    rows = [
        ["Inside length", "<i>L</i>", f"{n(t.length)} in", "Rows stand front to back; their depths must add up to no more than this"],
        ["Usable width", "<i>W</i>", f"{t.width} in", "The narrower of the inside width and the door opening; a row's columns must fit across it"],
        ["Door height", "<i>H</i>", f"{t.height} in", "A unit, or a two-high stack, must pass the door"],
        ["Payload limit", "<i>P</i>", f"{n(t.payload)} lb", "The load's total weight"],
        ["Balance zones", "<i>Z</i>", f"{t.zones}", "Extension only: the floor is split into equal zones"],
        ["Zone share cap", "<i>s</i>", f"{t.max_zone_share_pct}%", "Extension only: no zone may carry more than this share of the weight"],
        ["Kingpin, tandem", "", f"{t.kingpin} in, {t.tandem} in from the nose", "Axle illustration only"],
    ]
    return table(["Parameter", "Symbol", "Example value (assumed)", "What it limits"], rows)


def sku_table(skus) -> str:
    yes = lambda b: "yes" if b else "no"
    rows = [
        [f"<b>{s.name}</b>", esc(s.label), f"{s.length} × {s.width}", str(s.height), n(s.sheets),
         msf(s.sqft), n(s.weight), yes(s.turnable), yes(s.base_ok), yes(s.top_ok), str(s.available)]
        for s in skus
    ]
    return table(
        ["SKU", "Synthetic description", "Footprint, in (along × across)", "Height, in", "Sheets",
         "MSF per unit", "lb per unit", "May turn", "May carry a unit", "May ride on top", "On dock"],
        rows, numeric={3, 4, 5, 6, 10},
    )


def census_table(census, stats) -> str:
    labels = [
        ("not_turnable", "…the unit may not be turned"),
        ("same_as_other_orientation", "…the same as another orientation (a square unit turned, or a top that fits either way)"),
        ("too_wide", "…too wide for the trailer"),
        ("too_tall", "…too tall for the door"),
        ("stacking_not_allowed", "…a unit's flags forbid the stack"),
        ("heavier_on_top", "…the top unit is heavier than the base"),
        ("overhang", "…the top unit overhangs the base"),
    ]
    rows = [["Column choices: each floor unit, each orientation, with nothing on top or with each unit in each orientation", n(census["considered"])]]
    rows += [[label, "−" + n(census[k])] for k, label in labels if census[k]]
    rows += [
        ["<b>Legal columns</b>", f"<b>{n(census['legal'])}</b>"],
        ["Rows of columns that fit the width, counting every left-to-right order", n(stats["rows_ordered"])],
        ["The same rows as sets, order across the width ignored", n(stats["rows_multisets"])],
        ["<b>Row patterns kept</b>: one per mix of units, the shallowest", f"<b>{n(stats['patterns'])}</b>"],
    ]
    return table(["Stage", "Count"], rows, numeric={1})


def status_text(sqft, bound, status) -> str:
    if status == "OPTIMAL":
        return "Proven optimal"
    return f"Best found; proven bound {msf(bound)} MSF ({pct(bound - sqft, bound, 2)} above it)"


def results_table(t, out) -> str:
    names = [("greedy", "Greedy: densest row first"), ("optimal", "Integer program"),
             ("balanced", f"Integer program with balance ({t.zones} zones, each ≤ {t.max_zone_share_pct}%)")]
    rows = []
    for key, label in names:
        r = out[key]
        rows.append([
            label, f"<b>{msf(r['sqft'])}</b>", n(r["sqft"]), str(r["units"]), str(r["row_count"]),
            f"{r['floor']} of {t.length}", f"{n(r['lb'])} of {n(t.payload)}",
            status_text(r["sqft"], r["bound"], r["status"]) if r["status"] else "No proof: a heuristic",
        ])
    return table(["Plan", "MSF", "sq ft", "Units", "Rows", "Floor used, in", "Weight, lb", "Solver"],
                 rows, numeric={1, 2, 3, 4})


def patterns_table(out, cols, pats, skus) -> str:
    rows = []
    for key, label in (("optimal", "Integer program"), ("greedy", "Greedy"), ("balanced", "With balance")):
        for p, k in plan_patterns(out[key]["use"]):
            P = pats[p]
            rows.append([label, str(p), pattern_text(P, cols, skus), str(k), str(P.depth),
                         str(sum(P.counts)), msf(P.sqft), n(P.weight)])
    return table(["Plan", "Pattern", "Columns, left to right from the door (top on base)", "Rows",
                  "Depth, in", "Units per row", "MSF per row", "lb per row"], rows, numeric={1, 3, 4, 5, 6, 7})


def units_table(skus, out) -> str:
    rows = [[f"<b>{s.name}</b>", esc(s.label), msf(s.sqft), str(s.available),
             str(out["greedy"]["used_by_sku"][i]), str(out["optimal"]["used_by_sku"][i]),
             str(out["balanced"]["used_by_sku"][i])] for i, s in enumerate(skus)]
    return table(["SKU", "Synthetic description", "MSF per unit", "On dock", "Greedy", "Integer program", "With balance"],
                 rows, numeric={2, 3, 4, 5, 6})


def sensitivity_table(sens) -> str:
    rows = []
    for s in sens:
        rows.append([f"{n(s['payload'])} lb", msf(s["sqft"]), n(s["lb"]),
                     status_text(s["sqft"], s["bound"], s["status"]), msf(s["greedy_sqft"]),
                     "+" + pct(s["sqft"] - s["greedy_sqft"], s["greedy_sqft"])])
    return table(["Payload limit", "Integer program, MSF", "Weight loaded, lb", "Solver", "Greedy, MSF", "Gain"],
                 rows, numeric={1, 2, 4, 5})


def balance_table(balance) -> str:
    base = balance[0]["sqft"]
    rows = []
    for b in balance:
        rule = "No balance rule" if b["share"] is None else (
            f"{b['zones']} equal zones, each ≤ {b['share']}% of the weight")
        cost = base - b["sqft"]
        rows.append([rule, msf(b["sqft"]), "none" if cost == 0 else f"−{msf(cost)} MSF ({pct(cost, base)})",
                     status_text(b["sqft"], b["bound"], b["status"])])
    return table(["Rule", "MSF", "Cost of the rule", "Solver"], rows, numeric={1})


# ---------------------------------------------------------------- figures


def svg_patterns(groups, t, skus, cols, pats) -> str:
    s = 1.15
    pw, ph = t.width * s, t.height * s
    gap, left = 26, 6
    per_row = max(len(g) for _, g in groups)
    width = left * 2 + per_row * pw + (per_row - 1) * gap
    row_h = 22 + ph + 44
    height = len(groups) * row_h + 22
    out = [f'<svg viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-labelledby="figpt">'
           '<title id="figpt">Row patterns chosen by the integer program and by the greedy rule, '
           'seen from the trailer door, drawn to scale</title>'
           f'<g font-family="IBM Plex Mono, monospace" font-size="11" fill="{MUTED}">']
    for gi, (title, items) in enumerate(groups):
        y0 = gi * row_h
        out.append(f'<text x="{left}" y="{y0 + 13}" font-weight="500" fill="{INK}">{esc(title)}</text>')
        for k, (p, rows) in enumerate(items):
            x0 = left + k * (pw + gap)
            top_y = y0 + 22
            floor = top_y + ph
            out.append(f'<rect x="{x0:.1f}" y="{top_y:.1f}" width="{pw:.1f}" height="{ph:.1f}" fill="none" '
                       f'stroke="{LINE}" stroke-dasharray="3 3"/>')
            x = x0
            for ci in pats[p].columns:
                c = cols[ci]
                cw = c.across * s
                base = skus[c.base]
                bh = base.height * s
                out.append(_unit(x, floor - bh, cw, bh, base.name + ("↻" if c.turned else "")))
                if c.top is not None:
                    top = skus[c.top]
                    th = top.height * s
                    ta = lp.footprint(top, not (top.width <= c.across and top.length <= c.depth))[0]
                    out.append(_unit(x, floor - bh - th, ta * s, th, top.name))
                x += cw
            out.append(f'<path d="M{x0:.1f} {floor:.1f} h{pw:.1f}" stroke="{INK}" stroke-width="1.5"/>')
            out.append(f'<text x="{x0:.1f}" y="{floor + 15:.1f}" fill="{INK}">Pattern {p} ×{rows}</text>')
            out.append(f'<text x="{x0:.1f}" y="{floor + 29:.1f}">{pats[p].depth} in · {msf(pats[p].sqft)} MSF</text>')
    out.append(f'<text x="{left}" y="{height - 6:.0f}" font-size="9.5">FIG. 01 · ROWS FROM THE DOOR · '
               f'TO SCALE · FROM THE CODE</text>')
    out.append("</g></svg>")
    return "".join(out)


def _unit(x, y, w, h, label) -> str:
    fill = COLOR.get(label[0], "#ddd")
    return (f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{fill}" stroke="{LINE}"/>'
            f'<text x="{x + w / 2:.1f}" y="{y + h / 2 + 4:.1f}" text-anchor="middle" fill="{INK}">{label}</text>')


def svg_plan(strips, t, skus, cols, pats) -> str:
    sx = 540 / t.length
    left, width = 10, 590
    strip_h = t.width * sx
    block = 20 + strip_h + 34
    height = len(strips) * block + 46
    out = [f'<svg viewBox="0 0 {width} {height:.0f}" role="img" aria-labelledby="figpl">'
           '<title id="figpl">Plan view of the trailer floor for the greedy plan, the integer program and the '
           'balanced integer program, with the nose on the left and the door on the right</title>'
           f'<g font-family="IBM Plex Mono, monospace" font-size="12.5" fill="{MUTED}">']
    for si, (title, plan) in enumerate(strips):
        y0 = si * block
        sy = y0 + 20
        out.append(f'<text x="{left}" y="{y0 + 12}" font-weight="500" fill="{INK}">{esc(title)}</text>')
        out.append(f'<rect x="{left}" y="{sy:.1f}" width="{t.length * sx:.1f}" height="{strip_h:.1f}" '
                   f'fill="#e9dfcc" stroke="{INK}"/>')
        for r in plan["rows"]:
            P = pats[r.pattern]
            yy = sy
            for ci in P.columns:
                c = cols[ci]
                x = left + r.start * sx
                out.append(f'<rect x="{x:.1f}" y="{yy:.1f}" width="{c.depth * sx:.1f}" height="{c.across * sx:.1f}" '
                           f'fill="{COLOR[skus[c.base].name]}" stroke="{LINE}" stroke-width=".8"/>')
                if c.top is not None:
                    top = skus[c.top]
                    turned = not (top.width <= c.across and top.length <= c.depth)
                    ta, td = lp.footprint(top, turned)
                    out.append(f'<rect x="{x + 2:.1f}" y="{yy + 2:.1f}" width="{td * sx - 4:.1f}" '
                               f'height="{ta * sx - 4:.1f}" fill="{COLOR[top.name]}" stroke="{LINE}" stroke-width=".6"/>')
                yy += c.across * sx
            out.append(f'<text x="{left + (r.start + P.depth / 2) * sx:.1f}" y="{sy + strip_h + 15:.1f}" '
                       f'text-anchor="middle" font-size="11">{r.pattern}</text>')
        if plan["zones"] > 1:
            for z in range(1, plan["zones"]):
                zx = left + z * (t.length // plan["zones"]) * sx
                out.append(f'<path d="M{zx:.1f} {sy - 4:.1f} V{sy + strip_h + 4:.1f}" stroke="{INK}" '
                           'stroke-width="1.5" stroke-dasharray="4 3"/>')
        empty = t.length - max(r.start + pats[r.pattern].depth for r in plan["rows"])
        if empty > 0:
            out.append(f'<text x="{left + t.length * sx + 4:.1f}" y="{sy + strip_h / 2 + 4:.1f}" font-size="11">'
                       f'{empty} in</text>')
    ly = len(strips) * block + 4
    out.append(f'<text x="{left}" y="{ly + 10:.0f}">NOSE ←</text>'
               f'<text x="{left + t.length * sx:.1f}" y="{ly + 10:.0f}" text-anchor="end">→ DOOR</text>')
    for k, s in enumerate(skus):
        x = left + 78 + k * 52
        out.append(f'<rect x="{x}" y="{ly + 1}" width="12" height="12" fill="{COLOR[s.name]}" stroke="{LINE}"/>'
                   f'<text x="{x + 16}" y="{ly + 11}">{s.name}</text>')
    out.append(f'<text x="{left}" y="{height - 6:.0f}" font-size="10.5">FIG. 02 · THE FLOOR FROM ABOVE · '
               f'DASHED: ZONE BOUNDARY · FROM THE CODE</text>')
    out.append("</g></svg>")
    return "".join(out)


# ---------------------------------------------------------------- code excerpts


def excerpt(path: Path, name: str) -> str:
    text = path.read_text()
    m = re.search(rf"^[^\n]*\[page:{name}\][^\n]*\n(.*?)^[^\n]*\[/page:{name}\]", text, re.S | re.M)
    assert m and m.group(1).strip(), (path, name)
    return esc(textwrap.dedent(m.group(1)).rstrip())


def code_tabs() -> str:
    langs = [
        ("python", "Python", CODE / "python/load_planner.py",
         'Full file: <a href="code/python/load_planner.py">load_planner.py</a> · tests: '
         '<a href="code/python/test_load_planner.py">test_load_planner.py</a> · '
         'Run and tested with OR-Tools 9.15.6755.'),
        ("java", "Java", CODE / "java/LoadPlanner.java",
         'Full file: <a href="code/java/LoadPlanner.java">LoadPlanner.java</a> · '
         '<b>Not compiled against OR-Tools.</b> Maven Central was unreachable when this was written. The '
         'enumeration and greedy parts were compiled against stand-in classes and print the same figures as '
         'Python; the solve has not been run.'),
        ("csharp", "C#", CODE / "csharp/LoadPlanner.cs",
         'Full file: <a href="code/csharp/LoadPlanner.cs">LoadPlanner.cs</a> · '
         '<a href="code/csharp/LoadPlanner.csproj">LoadPlanner.csproj</a> · <b>Never compiled or run.</b> No .NET '
         'SDK was available and NuGet was unreachable; read it as a translation.'),
    ]
    tabs = "".join(
        f'<button type="button" role="tab" id="tab-{k}" aria-controls="panel-{k}" '
        f'aria-selected="{str(i == 0).lower()}">{label}</button>'
        for i, (k, label, _, _) in enumerate(langs)
    )
    panels = "".join(
        f'<div class="tabpanel" role="tabpanel" id="panel-{k}" aria-labelledby="tab-{k}">'
        f'<h3 class="tabhead">{label}</h3><p class="note">{note}</p>'
        f'<p class="meta">Columns and row patterns</p><pre><code>{excerpt(path, "patterns")}</code></pre>'
        f'<p class="meta">The integer program</p><pre><code>{excerpt(path, "model")}</code></pre></div>'
        for k, label, path, note in langs
    )
    return f'<div class="tabs"><div class="tablist" role="tablist" aria-label="Language">{tabs}</div>{panels}</div>'


# ---------------------------------------------------------------- assemble


def build():
    t, skus, cols, pats, stats, census, out, sens, balance, (cg_lo, cg_hi, cg_bal, zone_lb) = compute()
    O, G, B = out["optimal"], out["greedy"], out["balanced"]

    greedy_order = []
    for p, k in sorted(G["use"].items(), key=lambda kv: (-Fraction(pats[kv[0][0]].sqft, pats[kv[0][0]].depth), kv[0][0])):
        greedy_order.append(p[0])
    first = pats[greedy_order[0]]
    exhausted = lambda plan: ", ".join(s.name for i, s in enumerate(skus) if plan["used_by_sku"][i] == s.available)
    bal_total = sum(zone_lb)
    tight = next(s for s in sens if s["status"] != "OPTIMAL")
    loose = next(b for b in balance if b["share"] == 55 and b["zones"] == 2)
    exact = next(b for b in balance if b["share"] == 50 and b["zones"] == 2)

    # The prose makes these claims about the example; fail the build if the data stops supporting them.
    idx = {s.name: i for i, s in enumerate(skus)}
    second = pats[greedy_order[1]]
    assert all(c == 0 or s == idx["E"] for s, c in enumerate(first.counts)), "greedy's first row is all E"
    assert pattern_text(second, cols, skus) == "D on D ×2", "greedy's second row stacks D on D"
    assert max(skus, key=lambda s: s.sqft).name == "C", "C carries the most board"
    best_top_for_c = max((c for c in cols if c.base == idx["C"] and c.top is not None), key=lambda c: skus[c.top].sqft)
    assert skus[best_top_for_c.top].name == "D", "D is the biggest top a C can carry"
    assert G["used_by_sku"][idx["D"]] == skus[idx["D"]].available and G["used_by_sku"][idx["C"]] == 0
    assert O["used_by_sku"][idx["C"]] == skus[idx["C"]].available
    assert O["units"] == G["units"] and O["row_count"] == G["row_count"]
    assert O["lb"] < t.payload, "weight does not bind at the example payload"
    assert loose["sqft"] == O["sqft"] and B["sqft"] < O["sqft"] and exact["status"] != "OPTIMAL"

    V = {
        "n_skus": str(len(skus)), "n_dock": str(sum(s.available for s in skus)),
        "n_considered": n(census["considered"]), "n_columns": str(len(cols)),
        "n_ordered": n(stats["rows_ordered"]), "n_multisets": n(stats["rows_multisets"]),
        "n_patterns": n(stats["patterns"]),
        "L": n(t.length), "W": str(t.width), "H": str(t.height), "P": n(t.payload),
        "opt_msf": msf(O["sqft"]), "greedy_msf": msf(G["sqft"]), "bal_msf": msf(B["sqft"]),
        "gain_msf": msf(O["sqft"] - G["sqft"]), "gain_pct": pct(O["sqft"] - G["sqft"], G["sqft"]),
        "opt_floor": str(O["floor"]), "greedy_floor": str(G["floor"]),
        "opt_empty": str(t.length - O["floor"]), "greedy_empty": str(t.length - G["floor"]),
        "opt_lb": n(O["lb"]), "greedy_lb": n(G["lb"]), "opt_lb_pct": pct(O["lb"], t.payload, 0),
        "opt_units": str(O["units"]), "greedy_units": str(G["units"]),
        "opt_rows": str(O["row_count"]), "greedy_rows": str(G["row_count"]),
        "opt_exhausted": exhausted(O), "greedy_exhausted": exhausted(G),
        "first_pattern": str(greedy_order[0]), "first_text": pattern_text(first, cols, skus),
        "first_density": f"{first.sqft / first.depth:,.0f}",
        "opt_patterns_used": str(len(plan_patterns(O["use"]))),
        "tight_payload": n(tight["payload"]), "tight_gap": pct(tight["bound"] - tight["sqft"], tight["bound"], 2),
        "cg_lo": f"{float(cg_lo):.0f}", "cg_hi": f"{float(cg_hi):.0f}",
        "cg_lo_pct": pct(cg_lo, t.length, 0), "cg_hi_pct": pct(cg_hi, t.length, 0),
        "tandem_lo": pct(tandem_share(t, cg_lo), 1, 0), "tandem_hi": pct(tandem_share(t, cg_hi), 1, 0),
        "kingpin": str(t.kingpin), "tandem": str(t.tandem),
        "zones": str(t.zones), "share": f"{t.max_zone_share_pct}%",
        "bal_front": pct(zone_lb[0], bal_total), "bal_rear": pct(zone_lb[-1], bal_total),
        "bal_cg": f"{float(cg_bal):.0f}", "bal_cg_pct": pct(cg_bal, t.length, 0),
        "bal_tandem": pct(tandem_share(t, cg_bal), 1, 0), "bal_cost": msf(O["sqft"] - B["sqft"]),
        "bal_cost_pct": pct(O["sqft"] - B["sqft"], O["sqft"]),
        "exact_gap": pct(exact["bound"] - exact["sqft"], exact["bound"], 1),
        "C_avail": str(skus[idx["C"]].available), "D_avail": str(skus[idx["D"]].available),
        "C_msf": msf(skus[idx["C"]].sqft),
        "n_constraints": str(2 + len(skus)),
    }
    blocks = {
        "trailer": trailer_table(t),
        "skus": sku_table(skus),
        "census": census_table(census, stats),
        "fig_patterns": svg_patterns(
            [("INTEGER PROGRAM", plan_patterns(O["use"])), ("GREEDY", plan_patterns(G["use"]))], t, skus, cols, pats),
        "results": results_table(t, out),
        "chosen": patterns_table(out, cols, pats, skus),
        "units": units_table(skus, out),
        "fig_plan": svg_plan(
            [(f"GREEDY · {msf(G['sqft'])} MSF", G), (f"INTEGER PROGRAM · {msf(O['sqft'])} MSF", O),
             (f"WITH BALANCE · {msf(B['sqft'])} MSF", B)], t, skus, cols, pats),
        "sensitivity": sensitivity_table(sens),
        "balance": balance_table(balance),
        "code": code_tabs(),
    }
    results = {
        "note": "Synthetic example. Written by load/code/python/build_page.py; do not edit by hand.",
        "trailer": dataclasses.asdict(t),
        "skus": [{**dataclasses.asdict(s), "sqft": s.sqft, "weight": s.weight} for s in skus],
        "census": census, "enumeration": stats,
        "plans": {
            k: {"sqft": v["sqft"], "lb": v["lb"], "floor_in": v["floor"], "units": v["units"],
                "status": v["status"], "bound": v["bound"],
                "rows": [{"start_in": r.start, "pattern": r.pattern} for r in v["rows"]]}
            for k, v in out.items()
        },
        "patterns_used": {
            str(p): {"text": pattern_text(pats[p], cols, skus), "depth": pats[p].depth,
                     "sqft": pats[p].sqft, "weight": pats[p].weight, "counts": list(pats[p].counts)}
            for p in sorted({r.pattern for v in out.values() for r in v["rows"]})
        },
        "payload_sensitivity": sens,
        "balance_rules": balance,
        "values": V,
    }
    return V, blocks, results


def render(page: str, V: dict, blocks: dict) -> str:
    missing = []

    def inline(m):
        k = m.group(1)
        if k not in V:
            missing.append(k)
            return m.group(0)
        return f"<!--g:{k}-->{V[k]}<!--/g-->"

    def block(m):
        k = m.group(1)
        if k not in blocks:
            missing.append(k)
            return m.group(0)
        return f"<!--gen:{k}-->{blocks[k]}<!--/gen:{k}-->"

    page = re.sub(r"<!--g:(\w+)-->.*?<!--/g-->", inline, page, flags=re.S)
    page = re.sub(r"<!--gen:(\w+)-->.*?<!--/gen:\1-->", block, page, flags=re.S)
    if missing:
        raise SystemExit(f"unknown markers: {sorted(set(missing))}")
    return page


def main(argv):
    V, blocks, results = build()
    page = PAGE.read_text()
    new_page = render(page, V, blocks)
    new_results = json.dumps(results, indent=1, default=str) + "\n"
    if "--check" in argv:
        stale = [p.name for p, new in ((PAGE, new_page), (RESULTS, new_results))
                 if not p.exists() or p.read_text() != new]
        if stale:
            raise SystemExit(f"out of date: {', '.join(stale)}; run python build_page.py")
        print("page and results are up to date")
        return
    PAGE.write_text(new_page)
    RESULTS.write_text(new_results)
    print(f"wrote {PAGE.relative_to(LOAD.parent)} and {RESULTS.relative_to(LOAD.parent)}")


if __name__ == "__main__":
    main(sys.argv)
