"""Write every computed figure, table, chart and code excerpt in load/index.html from the code.

The page holds markers; this script fills them:
  <!--g:key-->value<!--/g-->           an inline value
  <!--gen:name-->...<!--/gen:name-->   a generated block (table, SVG, code)
It also writes load/results.json, and asserts the claims the prose makes about the example,
so a change to the data that breaks the story fails the build instead of shipping.

  python build_page.py           rewrite the page and results.json (about three minutes)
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
CLEARANCES = [0, 1, 2, 4]
SENSITIVITY_PAYLOADS = [30000, 34000, 44000]
BALANCE_RULES = [(2, 100), (2, 55), (2, 52), (2, 50), (3, 36)]  # (zones, cap %); 100% = no cap
PLAN_LABEL = {"greedy": "Greedy", "optimal": "Optimized", "balanced": "Optimized with balance"}


def n(x) -> str:
    return f"{x:,}"


def msf(sqft: int) -> str:
    return f"{sqft / 1000:,.1f}"


def pct(a, b, digits=1) -> str:
    return f"{100 * a / b:.{digits}f}%"


def esc(s: str) -> str:
    return html.escape(s, quote=False)


def gap(found: int, bound: int) -> str:
    """How far the load found sits below the solver's proven bound, as a share of the bound."""
    return pct(bound - found, bound, 2)


def status_text(sqft, bound, status) -> str:
    if status == "OPTIMAL":
        return "Proven best"
    return f"Not proven: {gap(sqft, bound)} below the bound of {msf(bound)} MSF"


# ---------------------------------------------------------------- compute


def plan_summary(t, skus, cols, pats, use, zones, share, sol):
    rows = lp.layout(t, pats, use, zones)
    problems = lp.check_load(t, skus, cols, pats, rows, zones, share)
    assert problems == [], problems
    sq, lb, inch = lp.totals(pats, use)
    return {
        "use": use, "rows": rows, "zones": zones, "sqft": sq, "lb": lb, "floor": inch,
        "units": sum(k * sum(pats[p].counts) for (p, _), k in use.items()), "row_count": sum(use.values()),
        "used_by_sku": [sum(k * pats[p].counts[s] for (p, _), k in use.items()) for s in range(len(skus))],
        "tallest": max(cols[c].height for (p, _) in use for c in pats[p].columns),
        "status": sol.status if sol else None, "bound": sol.bound if sol else None,
    }


