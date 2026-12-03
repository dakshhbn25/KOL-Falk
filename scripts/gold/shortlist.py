import re

from scripts import config
from scripts.config import read_json, save_json

CFG = config.shortlist_rules()


def axis_for(k: dict, ercp_authors: dict, axis_counts: dict) -> tuple[str, list[str]]:
    s = k["scoring_inputs"]
    ev = k["ercp_evidence"]
    a = ercp_authors.get(k["name"], {})
    ercp_ok = (ev["ercp_skills_certificate_on_page"] or ev["endoscopy_unit_lead"]
               or (ev["swiss_ercp_papers_2016_2026"] >= CFG["axis_rules"]["ercp_papers_min_with_first_or_last_author"] and a.get("first_or_last_author", 0) >= 1)
               or any("interventional" in (t or "").lower() for t in ev["page_or_profile_text"]))
    if ercp_ok:
        bits = []
        if ev["ercp_skills_certificate_on_page"]:
            bits.append("SGG ERCP certificate")
        if ev["endoscopy_unit_lead"]:
            bits.append("endoscopy unit lead")
        if ev["swiss_ercp_papers_2016_2026"]:
            bits.append(f"{ev['swiss_ercp_papers_2016_2026']} Swiss ERCP papers")
        return "Interventional ERCP", bits
    strong = []
    if s["N1_sasl"]["level"] != "none":
        strong.append("SASL role")
    if s["S2_trials"]["nuc_role"].startswith("confirmed"):
        strong.append("NUC-5")
    if s["N3_swiss_gi"]["swiss_hepa"]:
        strong.append("Swiss HePa")
    ac = axis_counts.get(k["name"], {"liver_papers": 0, "ibd_papers": 0})
    liver, ibd = ac["liver_papers"], ac["ibd_papers"]
    paper_note = f"{liver} liver vs {ibd} IBD papers"
    txt = " ".join([k.get("designation") or ""] + [t.get("role_text") or "" for t in k["team_page_roles"]]).lower()
    if strong:
        return "Hepatology", strong + [paper_note]
    ratio = CFG["axis_rules"]["clear_ratio"]
    if max(liver, ibd) >= CFG["axis_rules"]["min_papers_for_topic_rule"]:
        if liver >= ratio * ibd:
            return "Hepatology", [paper_note]
        if ibd >= ratio * liver:
            return "GI/IBD", [paper_note]
    hep_only = bool(re.search(r"hepat|leber|foie|epatol", txt)) and not re.search(r"gastro", txt)
    return ("Hepatology" if hep_only else "GI/IBD"), [paper_note, "no clear topic majority: unit text decides"]


def run():
    scores = read_json(config.GOLD_DIR / "scores.json")["kols"]
    gold = {k["kol_id"]: k for k in read_json(config.GOLD_DIR / "kols.json")["kols"]}
    dec = config.review()["verification"]
    adult_override = set(dec.get("adult_overrides", {}))
    ea = config.read_silver("pubmed_ercp")["records"]
    ercp_authors = {a["in_our_kol_list"]: a for a in ea if a.get("in_our_kol_list")}
    axis_counts = {r["kol_name"]: {"liver_papers": r["liver_papers"], "ibd_papers": r["ibd_papers"]} for r in config.read_silver("pubmed_authors")["records"] if "liver_papers" in r}
    rows, excluded = [], []
    for r in scores:
        k = gold[r["id"]]
        axis, why = axis_for(k, ercp_authors, axis_counts)
        ped = k["paediatric"] and k["name"] not in adult_override
        row = {**r, "axis": axis, "axis_why": "; ".join(why), "paediatric": ped, "city": k["city"], "institution": k["institution"]}
        if k["name"] in CFG.get("shortlist_exclusions", {}):
            excluded.append({"name": k["name"], "rank": r["rank"], "reason": CFG["shortlist_exclusions"][k["name"]]})
            continue
        if ped and CFG["exclude_paediatric_specialists"]:
            excluded.append({"name": k["name"], "rank": r["rank"], "reason": CFG["exclusion_reason_paediatric"]})
            continue
        rows.append(row)
    chosen, bench = [], {}
    for axis, quota in CFG["quotas"].items():
        pool = sorted((x for x in rows if x["axis"] == axis), key=lambda x: x["rank"])
        chosen += [dict(x, shortlist_axis_position=i + 1) for i, x in enumerate(pool[:quota])]
        bench[axis] = [{"rank": x["rank"], "name": x["name"], "composite": x["composite"]} for x in pool[quota:quota + 4]]
        if len(pool) < quota:
            print(f"SHORTFALL {axis}: only {len(pool)} eligible for {quota} slots")
    chosen.sort(key=lambda x: x["rank"])
    cut = CFG["universe_min_composite"]
    universe = [{"id": r["id"], "name": r["name"], "rank": r["rank"], "composite": r["composite"], "tier": r["tier"]} for r in sorted(scores, key=lambda r: r["rank"]) if r["composite"] >= cut]
    below = [{"id": r["id"], "name": r["name"], "composite": r["composite"]} for r in scores if r["composite"] < cut]
    assert {x["id"] for x in chosen} <= {u["id"] for u in universe}
    save_json(config.GOLD_DIR / "shortlist.json", {"universe_min_composite": cut, "universe": universe, "below_universe_cut": below,
                                                   "quotas": CFG["quotas"], "shortlist": chosen, "next_in_line": bench, "excluded_from_shortlist": excluded,
                                                                  "eligible_by_axis": {a: sum(1 for x in rows if x["axis"] == a) for a in CFG["quotas"]}})
    return chosen, bench, excluded, rows


if __name__ == "__main__":
    chosen, bench, excluded, rows = run()
    print(f"eligible after exclusions: {len(rows)}  | shortlist: {len(chosen)}")
    for axis in CFG["quotas"]:
        print(f"\n== {axis} ({sum(1 for x in chosen if x['axis'] == axis)}/{CFG['quotas'][axis]})")
        for x in [c for c in chosen if c["axis"] == axis]:
            print(f"  #{x['rank']:<3} {x['name'][:28]:28} {x['composite']:.3f} {x['tier'][:6]}  S{x['S1']}{x['S2']} N{x['N1']}{x['N2']}{x['N3']}{x['N4']}{x['N5']} C{x['C1']}{x['C2']} | {x['axis_why'][:70]}")
        print("  next in line:", [(b['rank'], b['name'].split()[-1]) for b in bench[axis]])
    print("\nexcluded from shortlist:", [(e['rank'], e['name'].split()[-1]) for e in excluded])
