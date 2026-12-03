from __future__ import annotations

import re
import sys

import openpyxl

from scripts import config
from scripts import hospitals as hosp

RULES = config.scoring_rules()


def has(text, *words) -> bool:
    t = (text or "").lower()
    return any(w.lower() in t for w in words)


def eq(a, b) -> bool:
    return (a or "").lower() == b.lower()


def to_num(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def s1(i: dict, r=RULES) -> int:
    if i["pub"] >= r["min_publications"] and i["rel_pub"] > 0:
        return 3
    if i["gi_pub"] >= r["min_publications"] and i["liver_focus"]:
        return 2
    return 1


def s2(i: dict) -> int:
    if i["nuc5"] > 0 or i["psc_trials"] >= 2:
        return 3
    if i["psc_trials"] > 0 or i["chol_trials"] > 0 or i["rare_trials"] > 0:
        return 2
    return 1


def _active(row) -> bool:
    return (row.get("active") or "").strip().upper() == "YES"


def _leader(role) -> bool:
    return has(role, *RULES["leadership_words"])


def n1(i: dict) -> int:
    row = i["soc"].get("sasl", {})
    role, past = row.get("role"), has(row.get("role"), "Past", "Former")
    if _active(row) and not past and _leader(role):
        return 3
    if past or (_active(row) and eq(role, "Member")):
        return 2
    return 1


def n2(i: dict) -> int:
    row = i["soc"].get("easl", {})
    role, past = row.get("role"), has(row.get("role"), "Past", "Former")
    if _active(row) and not past and _leader(role):
        return 3
    if _active(row) and eq(role, "Member"):
        return 2
    return 1


def n3(i: dict) -> int:
    hepa, sgg = i["soc"].get("hepa", {}), i["soc"].get("sgg", {})
    if eq(hepa.get("active"), "YES") and has(hepa.get("role"), "Executive Board", "Advisory Board"):
        return 3
    if (eq(hepa.get("active"), "YES") and has(hepa.get("role"), "Directory", "Scientific collaborator")) or (eq(sgg.get("active"), "YES") and eq(sgg.get("role"), "Member")):
        return 2
    return 1


def _congress_rows(i: dict, r=RULES):
    lo, hi = r["windows"]["congress"]
    for c in i["congress"]:
        y = int(to_num(c.get("year")))
        yield y, lo <= y <= hi, c.get("role") or "", (c.get("falk") or "")


def n4(i: dict) -> int:
    best = 1
    for _, in_win, role, falk in _congress_rows(i):
        if not in_win:
            continue
        if has(role, "Chair", "Faculty") or (has(role, "Speaker") and eq(falk, "Yes")):
            best = max(best, 3)
        elif has(role, "Speaker", "Presenter"):
            best = max(best, 2)
    return best


def cong_year_role(i: dict) -> tuple[int, int]:
    qualifying = []
    for y, in_win, role, falk in _congress_rows(i):
        if in_win and (has(role, "Chair", "Faculty") or (has(role, "Speaker") and eq(falk, "Yes")) or has(role, "Speaker", "Presenter") or has(role, "Moderator")):
            qualifying.append(y)
    year = max(qualifying) if qualifying else 0
    role_score = 0
    for y, in_win, role, _ in _congress_rows(i):
        if in_win and y == year:
            role_score = max(role_score, 3 if has(role, "Chair", "Faculty", "Speaker", "Presenter") else 2 if has(role, "Moderator") else 1)
    return year, role_score


def n5(i: dict) -> int:
    labels = [l or "" for l in i["n5_labels"]]
    if any(eq(l, "Swiss PSC Cohort (Chair/Faculty/PI)") for l in labels):
        return 3
    if any(eq(l, "Swiss IBD Cohort") for l in labels):
        return 2
    return 1


def hospital_points(h: dict, r=RULES) -> dict:
    hr = r["hospital"]
    ff = to_num(h.get("footfall"))
    footfall = 3 if ff >= hr["footfall_high"] else 2 if ff >= hr["footfall_medium"] else 1
    all_four = bool(h.get("hep") and h.get("gi") and h.get("ercp") and h.get("lab"))
    infra = 3 if all_four else 2 if (h.get("hep") and h.get("gi")) else 1
    typ = h.get("type") or ""
    inst = 3 if has(typ, "University") else 2 if has(typ, "Cantonal", "Public") else 1
    canton = 3 if h.get("canton") in hr["high_cantons"] else 2 if h.get("canton") in hr["mid_cantons"] else 1
    cap = has(typ, "Private") and not all_four
    return {"footfall": footfall, "infrastructure": infra, "institution_type": inst, "canton": canton,
            "total": footfall + infra + inst + canton, "private_cap": cap}


def c1(i: dict, r=RULES) -> tuple[int, dict | None]:
    if not i.get("hospital"):
        return 1, None
    pts = hospital_points(i["hospital"], r)
    hr = r["hospital"]
    score = 1 if pts["private_cap"] else 3 if pts["total"] >= hr["tier1_min_points"] else 2 if pts["total"] >= hr["tier2_min_points"] else 1
    return score, pts


def c2(i: dict, r=RULES) -> int:
    role = i.get("c2_role") or ""
    if any(eq(role, x) for x in r["c2_roles"]["3"]):
        return 3
    if any(eq(role, x) for x in r["c2_roles"]["2"]):
        return 2
    return 1


def score_kol(i: dict, r=RULES) -> dict:
    S1, S2 = s1(i, r), s2(i)
    N = [n1(i), n2(i), n3(i), n4(i), n5(i)]
    C1, hosp_pts = c1(i, r)
    C2 = c2(i, r)
    avg_sci, avg_net, avg_com = (S1 + S2) / 2, sum(N) / 5, (C1 + C2) / 2
    w = r["weights"]
    composite = round(avg_sci * w["scientific"] + avg_net * w["network"] + avg_com * w["commercial"] + 1e-12, r["composite_decimals"])
    lab = r["tier_labels"]
    tier = (lab["inactive"] if not i["active"] else lab["high"] if composite >= r["tier_cutoffs"]["high"]
            else lab["medium"] if composite >= r["tier_cutoffs"]["medium"] else lab["low"])
    cy, cr = cong_year_role(i)
    return {"id": i["id"], "name": i["name"], "active": i["active"], "S1": S1, "S2": S2, "avg_sci": avg_sci, "N1": N[0], "N2": N[1], "N3": N[2], "N4": N[3], "N5": N[4],
            "avg_net": avg_net, "C1": C1, "C2": C2, "avg_com": avg_com, "composite": composite, "tier": tier, "hospital_points": hosp_pts,
            "_rank_key": (int(i["active"]), round(composite * 1000), N[4], S2, i["rel_pub"], i["pub"], cy, cr, C2), "cong_year": cy, "cong_role": cr}


def rank_all(results: list[dict]) -> list[dict]:
    keys = [r["_rank_key"] for r in results]
    for r in results:
        r["rank"] = 1 + sum(1 for k in keys if k > r["_rank_key"])
    return sorted(results, key=lambda r: (r["rank"], r["name"]))


def _sheet(wb, name):
    r = list(wb[name].iter_rows(values_only=True))
    head = [h for h in r[0] if h]
    return [dict(zip(head, x)) for x in r[1:] if x[0]]


def _norm(name: str) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


def _unique_publications(rows: list[dict]) -> list[dict]:
    seen_pmid, seen_doi, seen_title, out = set(), set(), set(), []
    for p in rows:
        pmid = str(p.get("PMID") or "").strip()
        doi = str(p.get("DOI") or "").strip().lower()
        title = (_norm(str(p.get("Publication_Title") or "")), str(p.get("Year")))
        if (pmid and pmid in seen_pmid) or (doi and doi in seen_doi) or title in seen_title:
            continue
        seen_pmid.add(pmid) if pmid else None
        seen_doi.add(doi) if doi else None
        seen_title.add(title)
        out.append(p)
    return out


def from_workbook(path: str):
    wb = openpyxl.load_workbook(path, data_only=True)
    lo, hi = RULES["windows"]["publications"]
    kols, pubs, trials, socs, cong, n5s = (_sheet(wb, n) for n in ("KOL", "Publications", "Clinical Trials", "Network_Societies", "Congress-Event", "N5 swiss cohort study"))
    hosp = {h["Hospital_ID"]: h for h in _sheet(wb, "Hospital")}
    rel_tags, gi_tags = set(RULES["relevant_publication_tags"]), set(RULES["gi_publication_tags"])
    inputs = []
    for k in kols:
        kid = k["KOL_ID"]
        mine = _unique_publications([p for p in pubs if p["KOL_ID"] == kid and lo <= int(to_num(p["Year"])) <= hi])
        hep = sum(1 for p in mine if p["Therapeutic_Area"] == "Hepatology")
        spec = f"{k['Primary Specialty'] or ''} {k['Sub Specialty'] or ''}".lower()
        tr = [t for t in trials if t["KOL_ID"] == kid]
        yes = lambda col: sum(1 for t in tr if str(t[col]).strip().upper() == "YES")
        soc = {}
        for key, name in (("sasl", "SASL"), ("easl", "EASL"), ("hepa", "Swiss HePa"), ("sgg", "SGG/SSG")):
            row = next((s for s in socs if s["KOL_ID"] == kid and s["Society_Name"] == name), None)
            soc[key] = {"role": row["Role"] if row else None, "active": row["Active (Y/N)"] if row else None}
        h = hosp.get(k["Hospital_ID"])
        inputs.append({
            "id": kid, "name": k["KOL_Name"], "active": str(k["Active"]).strip().upper() == "YES",
            "pub": len(mine), "rel_pub": sum(1 for p in mine if p["Therapeutic_Area"] in rel_tags), "gi_pub": sum(1 for p in mine if p["Therapeutic_Area"] in gi_tags), "hep_pub": hep,
            "liver_focus": ("hepat" in spec) or ("liver" in spec) or hep > 0,
            "psc_trials": yes("PSC_Relevant"), "chol_trials": yes("Cholestatic_Relevant"), "rare_trials": yes("Rare_Liver_Relevant"), "nuc5": yes("NUC5_Status"),
            "soc": soc,
            "congress": [{"year": c["Event_Year"], "role": c["KOL_Role"], "falk": c["Falk Event"]} for c in cong if c["KOL_ID"] == kid],
            "n5_labels": [n["New Cohort Mapped"] for n in n5s if _norm(n["KOL_Name"]) == _norm(k["KOL_Name"])],
            "hospital": ({"footfall": h["Est_Annual_Outpatients"], "hep": h["Hepatology_Dept"] == "Yes", "gi": h["GI_IBD_Dept"] == "Yes", "ercp": h["ERCP_Facility"] == "Yes",
                          "lab": h["Blood Chemistry /Laboratory"] == "Yes", "type": h["Institution_Type"], "canton": h["Canton"]} if h else None),
            "c2_role": k["Role_in_Hospital"]})
    comp = wb["Composite scoring"]
    head = [c.value for c in comp[1]]
    cached = {r[0]: dict(zip(head, r)) for r in comp.iter_rows(min_row=2, values_only=True) if r[0]}
    return inputs, cached


SASL_WORDS = {"president_or_secretary": "President", "council_member": "Council"}
C2_VOCAB = {"head_or_director": "Head / Chair", "senior_staff": "Consultant / Senior Physician", "visiting": "Visiting / independent"}
CONGRESS_ROLES = {"chair": "Chair", "faculty": "Faculty", "speaker": "Speaker", "presenter": "Presenter", "moderator": "Moderator"}


def from_gold(gold_kols: list[dict], hospitals: dict) -> list[dict]:
    inputs = []
    for k in gold_kols:
        s = k["scoring_inputs"]
        s1, s2, n1, n2, n3, n4, n5, c1, c2 = (s["S1_publications"], s["S2_trials"], s["N1_sasl"], s["N2_easl"], s["N3_swiss_gi"], s["N4_congress"], s["N5_cohort"],
                                             s["C1_hospital_tier"], s["C2_hospital_role"])
        pub = s1["total_hepatology_gi_papers"] or 0
        rel = s1["cholestatic_or_rare_liver_papers"] or 0
        hosp_text = " ".join(filter(None, [k.get("designation"), k.get("institution")])).lower()
        soc = {"sasl": {"role": SASL_WORDS.get(n1["level"]), "active": "YES" if n1["level"] != "none" else "NO"},
               "easl": ({"role": "Board", "active": "YES"} if n2["level"] == "leadership" else {"role": "Member", "active": "YES"} if n2["level"] == "committee_or_editorial"
                        else {"role": None, "active": "NO"}),
               "hepa": ({"role": "Advisory Board", "active": "YES"} if any("advisory" in r.lower() for r in (n3["swiss_hepa"] or [])) else
                        {"role": "Directory Listed", "active": "YES"} if (n3["swiss_hepa"] or []) else {"role": None, "active": "NO"}),
               "sgg": {"role": "Member", "active": "YES"} if n3["sgg_ssg_board"] else {"role": None, "active": "NO"}}
        hospital = None
        if c1.get("hospital_id") and c1["hospital_id"] in hospitals:
            h = hospitals[c1["hospital_id"]]
            hospital = {"footfall": h["annual_outpatients"], "hep": h["hepatology_dept"], "gi": h["gi_ibd_dept"], "ercp": h["ercp_facility"], "lab": h["laboratory"],
                        "type": h["institution_type"], "canton": h["canton"]}
        inputs.append({
            "id": k["kol_id"], "name": k["name"], "active": True,
            "pub": pub, "rel_pub": rel, "gi_pub": pub, "hep_pub": 0,
            "liver_focus": (k["specialty"] == "Hepatology") or rel > 0 or ("hepatolog" in hosp_text) or ("liver" in hosp_text),
            "psc_trials": s2["psc_trials_with_named_swiss_role"], "chol_trials": s2["cholestatic_or_rare_liver_trials"], "rare_trials": 0,
            "nuc5": 1 if s2["nuc_role"].startswith("confirmed") else 0,
            "soc": soc,
            "congress": [{"year": e["year"], "role": CONGRESS_ROLES.get(e["role"], ""), "falk": "Yes" if e.get("falk_event") else "No"} for e in n4["events_in_window"]],
            "n5_labels": (["Swiss PSC Cohort (Chair/Faculty/PI)"] if n5["swiss_psc_cohort"] else ["Swiss IBD Cohort"] if n5["swiss_ibd_cohort"] else []),
            "hospital": hospital, "c2_role": C2_VOCAB.get(c2["role_class"], "Not specified")})
    return inputs


COLS = ["S1", "S2", "N1", "N2", "N3", "N4", "N5", "C1", "C2"]
CACHE_KEYS = {"S1": "S1", "S2": "S2", "N1": "N1", "N2": "N2", "N3": "N3", "N4": "N4", "N5": "N5", "C1": "C1", "C2": "C2", "composite": "Composite", "rank": "Rank", "tier": "KOL_Tier"}


def clean(r):
    return {k: v for k, v in r.items() if not k.startswith("_")}


def workbook_test(path: str):
    inputs, cached = from_workbook(path)
    res = rank_all([score_kol(i) for i in inputs])
    bad = {k: [] for k in CACHE_KEYS}
    for r in res:
        c = cached[r["id"]]
        for mine, theirs in CACHE_KEYS.items():
            a, b = r[mine], c[theirs]
            ok = (round(float(a), 2) == round(float(b), 2)) if mine == "composite" else (str(a) == str(b))
            if not ok:
                bad[mine].append((r["id"], r["name"], a, b))
    print(f"KOLs tested: {len(res)}")
    for k, v in bad.items():
        print(f"  {k:9} matches {len(res) - len(v):3}/{len(res)}", "" if not v else f"  e.g. {v[:3]}")
    return bad


def score():
    gold = config.read_json(config.GOLD_DIR / "kols.json")
    hospitals, _ = hosp.load()
    inputs = from_gold(gold["kols"], hospitals)
    res = rank_all([score_kol(i) for i in inputs])
    by_id = {k["kol_id"]: k for k in gold["kols"]}
    out = []
    for r in res:
        k = by_id[r["id"]]
        out.append({**clean(r), "specialty": k["specialty"], "hospital": k["scoring_inputs"]["C1_hospital_tier"].get("hospital_name"), "verification": k["verification"]["grade"]})
    config.save_json(config.GOLD_DIR / "scores.json", {"rules": "workbook formulas (data/inputs/project.json, scoring_rules)", "kols": out})
    return out


def selftest():
    base = {"id": "T", "name": "T", "active": True, "pub": 0, "rel_pub": 0, "gi_pub": 0, "hep_pub": 0, "liver_focus": False, "psc_trials": 0, "chol_trials": 0,
            "rare_trials": 0, "nuc5": 0, "soc": {}, "congress": [], "n5_labels": [], "hospital": None, "c2_role": ""}
    make = lambda **kw: {**base, **kw}
    assert s1(make(pub=5, rel_pub=1)) == 3 and s1(make(pub=5, gi_pub=5, liver_focus=True)) == 2 and s1(make(pub=4, rel_pub=3)) == 1
    assert s2(make(nuc5=1)) == 3 and s2(make(psc_trials=2)) == 3 and s2(make(psc_trials=1)) == 2 and s2(make(chol_trials=1)) == 2 and s2(make()) == 1
    assert n1(make(soc={"sasl": {"role": "Council", "active": "YES"}})) == 3 and n1(make(soc={"sasl": {"role": "Past President", "active": "NO"}})) == 2
    assert n1(make(soc={"sasl": {"role": "Member", "active": "YES"}})) == 2 and n1(make(soc={"sasl": {"role": "Member", "active": "NO"}})) == 1
    assert n3(make(soc={"hepa": {"role": "Advisory Board", "active": "YES"}})) == 3 and n3(make(soc={"hepa": {"role": "Directory Listed", "active": "YES"}})) == 2
    assert n4(make(congress=[{"year": 2025, "role": "Speaker", "falk": "Yes"}])) == 3 and n4(make(congress=[{"year": 2025, "role": "Speaker", "falk": "No"}])) == 2
    assert n4(make(congress=[{"year": 2025, "role": "Moderator", "falk": "No"}])) == 1 and n4(make(congress=[{"year": 2022, "role": "Chair", "falk": "No"}])) == 1
    r = score_kol(make(pub=9, rel_pub=1, psc_trials=1, soc={"sasl": {"role": "Council", "active": "YES"}, "hepa": {"role": "Directory Listed", "active": "YES"}},
                       congress=[{"year": 2025, "role": "Chair", "falk": "No"}], n5_labels=["Swiss PSC Cohort (Chair/Faculty/PI)"], c2_role="Head / Chair",
                       hospital={"footfall": 700000, "hep": True, "gi": True, "ercp": True, "lab": True, "type": "University / tertiary hospital", "canton": "ZH"}))
    assert (r["S1"], r["S2"], r["N1"], r["N3"], r["N4"], r["N5"], r["C1"], r["C2"]) == (3, 2, 3, 2, 3, 3, 3, 3)
    assert r["composite"] == round(0.35 * 2.5 + 0.35 * (3 + 1 + 2 + 3 + 3) / 5 + 0.30 * 3, 3)
    assert [x["rank"] for x in rank_all([score_kol(make(id="A", name="A")), score_kol(make(id="B", name="B"))])] == [1, 1]
    print("engine rule checks: all passed")


def run():
    out = score()
    print(f"scored {len(out)} KOLs")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        selftest()
        if len(sys.argv) > 2:
            workbook_test(sys.argv[2])
    else:
        run()
