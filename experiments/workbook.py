import io
import json
import math
import random
import re
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import xlsxwriter

from experiments.network_map import GROUPS, SHORT, TYPES, reason, role_text

ROOT = Path(__file__).resolve().parent.parent
J = lambda *p: json.loads(ROOT.joinpath(*p).read_text(encoding="utf-8"))
W, H = 1280, 760
TYPE_LABEL = {k: l for k, l, _, _ in TYPES}
TYPE_COLOR = {k: c for k, _, c, _ in TYPES}
TYPE_ORDER = [k for k, *_ in TYPES]
GCOL = {g[0]: g[2] for g in GROUPS}


def rad(score):
    return 9 + (score - 1.8) * 14


def layout(nodes, co_links):
    n = len(nodes)
    r = random.Random(7)
    anchors = [(.27, .5), (.75, .42), (.52, .9)]
    P = [[anchors[d["group"]][0] + (r.random() - .5) * .25, anchors[d["group"]][1] + (r.random() - .5) * .25, 0.0, 0.0] for d in nodes]
    for it in range(500):
        cool = 1 - it / 500
        for i in range(n):
            for j in range(i + 1, n):
                dx, dy = P[i][0] - P[j][0], P[i][1] - P[j][1]
                d2 = dx * dx + dy * dy + 1e-4
                f = min(.0030 / d2, .05)
                d = math.sqrt(d2)
                P[i][2] += dx / d * f; P[i][3] += dy / d * f; P[j][2] -= dx / d * f; P[j][3] -= dy / d * f
        for a, b, s in co_links:
            dx, dy = P[b][0] - P[a][0], P[b][1] - P[a][1]
            d = math.hypot(dx, dy) + 1e-6
            f = .006 * math.log(1 + s) / math.log(30) * (d - .14)
            P[a][2] += dx / d * f; P[a][3] += dy / d * f; P[b][2] -= dx / d * f; P[b][3] -= dy / d * f
        for i, d in enumerate(nodes):
            an = anchors[d["group"]]
            P[i][2] += (an[0] - P[i][0]) * .006; P[i][3] += (an[1] - P[i][1]) * .006
            P[i][0] += P[i][2] * cool * 1.2; P[i][1] += P[i][3] * cool * 1.2
            P[i][2] *= .6; P[i][3] *= .6
    x0, x1 = min(p[0] for p in P), max(p[0] for p in P)
    y0, y1 = min(p[1] for p in P), max(p[1] for p in P)
    padL, padR, padT, padB = 40, 250, 40, 90
    w, h = W - padL - padR, H - padT - padB
    pts = []
    for p, d in zip(P, nodes):
        x = padL + (p[0] - x0) / (x1 - x0) * w
        rr = rad(d["score"])
        bw = len(d["name"]) * 7.4 + rr * 2 + 30
        side = -1 if x > W - 270 else 1
        pts.append({"x": x, "y": padT + (p[1] - y0) / (y1 - y0) * h, "bw": bw, "bh": 30, "off": side * (bw / 2 - rr - 6), "side": side, "r": rr})
    for _ in range(300):
        moved = False
        for i in range(n):
            for j in range(i + 1, n):
                a, b = pts[i], pts[j]
                ox = (a["bw"] + b["bw"]) / 2 - abs((a["x"] + a["off"]) - (b["x"] + b["off"]))
                oy = (a["bh"] + b["bh"]) / 2 - abs(a["y"] - b["y"])
                if ox > 0 and oy > 0:
                    moved = True
                    if oy < ox:
                        s = (-1 if a["y"] <= b["y"] else 1) * oy / 2
                        a["y"] += s; b["y"] -= s
                    else:
                        s = (-1 if a["x"] + a["off"] <= b["x"] + b["off"] else 1) * ox / 2
                        a["x"] += s; b["x"] -= s
        for p in pts:
            p["x"] = min(padL + w + 40, max(padL - 20, p["x"]))
            p["y"] = min(padT + h + 20, max(padT - 10, p["y"]))
        if not moved:
            break
    return pts