def compute():
    t = lp.read_trailer(CODE / "example_trailer.csv")
    skus = lp.read_skus(CODE / "example_inventory.csv")
    cols = lp.enumerate_columns(t, skus)
    pats, stats = lp.enumerate_patterns(t, skus, cols)
    census = lp.column_census(t, skus)
    assert census["legal"] == len(cols)

    g = lp.greedy(t, skus, pats)
    opt = lp.solve(t, skus, pats)
    bal = lp.solve(t, skus, pats, balanced=True)
    out = {
        "greedy": plan_summary(t, skus, cols, pats, {(p, 0): k for p, k in g.items()}, 1, None, None),
        "optimal": plan_summary(t, skus, cols, pats, opt.use, 1, None, opt),
        "balanced": plan_summary(t, skus, cols, pats, bal.use, t.zones, t.max_zone_share_pct, bal),
    }
    assert out["optimal"]["sqft"] >= out["greedy"]["sqft"]

    clear = []
    for c in CLEARANCES:
        tt = dataclasses.replace(t, clearance=c)
        cc = lp.enumerate_columns(tt, skus)
        pp, _ = lp.enumerate_patterns(tt, skus, cc)
        s = lp.solve(tt, skus, pp)
        sm = plan_summary(tt, skus, cc, pp, s.use, 1, None, s)
        clear.append({"clearance": c, "patterns": len(pp), "sqft": s.sqft, "bound": s.bound, "status": s.status,
                      "tallest": sm["tallest"], "greedy_sqft": lp.totals(pp, lp.greedy(tt, skus, pp))[0]})

    sens = []
    for pay in SENSITIVITY_PAYLOADS:
        tt = dataclasses.replace(t, payload=pay)
        s = lp.solve(tt, skus, pats)
        sens.append({"payload": pay, "sqft": s.sqft, "bound": s.bound, "status": s.status,
                     "lb": lp.totals(pats, s.use)[1], "greedy_sqft": lp.totals(pats, lp.greedy(tt, skus, pats))[0]})

    balance = [{"zones": 1, "share": None, "sqft": opt.sqft, "bound": opt.bound, "status": opt.status}]
    for zones, share in BALANCE_RULES:
        tt = dataclasses.replace(t, zones=zones, max_zone_share_pct=share)
        s = lp.solve(tt, skus, pats, balanced=True)
        assert lp.check_load(tt, skus, cols, pats, lp.layout(tt, pats, s.use, zones), zones, share) == []
        balance.append({"zones": zones, "share": share, "sqft": s.sqft, "bound": s.bound, "status": s.status})

    picks = [p for (p, _), k in opt.use.items() for _ in range(k)]
    cg = {"opt": lp.cg_range(pats, picks), "bal": lp.cg_range_zoned(t, pats, bal.use, t.zones)}
    zone_len = t.length // t.zones
    zone_lb = [0] * t.zones
    for r in out["balanced"]["rows"]:
        zone_lb[r.start // zone_len] += pats[r.pattern].weight
    return t, skus, cols, pats, stats, census, out, clear, sens, balance, cg, zone_lb


def tandem_share(t, cg: Fraction) -> Fraction:
    """Lever rule: the share of the load's weight on the trailer tandem (kingpin <= CG <= tandem)."""
    assert t.kingpin <= cg <= t.tandem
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


def table(head: list[str], rows: list[list[str]], numeric=frozenset()) -> str:
    cls = lambda i: ' class="num"' if i in numeric else ""
    th = "".join(f"<th{cls(i)}>{h}</th>" for i, h in enumerate(head))
    body = "".join("<tr>" + "".join(f"<td{cls(i)}>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<div class="tbl"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def trailer_table(t) -> str:
    rows = [
        ["Inside length, <i>L</i>", f"{n(t.length)} in", "Rows stand front to back; their depths add up to at most this"],
        ["Usable width", f"{t.width} in", "The narrower of the inside width and the door opening; a row's columns fit across it"],
        ["Door height", f"{t.height} in", "The opening every unit and stack passes through"],
        ["Clearance", f"{t.clearance} in", f"Kept between a stack and the door for the forklift: a stack may be at most {t.stack_limit} in"],
        ["Payload limit, <i>P</i>", f"{n(t.payload)} lb", "The load's total weight"],
        ["Balance zones, <i>Z</i>", str(t.zones), "Used only by the balance rule: the floor is split into equal zones"],
        ["Zone share cap, <i>S</i>", f"{t.max_zone_share_pct}%", "Used only by the balance rule: no zone carries more than this share of the weight"],
        ["Kingpin, tandem", f"{t.kingpin} in, {t.tandem} in from the nose", "Used only for the axle illustration"],
    ]
    return table(["Parameter", "Example value (assumed)", "What it limits"], rows)


def sku_table(skus) -> str:
    yes = lambda b: "yes" if b else "no"
    rows = [
        [f"<b>{s.name}</b>", esc(s.label), f"{s.length} × {s.width}", str(s.height), n(s.sheets),
         str(s.lb_per_msf), str(s.pallet_lb), msf(s.sqft), n(s.weight),
         yes(s.turnable), yes(s.base_ok), yes(s.top_ok), str(s.available)]
        for s in skus
    ]
    return table(
        ["SKU", "Synthetic description", "Footprint, in (along × across)", "Height, in", "Sheets",
         "Board lb per MSF (assumed)", "Pallet lb (assumed)", "MSF per unit", "lb per unit",
         "May turn", "May carry a unit", "May ride on top", "On dock"],
        rows, numeric={3, 4, 5, 6, 7, 8, 12},
    )


def census_table(census, stats) -> str:
    labels = [
        ("not_turnable", "…the unit may not be turned"),
        ("same_as_other_orientation", "…a repeat: a square unit turned, or a top unit that fits on the base both ways round"),
        ("too_wide", "…too wide for the trailer"),
        ("too_tall", "…too tall for the door, less the clearance"),
        ("stacking_not_allowed", "…a unit's flags forbid the stack"),
        ("heavier_on_top", "…the top unit is heavier than the base"),
        ("overhang", "…the top unit overhangs the base"),
    ]
    rows = [["Column choices: each floor unit, each way round, with nothing on top or with each unit on top each way round", n(census["considered"])]]
    rows += [[label, "−" + n(census[k])] for k, label in labels if census[k]]
    rows += [
        ["<b>Legal columns</b>", f"<b>{n(census['legal'])}</b>"],
        ["Rows of legal columns that fit the width, counting every left-to-right order", n(stats["rows_ordered"])],
        ["The same rows with order across the width ignored", n(stats["rows_multisets"])],
        ["<b>Row patterns kept</b>: one per mix of units, the shallowest", f"<b>{n(stats['patterns'])}</b>"],
    ]
    return table(["Stage", "Count"], rows, numeric={1})


def results_table(t, out) -> str:
    names = [("greedy", "Greedy: densest row first"), ("optimal", "Optimized (integer program)"),
             ("balanced", f"Optimized with balance ({t.zones} zones, each ≤ {t.max_zone_share_pct}% of the weight)")]
    rows = []
    for key, label in names:
        r = out[key]
        rows.append([
            label, f"<b>{msf(r['sqft'])}</b>", n(r["sqft"]), str(r["units"]), str(r["row_count"]),
            f"{r['floor']} of {t.length}", f"{n(r['lb'])} of {n(t.payload)}",
            status_text(r["sqft"], r["bound"], r["status"]) if r["status"] else "A rule of thumb: no proof",
        ])
    return table(["Plan", "MSF", "sq ft", "Units", "Rows", "Floor used, in", "Weight, lb", "Solver"],
                 rows, numeric={1, 2, 3, 4})


def units_table(skus, out) -> str:
    rows = [[f"<b>{s.name}</b>", esc(s.label), msf(s.sqft), str(s.available),
             str(out["greedy"]["used_by_sku"][i]), str(out["optimal"]["used_by_sku"][i]),
             str(out["balanced"]["used_by_sku"][i])] for i, s in enumerate(skus)]
    return table(["SKU", "Synthetic description", "MSF per unit", "On dock", "Greedy", "Optimized", "With balance"],
                 rows, numeric={2, 3, 4, 5, 6})


def patterns_table(out, cols, pats, skus) -> str:
    rows = []
    for key in ("optimal", "greedy", "balanced"):
        for p, k in plan_patterns(out[key]["use"]):
            P = pats[p]
            rows.append([PLAN_LABEL[key], str(p), pattern_text(P, cols, skus), str(k), str(P.depth),
                         str(sum(P.counts)), msf(P.sqft), n(P.weight)])
    return table(["Plan", "Pattern", "Columns, left to right from the door (top on base)", "Rows",
                  "Depth, in", "Units per row", "MSF per row", "lb per row"], rows, numeric={1, 3, 4, 5, 6, 7})


def clearance_table(clear, t) -> str:
    rows = []
    for c in clear:
        rows.append([f"{c['clearance']} in" + (" (the example)" if c["clearance"] == t.clearance else ""),
                     f"{t.height - c['clearance']} in", str(c["patterns"]), f"{c['tallest']} in",
                     msf(c["sqft"]), msf(c["greedy_sqft"]), "+" + pct(c["sqft"] - c["greedy_sqft"], c["greedy_sqft"]),
                     status_text(c["sqft"], c["bound"], c["status"])])
    return table(["Clearance", "Tallest stack allowed", "Row patterns", "Tallest stack in the optimized plan",
                  "Optimized, MSF", "Greedy, MSF", "Gain", "Solver"], rows, numeric={1, 2, 3, 4, 5, 6})


def sensitivity_table(sens) -> str:
    rows = [[f"{n(s['payload'])} lb", msf(s["sqft"]), n(s["lb"]), status_text(s["sqft"], s["bound"], s["status"]),
             msf(s["greedy_sqft"]), "+" + pct(s["sqft"] - s["greedy_sqft"], s["greedy_sqft"])] for s in sens]
    return table(["Payload limit", "Optimized, MSF", "Weight loaded, lb", "Solver", "Greedy, MSF", "Gain"],
                 rows, numeric={1, 2, 4, 5})


def balance_table(balance) -> str:
    base = balance[0]["sqft"]
    rows = []
    for b in balance:
        if b["share"] is None:
            rule = "No balance rule"
        elif b["share"] >= 100:
            rule = f"{b['zones']} equal zones, no cap: a row just may not straddle a boundary"
        else:
            rule = f"{b['zones']} equal zones, each ≤ {b['share']}% of the weight"
        cost = base - b["sqft"]
        rows.append([rule, msf(b["sqft"]), "none" if cost == 0 else f"−{msf(cost)} MSF ({pct(cost, base)})",
                     status_text(b["sqft"], b["bound"], b["status"])])
    return table(["Rule", "MSF", "Cost of the rule", "Solver"], rows, numeric={1})


# ---------------------------------------------------------------- figures


def svg_patterns(groups, t, skus, cols, pats, per_line=4) -> str:
    s = 1.15
    pw, ph = t.width * s, t.height * s
    gap_x, left = 26, 6
    lines = []  # (title or None, [(pattern, rows)])
    for title, items in groups:
        for k in range(0, len(items), per_line):
            lines.append((title if k == 0 else None, items[k:k + per_line]))
    width = left * 2 + per_line * pw + (per_line - 1) * gap_x
    line_h = 22 + ph + 44
    height = len(lines) * line_h + 22
    out = [f'<svg viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-labelledby="figpt">'
           '<title id="figpt">The row patterns each plan chose, seen from the trailer door, drawn to scale</title>'
           f'<g font-family="IBM Plex Mono, monospace" font-size="11" fill="{MUTED}">']
    for li, (title, items) in enumerate(lines):
        y0 = li * line_h
        if title:
            out.append(f'<text x="{left}" y="{y0 + 13}" font-weight="500" fill="{INK}">{esc(title)}</text>')
        for k, (p, rows) in enumerate(items):
            x0 = left + k * (pw + gap_x)
            top_y = y0 + 22
            floor = top_y + ph
            out.append(f'<rect x="{x0:.1f}" y="{top_y:.1f}" width="{pw:.1f}" height="{ph:.1f}" fill="none" '
                       f'stroke="{LINE}" stroke-dasharray="3 3"/>')
            lim = floor - t.stack_limit * s
            out.append(f'<path d="M{x0:.1f} {lim:.1f} h{pw:.1f}" stroke="{LINE}" stroke-width=".8"/>')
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
           '<title id="figpl">The trailer floor seen from above for the greedy, optimized and balanced plans, '
           'nose on the left and door on the right</title>'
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
         '<b>Not compiled against OR-Tools.</b> Maven Central was unreachable when this was written. '
         '<a href="code/java/check_without_ortools.sh">check_without_ortools.sh</a> compiles it against stand-in '
         'classes and runs the parts that need no solver; they print the same columns, patterns and greedy load as '
         'Python. The solve has not been run.'),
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
    t, skus, cols, pats, stats, census, out, clear, sens, balance, cg, zone_lb = compute()
    O, G, B = out["optimal"], out["greedy"], out["balanced"]
    idx = {s.name: i for i, s in enumerate(skus)}

    density = lambda p: Fraction(pats[p].sqft, pats[p].depth)
    greedy_order = sorted((p for (p, _) in G["use"]), key=lambda p: (-density(p), p))
    first = pats[greedy_order[0]]
    extra = [(skus[i].name, O["used_by_sku"][i] - G["used_by_sku"][i]) for i in range(len(skus))]
    extra_text = " and ".join(f"{d} more {name}" for name, d in extra if d)
    opt_min_depth = min(pats[p].depth for (p, _) in O["use"])
    tight = next(s for s in sens if s["status"] != "OPTIMAL")
    nocap = next(b for b in balance if b["share"] == 100)
    exact = next(b for b in balance if b["share"] == 50 and b["zones"] == 2)
    zero = next(c for c in clear if c["clearance"] == 0)
    here = next(c for c in clear if c["clearance"] == t.clearance)
    gain = Fraction(O["sqft"] - G["sqft"], G["sqft"])
    (olo, ohi), (blo, bhi) = cg["opt"], cg["bal"]

    # The prose makes these claims about the example; fail the build if the data stops supporting them.
    assert all(c == 0 or s == idx["E"] for s, c in enumerate(first.counts)), "greedy's first row is all E"
    assert G["used_by_sku"][idx["E"]] == skus[idx["E"]].available, "greedy runs out of E"
    assert all(o >= g for o, g in zip(O["used_by_sku"], G["used_by_sku"])), "optimized loads every unit greedy does"
    assert G["floor"] < O["floor"], "greedy leaves more floor empty"
    assert min(p.depth for p in pats if all(c <= l for c, l in zip(p.counts, [s.available - u for s, u in zip(skus, G["used_by_sku"])]))) > t.length - G["floor"], \
        "no row still possible after greedy fits the floor it leaves"
    assert zero["tallest"] == t.height and here["tallest"] <= t.stack_limit, "with no clearance the best rows touch the door"
    assert O["lb"] < t.payload, "weight does not bind at the example payload"
    assert nocap["sqft"] == B["sqft"] < O["sqft"], "the balanced cost here is the no-straddle rule, not the cap"
    assert all(b["sqft"] == nocap["sqft"] for b in balance if b["zones"] == 2 and b["share"] in (55, 52))
    assert exact["sqft"] < nocap["sqft"], "a tighter cap costs board of its own"
    assert t.max_zone_share_pct == 52 and t.zones == 2, "the prose names the 55% and 52% halves"
    assert exact["status"] != "OPTIMAL" and tight["status"] != "OPTIMAL"
    assert blo >= t.kingpin and bhi <= t.tandem

    V = {
        "n_skus": str(len(skus)), "n_dock": str(sum(s.available for s in skus)),
        "n_considered": n(census["considered"]), "n_columns": str(len(cols)),
        "n_ordered": n(stats["rows_ordered"]), "n_multisets": n(stats["rows_multisets"]),
        "n_patterns": n(stats["patterns"]), "n_constraints": str(2 + len(skus)),
        "L": n(t.length), "W": str(t.width), "H": str(t.height), "P": n(t.payload),
        "clearance": str(t.clearance), "stack_limit": str(t.stack_limit),
        "opt_msf": msf(O["sqft"]), "greedy_msf": msf(G["sqft"]), "bal_msf": msf(B["sqft"]),
        "gain_msf": msf(O["sqft"] - G["sqft"]), "gain_pct": pct(O["sqft"] - G["sqft"], G["sqft"]),
        "trucks_pct": pct(1, 1 + gain, 0),
        "opt_floor": str(O["floor"]), "greedy_floor": str(G["floor"]),
        "opt_empty": str(t.length - O["floor"]), "greedy_empty": str(t.length - G["floor"]),
        "opt_lb": n(O["lb"]), "opt_lb_pct": pct(O["lb"], t.payload, 0),
        "opt_units": str(O["units"]), "greedy_units": str(G["units"]),
        "opt_rows": str(O["row_count"]), "greedy_rows": str(G["row_count"]),
        "extra_text": extra_text, "opt_min_depth": str(opt_min_depth),
        "opt_fill": f"all {n(t.length)} in of the floor" if O["floor"] == t.length else f"{O['floor']} of the {n(t.length)} in",
        "opt_patterns_used": str(len(plan_patterns(O["use"]))),
        "first_pattern": str(greedy_order[0]), "first_text": pattern_text(first, cols, skus),
        "first_density": f"{float(density(greedy_order[0])):,.0f}",
        "zero_gain": pct(zero["sqft"] - zero["greedy_sqft"], zero["greedy_sqft"]),
        "zero_msf": msf(zero["sqft"]),
        "tight_payload": n(tight["payload"]), "tight_gap": gap(tight["sqft"], tight["bound"]),
        "work": f"{lp.WORK_LIMIT:g}",
        "kingpin": str(t.kingpin), "tandem": str(t.tandem), "axle_mid": str((t.kingpin + t.tandem) // 2),
        "floor_mid": str(t.length // 2),
        "cg_lo": f"{float(olo):.0f}", "cg_hi": f"{float(ohi):.0f}",
        "cg_lo_pct": pct(olo, t.length, 0), "cg_hi_pct": pct(ohi, t.length, 0),
        "tandem_lo": pct(tandem_share(t, olo), 1, 0), "tandem_hi": pct(tandem_share(t, ohi), 1, 0),
        "zones": str(t.zones), "share": f"{t.max_zone_share_pct}%",
        "bal_front": pct(zone_lb[0], sum(zone_lb)), "bal_rear": pct(zone_lb[-1], sum(zone_lb)),
        "bal_cg_lo": f"{float(blo):.0f}", "bal_cg_hi": f"{float(bhi):.0f}",
        "bal_tandem_lo": pct(tandem_share(t, blo), 1, 0), "bal_tandem_hi": pct(tandem_share(t, bhi), 1, 0),
        "bal_cost": msf(O["sqft"] - B["sqft"]), "bal_cost_pct": pct(O["sqft"] - B["sqft"], O["sqft"]),
        "exact_gap": gap(exact["sqft"], exact["bound"]),
        "lever_example": f"({float(blo):.0f} − {t.kingpin}) ÷ ({t.tandem} − {t.kingpin}) = {pct(tandem_share(t, blo), 1, 0)}",
    }
    blocks = {
        "trailer": trailer_table(t),
        "skus": sku_table(skus),
        "census": census_table(census, stats),
        "fig_patterns": svg_patterns(
            [("OPTIMIZED", plan_patterns(O["use"])), ("GREEDY", plan_patterns(G["use"]))], t, skus, cols, pats),
        "results": results_table(t, out),
        "units": units_table(skus, out),
        "chosen": patterns_table(out, cols, pats, skus),
        "fig_plan": svg_plan(
            [(f"GREEDY · {msf(G['sqft'])} MSF", G), (f"OPTIMIZED · {msf(O['sqft'])} MSF", O),
             (f"OPTIMIZED WITH BALANCE · {msf(B['sqft'])} MSF", B)], t, skus, cols, pats),
        "clearance": clearance_table(clear, t),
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
        "clearance_sensitivity": clear, "payload_sensitivity": sens, "balance_rules": balance,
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