def draw_map(nodes, pts, co_links, path):
    fig = plt.figure(figsize=(W / 96, H / 96), dpi=96)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W); ax.set_ylim(H, 0); ax.axis("off")
    for a, b, s in sorted(co_links, key=lambda t: t[2]):
        ax.plot([pts[a]["x"], pts[b]["x"]], [pts[a]["y"], pts[b]["y"]], color="#1f3a5f", lw=(0.8 + min(s, 40) / 7) * .75, alpha=min(.7, .2 + min(s, 30) / 45), solid_capstyle="round", zorder=1)
    for d, p in zip(nodes, pts):
        ax.scatter([p["x"]], [p["y"]], s=(2 * p["r"] * .75) ** 2, color=GCOL[GROUPS[d["group"]][0]], edgecolors="white", linewidths=1.5, zorder=3)
        side = p["side"]
        ax.text(p["x"] + side * (p["r"] + 7), p["y"], d["name"], ha="left" if side > 0 else "right", va="center", fontsize=10, color="#10222e", zorder=4,
                path_effects=[matplotlib.patheffects.withStroke(linewidth=3, foreground="white")])
    for i, (key, label, color) in enumerate(GROUPS):
        ax.scatter([30 + i * 190], [H - 28], s=110, color=color, zorder=5)
        ax.text(44 + i * 190, H - 28, label, va="center", fontsize=10, color="#10222e")
    ax.text(30 + 3 * 190, H - 28, "Bigger circle = higher score   ·   Line = papers published together (thicker = more)", va="center", fontsize=9.5, color="#5b6b77")
    fig.savefig(path, dpi=96, format="png")
    plt.close(fig)


NAVY = "#0b3d5c"
GROUP = {"Hepatology": "Hepatology", "GI/IBD": "GI / IBD", "Interventional ERCP": "Interventional (ERCP)"}
SHADE = {"Hepatology": "#eef3f7", "GI/IBD": "#f6f1e8", "Interventional ERCP": "#eaf3ec"}
SCORES = ("S1", "S2", "N1", "N2", "N3", "N4", "N5", "C1", "C2")
STRONG_MIN = 1.8
ROLE_WORD = {"head_or_director": "department head", "senior_staff": "senior physician", "visiting": "independent practice"}


def best_source(k):
    wr = (k["verification"].get("web_review") or {}).get("url")
    if wr:
        return wr
    for r in k["team_page_roles"]:
        if r.get("page_url") and "peopledatalabs" not in r["page_url"]:
            return r["page_url"]
    for e in k["evidence"]:
        if e["type"] in ("society_role", "sasl_center_head", "profile_page", "congress_role") and e.get("url"):
            return e["url"]
    for e in sorted(k["evidence"], key=lambda e: -(e.get("year") or 0)):
        if e.get("url"):
            return e["url"]
    return None


def second_source(k, first):
    for e in sorted(k["evidence"], key=lambda e: (e["type"] != "paper", -(e.get("year") or 0))):
        if e.get("url") and e["url"] != first:
            return e["url"]
    return None


def evidence_text(k):
    s = k["scoring_inputs"]
    parts = [f"{k['hepatology_gi_papers_2016_2026'] or 0} verified hepatology/GI papers 2016-26"]
    if k["psc_papers"]:
        parts.append(f"{k['psc_papers']} PSC")
    role = ROLE_WORD.get(s["C2_hospital_role"]["role_class"])
    if role:
        parts.append(role)
    n4 = len(s["N4_congress"]["events_in_window"])
    if n4:
        parts.append(f"{n4} congress role(s) 2024-26")
    if s["N1_sasl"]["level"] != "none":
        parts.append("SASL role")
    if s["N5_cohort"]["swiss_psc_cohort"] or s["N5_cohort"]["swiss_ibd_cohort"]:
        parts.append("Swiss cohort")
    return "; ".join(parts)


def run():
    import matplotlib.patheffects
    import openpyxl
    from scripts import config
    from scripts.gold.reference_check import DEFAULT_WB
    scores = J("data", "gold", "scores.json")["kols"]
    S = {x["name"]: x for x in scores}
    _sj = J("data", "gold", "shortlist.json")
    sh = _sj["shortlist"]
    net = J("data", "gold", "network.json")
    gold = {k["kol_id"]: k for k in J("data", "gold", "kols.json")["kols"]}
    G = {k["name"]: k for k in gold.values()}
    rc = J("data", "gold", "reference_check.json")
    wbx = openpyxl.load_workbook(DEFAULT_WB, data_only=True)
    rows_ = list(wbx["Composite scoring"].iter_rows(values_only=True))
    WB = {r[0]: dict(zip(rows_[0], r)) for r in rows_[1:] if r[0]}
    kolrows = list(wbx["KOL"].iter_rows(values_only=True))
    WBK = {r[0]: dict(zip(kolrows[0], r)) for r in kolrows[1:] if r[0]}
    place = {}
    ref = config.hospitals()
    for h in ref["workbook_table"]["hospitals"] + ref["public_extra"]["hospitals"]:
        place[h["name"]] = (h["city"], h["canton"])
    where = lambda hosp, k: place.get(hosp or "") or (k["city"] or "", k["canton"] or "")
    short = lambda h: SHORT.get(h or "", (h or "").split(",")[0][:34])
    axis = {x["id"]: x["axis"] for x in sh}
    shnames = {x["name"] for x in sh}
    matched = {m["our_name"]: m for m in rc["matched"]}
    ours_only = [o["our_name"] for o in rc["ours_only"]]

    adult = set(config.review()["verification"].get("adult_overrides", {}))
    paed = lambda n: G[n]["paediatric"] and n not in adult
    new_strong, new_not = [], []
    for n in ours_only:
        k, s = G[n], S[n]
        latest = k["data_freshness"].get("latest_dated_evidence_year") or 0
        if s["composite"] < STRONG_MIN:
            new_not.append((n, f"below Tier 1 (composite {s['composite']:.2f})"))
        elif paed(n):
            new_not.append((n, "paediatric specialist (outside the adult hepatology / GI / ERCP scope of the reference list)"))
        elif latest < 2023:
            new_not.append((n, f"Tier 1 only at the cut-off, and no dated evidence after {latest or 'n/a'} (a new KOL needs activity from 2023 or later)"))
        else:
            new_strong.append(n)
    universe = sorted((u["name"] for u in _sj["universe"]), key=lambda n: (-S[n]["composite"], n))
    assert shnames <= set(universe), shnames - set(universe)
    ours_only = [n for n in ours_only if n in universe]
    below_cut = sorted((n for n in matched if n not in universe), key=lambda n: (-S[n]["composite"], n))

    out = Path.home() / "Downloads" / "PSC_KOL_Final_Universe.xlsx"
    wb = xlsxwriter.Workbook(str(out))
    wb.set_properties({"title": "PSC KOL Mapping - Switzerland", "author": "phamax"})
    base = {"font_name": "Arial", "font_size": 10, "valign": "vcenter"}
    F = lambda **kw: wb.add_format({**base, **kw})
    box = {"border": 1, "border_color": "#c4ccd4"}
    f_title = F(bold=True, font_size=14, font_color=NAVY)
    f_head = F(bold=True, font_color="white", bg_color=NAVY, align="center", text_wrap=True, **box)
    f_note = F(font_color="#5b6b77", italic=True)
    centre = {"#", *SCORES, "Composite", "Cross-check composite", "Reference claims confirmed", "Canton", "Shortlisted", "Tier", "Pair", "Reference rank", "Reference composite", "Reference tier", "Verified composite", "Claims verified", "Papers", "Check"}

    def table(ws, title, cols, rows, widths, fills=None, links=(), wrap=(), top=1, note=None):
        ws.write(0, 0, title, f_title)
        if note:
            ws.write(1, 0, note, f_note)
        for i, (c, w) in enumerate(zip(cols, widths)):
            ws.write(top, i, c, f_head)
            ws.set_column(i, i, w)
        ws.set_row(top, 45)
        for r, row in enumerate(rows):
            fill = {"bg_color": fills[r]} if fills and fills[r] else {}
            lines = 1
            for c, v in enumerate(row):
                nm = cols[c]
                if nm in links:
                    if v:
                        ws.write_url(top + 1 + r, c, v, F(**box, **fill, font_color="#1a4f8a", underline=1), v.split("//")[-1].split("/")[0].replace("www.", "")[:30])
                    else:
                        ws.write(top + 1 + r, c, "", F(**box, **fill))
                else:
                    ws.write(top + 1 + r, c, v if v is not None else "", F(**box, **fill, text_wrap=nm in wrap, **({"align": "center"} if nm in centre else {}),
                                                                           **({"num_format": "0.000", "bold": True} if nm in ("Composite", "Verified composite", "Reference composite", "Cross-check composite") else {}), **({"bold": True} if nm == "KOL" else {})))
                    if nm in wrap and isinstance(v, str):
                        lines = max(lines, -(-len(v) // max(int(widths[c] * 1.05), 10)))
            ws.set_row(top + 1 + r, 15 * lines + 5)
        ws.freeze_panes(top + 1, 2)
        ws.autofilter(top, 0, top + len(rows), len(cols) - 1)
        return top + 1 + len(rows)
    ws1 = wb.add_worksheet(f"KOL Universe ({len(universe)})")
    cols = ["#", "KOL", "Origin", "Hospital", "City", "Canton", "Specialty", *SCORES, "Composite", "Tier", "Shortlisted", "Reference composite"]
    rows = []
    for i, n in enumerate(universe):
        k, s = G[n], S[n]
        m = matched.get(n)
        city, canton = where(s["hospital"], k)
        wbrow = WB.get(m["wb_id"]) if m else None
        spec = GROUP.get(axis.get(k["kol_id"])) or ("Paediatric" if paed(n) else k["specialty"] or "")
        rows.append([i + 1, n, "Both" if m else "New addition", short(s["hospital"]), city, canton, spec, *[s[d] for d in SCORES], s["composite"], s["tier"].split(":")[0],
                     "Yes" if n in shnames else "", wbrow["Composite"] if wbrow else ""])
    table(ws1, f"KOL Universe: {len(universe)}", cols, rows, [5, 28, 11, 22, 14, 8, 20, *[5] * 9, 11, 9, 11, 12], ["#e3f0f8" if n in shnames else None for n in universe])

    ws2 = wb.add_worksheet(f"Shortlist ({len(sh)})")
    order = {"Hepatology": 0, "GI/IBD": 1, "Interventional ERCP": 2}
    sh = sorted(sh, key=lambda x: (order[x["axis"]], x["rank"]))
    cols2 = ["#", "KOL", "Group", "Origin", "Hospital", "City", "Canton", *SCORES, "Composite", "Tier", "Source"]
    rows2 = []
    for i, x in enumerate(sh):
        k = gold[x["id"]]
        rows2.append([i + 1, x["name"], GROUP[x["axis"]], "Both" if x["name"] in matched else "New addition", short(x["hospital"]), *where(x["hospital"], k), *[x[s] for s in SCORES],
                      x["composite"], x["tier"].split(":")[0], best_source(k)])
    table(ws2, f"Shortlist: {len(sh)}", cols2, rows2, [5, 28, 20, 11, 22, 14, 8, *[5] * 9, 11, 9, 30], [SHADE[x["axis"]] for x in sh], links=("Source",))

    both = sorted((n for n in universe if n in matched), key=lambda n: (-S[n]["composite"], n))
    wsb = wb.add_worksheet(f"Both ({len(both)})")
    colsb = ["#", "KOL", "Hospital", "City", "Specialty", "Composite", "Tier", "Shortlisted", "Reference composite", "Reference tier", "Verified evidence", "Source"]
    rowsb = []
    for i, n in enumerate(both):
        k, s = G[n], S[n]
        wbrow = WB.get(matched[n]["wb_id"]) or {}
        spec = GROUP.get(axis.get(k["kol_id"])) or ("Paediatric" if paed(n) else k["specialty"] or "")
        rowsb.append([i + 1, n, short(s["hospital"]), where(s["hospital"], k)[0], spec, s["composite"], s["tier"].split(":")[0], "Yes" if n in shnames else "",
                      wbrow.get("Composite"), (wbrow.get("KOL_Tier") or "").split(":")[0], evidence_text(k), best_source(k)])
    table(wsb, f"In both the reference and our data: {len(both)}", colsb, rowsb, [5, 26, 22, 12, 18, 11, 8, 11, 12, 12, 56, 26],
          ["#e3f0f8" if n in shnames else None for n in both], links=("Source",), wrap=("Verified evidence",))

    ws3 = wb.add_worksheet(f"New additions ({len(ours_only)})")
    cols3 = ["#", "KOL", "Hospital", "City", "Specialty", "Composite", "Tier", "Shortlisted", "Verified evidence", "Note", "Source 1", "Source 2"]
    ordered = sorted(ours_only, key=lambda n: -S[n]["composite"])
    rows3 = []
    for i, n in enumerate(ordered):
        k, s = G[n], S[n]
        first = best_source(k)
        spec = GROUP.get(axis.get(k["kol_id"])) or ("Paediatric" if paed(n) else k["specialty"] or "")
        rows3.append([i + 1, n, short(s["hospital"]), where(s["hospital"], k)[0], spec, s["composite"], s["tier"].split(":")[0], "Yes" if n in shnames else "", evidence_text(k),
                      "Strong new KOL (Tier 1, evidence from 2023 or later)" if n in new_strong else ("Paediatric specialist: not eligible for the shortlist" if paed(n) else ""), first, second_source(k, first)])
    table(ws3, f"New additions: {len(ours_only)}", cols3, rows3, [5, 26, 22, 12, 18, 11, 8, 11, 56, 52, 26, 26],
          ["#e3f0f8" if n in shnames else ("#eaf3ec" if n in new_strong else None) for n in ordered], links=("Source 1", "Source 2"), wrap=("Verified evidence", "Note"))

    scope_kind = {"KOL_007": "surgeon", "KOL_065": "nurse"}

    replaced = {n for n, why in config.review()["verification"]["excluded"].items() if why.startswith("Lowest composite in the universe")}

    def reason_text(p):
        c = p["reason_category"]
        if c.startswith("Outside"):
            return f"Outside the project scope ({scope_kind.get(p['wb_id'], 'oncologist')})"
        if c.startswith("Marked inactive"):
            return "Marked inactive in the reference workbook"
        if p["wb_name"] in replaced:
            return "Lowest score in the universe; replaced by reference KOLs with a verified current role and a higher score (Senn, Nguyen-Tang, Orlandi)"
        why = ("Little or no data could be retrieved from the available sources, so the profile could not be verified" if p["our_bucket"] is None
               else "Limited PSC-relevant data found (papers, trials, society or cohort roles); not sufficient for the universe at this stage")
        if c.startswith(("No current role", "Current role listed")):
            why += "; the reference profile link is no longer active"
        return why

    order_r = lambda p: (0 if p["reason_category"].startswith("Outside") else 1 if p["reason_category"].startswith("Marked") else 2, p["our_bucket"] is None, p["wb_name"])
    refonly = sorted(rc["reference_only"], key=order_r)
    ws5 = wb.add_worksheet(f"Dropped ({len(refonly) + len(below_cut)})")
    cols4 = ["#", "KOL", "Reference hospital", "Reason", "Confirmed source", "Reference page"]
    rows4 = []
    for i, p in enumerate(refonly):
        cl = p["claims"]
        okc = [c for c in cl if c["verified"] and c["kind"] != "profile"] + [c for c in cl if c["verified"] and c["kind"] == "profile"]
        link = WBK[p["wb_id"]]["Profile link"]
        rows4.append([i + 1, p["wb_name"], re.sub(r"\s+", " ", str(p["wb_hospital"] or ""))[:40], reason_text(p), okc[0]["url"] if okc else None, link if str(link).startswith("http") else None])
    for n in below_cut:
        m = matched[n]
        link = WBK[m["wb_id"]]["Profile link"]
        rows4.append([len(rows4) + 1, n, re.sub(r"\s+", " ", str(m["wb_hospital"] or ""))[:40],
                      "Very little data that scores on the PSC dimensions (composite at or near the minimum of 1.0)", best_source(G[n]), link if str(link).startswith("http") else None])
    table(ws5, f"Dropped from the reference: {len(rows4)}", cols4, rows4, [5, 26, 36, 80, 26, 26], links=("Confirmed source", "Reference page"), wrap=("Reason", "Reference hospital"))


    wsn = wb.add_worksheet("Network Map")
    wsn.hide_gridlines(2)
    nodes_in = {n["name"]: n for n in net["nodes"]}
    gi = {g[0]: i for i, g in enumerate(GROUPS)}
    names = sorted(nodes_in, key=lambda nm: (gi[nodes_in[nm]["axis"]], nodes_in[nm]["hospital"], nodes_in[nm]["overall_rank"]))
    idx = {nm: i for i, nm in enumerate(names)}
    shx = {x["name"]: x for x in sh}
    nodes = []
    for nm in names:
        x = shx[nm]
        k = gold[x["id"]]
        nodes.append({"name": nm, "group": gi[x["axis"]], "hospital": SHORT.get(x["hospital"], x["hospital"]), "city": where(x["hospital"], k)[0], "role": role_text(k), "score": x["composite"],
                      "rank": x["rank"], "papers": k["hepatology_gi_papers_2016_2026"]})
    conns = defaultdict(list)
    co_links = []
    for e in net["edges"]:
        for t, *_ in TYPES:
            d = e["detail"].get(t)
            if not d:
                continue
            text, url = reason(t, d)
            s = d["papers_excl_large"] if t == "coauthorship" else d.get("count", 1)
            conns[e["a"]].append((t, e["b"], s, text, url))
            conns[e["b"]].append((t, e["a"], s, text, url))
            if t == "coauthorship" and s > 0:
                co_links.append((idx[e["a"]], idx[e["b"]], s))
    pts = layout(nodes, co_links)
    png = io.BytesIO()
    draw_map(nodes, pts, co_links, png)

    wsn.set_column(0, 0, 2); wsn.set_column(1, 1, 38); wsn.set_column(2, 2, 38); wsn.set_column(3, 3, 90); wsn.set_column(4, 4, 14)
    rowpos, block, r = {}, {}, 0
    for nm in names:
        rowpos[nm] = r
        block[nm] = 4 + len(conns[nm]) + 3
        r += block[nm]
    map_title = r + 1
    map_img = map_title + 2 + 13
    map_bottom = map_img + math.ceil(H / 20) + 1
    jump = lambda nm, src=None: f"internal:'Network Map'!B{rowpos[nm] + 1}"
    back = f"internal:'Network Map'!B{map_bottom + 1}"
    wsn.write(map_title, 1, "Network Mapping", f_title)
    for i, nm in enumerate(names):
        gcol = GCOL[GROUPS[nodes[i]["group"]][0]]
        wsn.write_url(map_title + 2 + i % 12, 1 + i // 12, jump(nm), F(font_color=gcol, bold=True, underline=1, indent=1), nm)
        wsn.set_row(map_title + 2 + i % 12, 24)
    wsn.insert_image(map_img, 1, "map.png", {"image_data": png, "x_offset": 0, "y_offset": 0, "object_position": 3})
    wsn.set_top_left_cell(map_title, 0)
    wsn.set_selection(map_title, 1, map_title, 1)
    for nm, p, d in zip(names, pts, nodes):
        cs = sorted(conns[nm], key=lambda c: (TYPE_ORDER.index(c[0]), -c[2]))
        others = {c[1] for c in cs}
        top = [c for c in sorted(conns[nm], key=lambda c: -c[2]) if c[0] == "coauthorship"][:3]
        tip = f"{nm}\n{GROUPS[d['group']][1]} · {d['hospital']}\nConnected to {len(others)} of 34 KOLs\n"
        if top:
            tip += "Most papers with: " + ", ".join(f"{c[1].split()[-1]} ({c[2]})" for c in top) + "\n"
        tip += "Click for full card"
        lw = len(nm) * 7.4 + 8
        bw = p["r"] * 2 + 7 + lw
        left = p["x"] - p["r"] if p["side"] > 0 else p["x"] - p["r"] - 7 - lw
        bh = max(p["r"] * 2, 24)
        wsn.insert_textbox(map_img, 1, "", {"x_offset": int(left), "y_offset": int(p["y"] - bh / 2), "width": int(bw), "height": int(bh), "object_position": 3,
                                      "fill": {"none": True}, "line": {"none": True}, "url": jump(nm), "tip": tip[:250], "description": nm})
    f_back = F(font_color="#1a4f8a", underline=1, bold=True)
    f_sub = F(font_color="#5b6b77")
    f_link = F(font_color="#1a4f8a", underline=1, bold=True, **box)
    for nm, d in zip(names, nodes):
        r = rowpos[nm]
        col = GCOL[GROUPS[d["group"]][0]]
        wsn.merge_range(r, 1, r, 2, nm, F(bold=True, font_size=14, font_color="white", bg_color=col))
        wsn.write_url(r, 3, back, f_back, "↓ Back to map")
        wsn.write(r + 1, 1, f"{GROUPS[d['group']][1]} · {d['hospital']}" + ("" if (d["city"] or "").lower() in d["hospital"].lower() else f", {d['city']}"), f_sub)
        wsn.write(r + 2, 1, f"Overall rank #{d['rank']} of {len(scores)} · Score {d['score']:.2f}", f_sub)
        for c, h in enumerate(["Why connected", "Connected KOL", "Reason", "Source"]):
            wsn.write(r + 3, 1 + c, h, f_head)
        for k, (t, o, s, text, url) in enumerate(sorted(conns[nm], key=lambda c: (TYPE_ORDER.index(c[0]), -c[2], c[1]))):
            rr = r + 4 + k
            wsn.set_row(rr, 16 * max(1, math.ceil(len(text) / 80)) + 4)
            wsn.write(rr, 1, TYPE_LABEL[t], F(font_color=TYPE_COLOR[t], bold=True, **box))
            wsn.write_url(rr, 2, jump(o, nm), f_link, o)
            wsn.write(rr, 3, text, F(text_wrap=True, **box))
            if url:
                wsn.write_url(rr, 4, url, F(font_color="#1a4f8a", underline=1, **box), "source")
            else:
                wsn.write(rr, 4, "", F(**box))

    wb.close()
    print("saved", out, "| universe:", len(universe), "| shortlist:", len(sh), "| scraped:", len(ours_only), "| reference not considered:", len(refonly), "| map nodes:", len(nodes))


if __name__ == "__main__":
    run()
