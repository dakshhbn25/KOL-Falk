import re
import sys
from collections import Counter
from pathlib import Path

import openpyxl

from scripts import config
from scripts.common import _word, fold, parse_person_name
from scripts.config import read_json, save_json
from scripts.gold.verification import page_text
from scripts.bronze.s1_publications import PubMedAuthorsConnector
from scripts.gold.scores import score_kol
from scripts import hospitals as hosp

DEFAULT_WB = Path.home() / "Downloads" / "PSC_KOL_Composite_Scoring_Aggressive_Tiering.xlsx"
VARIANTS = {"KOL_006": "Andreas E Kremer", "KOL_043": "Joachim C. Mertens", "KOL_053": "Markus H Heim", "KOL_076": "Stephan R Vavricka", "KOL_086": "Valerie A McLin"}
SCOPE = {
    "KOL_007": "Hepatobiliary surgeon (Inselspital): surgeons are outside the target specialties (recorded review decision).",
    "KOL_009": "Medical oncologist (CHUV clinical oncology department; workbook sub-specialty Pancreatic Oncology): oncology is outside the pre-malignancy PSC scope. Her own sources do verify her, so this is a scope exclusion, not an evidence gap.",
    "KOL_054": "Oncology (hepatobiliary) per the workbook: outside the target specialties.",
    "KOL_065": "Nursing science / advanced practice nurse per the workbook: not a physician KOL.",
    "KOL_068": "Oncology (hepatobiliary) per the workbook: outside the target specialties.",
    "KOL_080": "Oncology (hepatobiliary) per the workbook: outside the target specialties.",
    "KOL_084": "Oncology (hepatobiliary) per the workbook: outside the target specialties.",
}
WORKBOOK_DEPENDENT = {"profile_pages", "events_pages"}


def toks(name):
    return [fold(x).strip(".").replace("-", " ").lower() for x in parse_person_name(name)["full_name"].split()]


def norm(name):
    return " ".join(toks(name)).replace("ue", "u").replace("oe", "o").replace("ae", "a")


SHEETS = {
    "Network_Societies": ("KOL_ID", "Source", "society"), "Congress-Event": ("KOL_ID", "Source_URL", "congress"),
    "N5 swiss cohort study": ("KOL_ID", "Source_URL", "cohort"), "Clinical Trials": ("KOL_ID", "Evidence_Source", "registry"),
}


def rows(wb, name):
    r = list(wb[name].iter_rows(values_only=True))
    return [dict(zip(r[0], x)) for x in r[1:] if x[0]]


def names_on(text: str | None, name: str) -> bool:
    if not text:
        return False
    w = [fold(x).strip(".") for x in parse_person_name(name)["full_name"].replace("-", " ").split()]
    return any(_word(s, text) for s in w[1:]) and (_word(w[0], text) or f" {w[0][:1]}." in text or f" {w[0][:1]} " in text)


def live_pages(wb, wid, name, cache):
    urls = set()
    for sheet, (idc, urlc, _) in SHEETS.items():
        for r in rows(wb, sheet):
            if r[idc] == wid:
                urls |= {clean_url(u) for u in str(r[urlc] or "").replace(";", " ").split() if u.startswith("http") and "doi.org" not in u}
    for r in rows(wb, "KOL"):
        if r["KOL_ID"] == wid and str(r["Profile link"] or "").startswith("http"):
            urls.add(str(r["Profile link"]))
    readable = named = 0
    for u in sorted(urls):
        t = page_text(u, cache)
        if t:
            readable += 1
            named += bool(names_on(t, name))
    return len(urls), readable, named


def profile_status(wid, wb):
    import requests
    for r in list(wb["KOL"].iter_rows(values_only=True))[1:]:
        if r[0] == wid:
            u = dict(zip([c.value for c in wb["KOL"][1]], r))["Profile link"]
            if not str(u or "").startswith("http"):
                return "no link"
            try:
                return requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=30).status_code
            except Exception:
                return "unreachable"
    return None


def workbook_listed_papers(wb, wid, name, conn, cache):
    r = list(wb["Publications"].iter_rows(values_only=True))
    rows = [dict(zip(r[0], x)) for x in r[1:] if x[0]]
    mine, seen = [], set()
    for x in rows:
        if x["KOL_ID"] != wid:
            continue
        yr = int(re.sub(r"\D", "", str(x["Year"]))[:4] or 0)
        key = str(x.get("PMID") or x.get("DOI") or x.get("Publication_Title"))
        if 2016 <= yr <= 2026 and key not in seen:
            seen.add(key)
            mine.append(x)
    pm = [str(x["PMID"]).strip() for x in mine if str(x.get("PMID") or "").strip().isdigit()]
    conn.read_papers(pm, cache)
    ident = conn.identity(name)
    ok = sum(1 for p_ in pm if conn.is_theirs(cache[p_], ident))
    return {"workbook_lists_papers_2016_2026": len(mine), "workbook_papers_verified": ok, "workbook_papers_without_pmid": len(mine) - len(pm)}


def clean_url(u: str) -> str:
    return u.replace("\\.", ".").rstrip(";.,")


def verified_inputs(wb, wid, name, cache, res, hospitals):
    sheet = {n: rows(wb, n) for n in ("KOL", "Network_Societies", "Congress-Event", "N5 swiss cohort study", "Clinical Trials")}
    kol = next(r for r in sheet["KOL"] if r["KOL_ID"] == wid)
    claims = []

    cur = config.review()["verification"].get("reference_current_role", {}).get(name)
    society_words = {"SASL": r"\bSASL\b|Swiss Association for the Study of the Liver", "EASL": r"\bEASL\b|European Association for the Study of the Liver",
                     "Swiss HePa": r"swiss hepa\b|hepatitis schweiz", "SGG/SSG": r"\bSGG|\bSSG|Schweizerische Gesellschaft f.r Gastroenterologie"}

    generic = {"annual", "meeting", "congress", "swiss", "society", "international", "study", "cohort", "event", "symposium", "update", "forum", "world", "course"}

    def tokens(s):
        return [w for w in re.findall(r"[a-z0-9]{3,}", fold(s)) if w not in generic and not w.isdigit()]

    def must_for(kind, text, row):
        if kind == "society":
            return society_words.get(text.split(":")[0])
        if kind == "congress":
            tk = tokens(row["Congress_Name"])
            return "(" + "|".join(re.escape(t) for t in tk) + ")" if tk and row.get("Event_Year") else None
        if kind == "trial":
            m = re.search(r"NCT\d{8}|\d{4}-\d{6}-\d{2}", str(row["Trial_ID"]))
            if m:
                return re.escape(m.group(0).lower())
            tk = [t for t in tokens(row["Trial_ID"]) if t not in ("not", "publicly", "confirmed", "registry", "identified")]
            return "(" + "|".join(re.escape(t) for t in tk) + ")" if tk else None
        if kind == "cohort":
            tk = [t for t in tokens(row["Cohort_Name"]) if t not in ("registry",)]
            return "(" + "|".join(re.escape(t) for t in tk) + ")" if tk else None
        return ""

    def check(kind, text, url, row=None):
        u = clean_url(str(url or "").split()[0]) if url else ""
        must = must_for(kind, text, row or {})
        t = page_text(u, cache) if u.startswith("http") else None
        hit = re.search(must, t, re.I) if (t and must) else None
        ok = bool(t) and names_on(t, name) and (must == "" or bool(hit))
        if kind == "congress" and ok and row and row.get("Event_Year"):
            ok = str(row["Event_Year"])[:4] in t
        if not ok and kind == "society" and isinstance(cur, dict) and cur.get("read"):
            t2 = page_text(cur["url"], cache) or ""
            hit = re.search(society_words.get(text.split(":")[0], "$^"), t2, re.I)
            if names_on(t2, name) and hit:
                ok, u, t = True, cur["url"], t2
        ev = t[max(0, hit.start() - 90):hit.end() + 90] if (ok and hit) else None
        claims.append({"kind": kind, "claim": text, "url": u or None, "verified": ok, "evidence": ev})
        return ok

    soc = {}
    for key, label in (("sasl", "SASL"), ("easl", "EASL"), ("hepa", "Swiss HePa"), ("sgg", "SGG/SSG")):
        row = next((x for x in sheet["Network_Societies"] if x["KOL_ID"] == wid and x["Society_Name"] == label), None)
        soc[key] = {"role": row["Role"] if row and check("society", f"{label}: {row['Role']}", row["Source"], row) else None,
                    "active": row["Active (Y/N)"] if row else None}
    congress = [{"year": c["Event_Year"], "role": c["KOL_Role"], "falk": c["Falk Event"]} for c in sheet["Congress-Event"]
                if c["KOL_ID"] == wid and check("congress", f"{c['Congress_Name']} {c['Event_Year']}: {c['KOL_Role']}", c["Source_URL"], c)]
    n5 = [n["New Cohort Mapped"] for n in sheet["N5 swiss cohort study"] if norm(n["KOL_Name"]) == norm(name) and check("cohort", str(n["Cohort_Name"]), n["Source_URL"], n)]
    trials = [t for t in sheet["Clinical Trials"] if t["KOL_ID"] == wid and check("trial", str(t["Trial_ID"]), t["Evidence_Source"], t)]
    yes = lambda col: sum(1 for t in trials if str(t[col]).strip().upper() == "YES")
    profile_ok = check("profile", f"{kol['Role_in_Hospital']} at {kol['Primary Institute/Hospital']}", kol["Profile link"])
    if not profile_ok and isinstance(cur, dict) and cur.get("read"):
        claims.append({"kind": "profile", "claim": cur["role"], "url": cur["url"], "verified": True, "checked": "browser"})
        profile_ok = True
    h = hospitals.get(kol["Hospital_ID"]) if profile_ok else None
    pub = len(res["hep"])
    rel = len(res["chol"])
    spec = f"{kol['Primary Specialty'] or ''} {kol['Sub Specialty'] or ''}".lower()
    inp = {"id": wid, "name": name, "active": True, "pub": pub, "rel_pub": rel, "gi_pub": pub, "hep_pub": 0, "liver_focus": ("hepat" in spec) or ("liver" in spec) or rel > 0,
           "psc_trials": yes("PSC_Relevant"), "chol_trials": yes("Cholestatic_Relevant"), "rare_trials": yes("Rare_Liver_Relevant"), "nuc5": yes("NUC5_Status"),
           "soc": soc, "congress": congress, "n5_labels": n5,
           "hospital": ({"footfall": h["annual_outpatients"], "hep": h["hepatology_dept"], "gi": h["gi_ibd_dept"], "ercp": h["ercp_facility"], "lab": h["laboratory"],
                         "type": h["institution_type"], "canton": h["canton"]} if h else None),
           "c2_role": kol["Role_in_Hospital"] if profile_ok else "Not specified"}
    return inp, claims


def run(path=None):
    path = path or DEFAULT_WB
    wb = openpyxl.load_workbook(path, data_only=True)
    r = list(wb["KOL"].iter_rows(values_only=True))
    W = [dict(zip(r[0], x)) for x in r[1:] if x[0]]
    assert len(W) == len({w["KOL_ID"] for w in W}), "duplicate workbook ids"
    comp = {x[0]: dict(zip([c.value for c in wb["Composite scoring"][1]], x)) for x in wb["Composite scoring"].iter_rows(min_row=2, values_only=True) if x[0]}
    gold = read_json(config.GOLD_DIR / "kols.json")
    ours = gold["kols"]
    by_norm = {norm(k["name"]): k for k in ours}
    by_name = {k["name"]: k for k in ours}
    short = read_json(config.GOLD_DIR / "shortlist.json")["shortlist"]
    shortlisted = {x["name"] for x in short}
    from scripts.common import keyset
    pool = {}
    for b in ("network_only", "needs_review", "not_in_list"):
        for x in gold.get(b, []):
            if x.get("name"):
                pool.setdefault(b, []).append(x)

    page_cache, paper_cache = {}, {}
    old_path = config.GOLD_DIR / "reference_check.json"
    prev_pages = {x["wb_id"]: x for x in read_json(old_path)["reference_only"]} if old_path.exists() else {}
    matched, ref_only, used = [], [], set()
    for w in W:
        k = by_name[VARIANTS[w["KOL_ID"]]] if w["KOL_ID"] in VARIANTS else by_norm.get(norm(w["KOL_Name"]))
        base = {"wb_id": w["KOL_ID"], "wb_name": w["KOL_Name"], "wb_specialty": (w["Primary Specialty"] or "").strip(), "wb_hospital": w["Primary Institute/Hospital"], "wb_active": w["Active"],
                "wb_tier": (comp.get(w["KOL_ID"]) or {}).get("KOL_Tier"), "wb_composite": (comp.get(w["KOL_ID"]) or {}).get("Composite")}
        if k:
            assert k["kol_id"] not in used, "one of our KOLs matched two workbook rows: " + k["name"]
            used.add(k["kol_id"])
            own = sorted(set(k["sources"]) - WORKBOOK_DEPENDENT)
            matched.append({**base, "our_name": k["name"], "our_id": k["kol_id"], "our_sources": k["sources"], "independent_sources": own, "shortlisted": k["name"] in shortlisted,
                            "name_match": "spelling variant, confirmed" if w["KOL_ID"] in VARIANTS else "exact"})
        else:
            ref_only.append(base)
    ours_only = [{"our_id": k["kol_id"], "our_name": k["name"], "sources": k["sources"], "grade": k["verification"]["grade"], "shortlisted": k["name"] in shortlisted,
                  "hospital": (k.get("hospital_route") or {}).get("hospital")} for k in ours if k["kol_id"] not in used]
    assert len(matched) + len(ref_only) == len(W) and len(matched) + len(ours_only) == len(ours)

    conn = PubMedAuthorsConnector(config.load_project())
    hospitals, _ = hosp.load()
    claim_cache = {}
    for p in ref_only:
        res = conn.count_for(p["wb_name"], None, "", paper_cache)
        p["pubmed_hepatology_gi_live"] = len(res["hep"])
        p["pubmed_homonyms_rejected"] = res["rejected"]
        p.update(workbook_listed_papers(wb, p["wb_id"], p["wb_name"], conn, paper_cache))
        vin, claims = verified_inputs(wb, p["wb_id"], p["wb_name"], claim_cache, res, hospitals)
        vs = score_kol(vin)
        p["verified_scores"] = {k: vs[k] for k in ("S1", "S2", "N1", "N2", "N3", "N4", "N5", "C1", "C2")}
        p["verified_composite"], p["verified_tier"] = vs["composite"], vs["tier"]
        p["claims"] = claims
        prev_p = prev_pages.get(p["wb_id"])
        tried, readable, named = live_pages(wb, p["wb_id"], p["wb_name"], page_cache)
        p["cited_pages_checked"], p["cited_pages_readable"], p["cited_pages_naming_them"] = tried, readable, named
        p["own_profile_link_status"] = prev_p["own_profile_link_status"] if prev_p and prev_p.get("own_profile_link_status") is not None else profile_status(p["wb_id"], wb)
        ks = keyset(p["wb_name"])
        hit = next(((b, x) for b, xs in pool.items() for x in xs if ks & keyset(x["name"]) and norm(x["name"].split()[-1]) == norm(p["wb_name"].split()[-1])), None)
        p["in_our_data"] = f"{hit[0]} ({', '.join(hit[1].get('sources') or [])})" if hit else "not found by any of our sources"
        p["our_bucket"] = hit[0] if hit else None
        p["our_sources"] = (hit[1].get("sources") or []) if hit else []
        n = p["pubmed_hepatology_gi_live"]
        if p["wb_id"] in SCOPE:
            p["reason_category"], p["reason"] = "Outside project scope (surgeon, oncologist or nurse)", SCOPE[p["wb_id"]]
        elif p["wb_active"] == "No":
            p["reason_category"] = "Marked inactive in the reference workbook"
            p["reason"] = "The reference workbook itself marks this person Active = No."
            if p["our_bucket"] == "not_in_list":
                p["reason"] += " Our data also shows only an older affiliation."
        else:
            trace = {"network_only": "Our scraped sources found only the workbook's own profile page (read live) and no society, trial or congress evidence for them.",
                     "not_in_list": "Our only trace is an older PubMed affiliation (not current).",
                     "needs_review": "Our only trace is a partial one that could not be verified.",
                     None: "None of our sources (PubMed, ClinicalTrials.gov, SASL, SGG, congress and society pages) returned this person."}[p["our_bucket"]]
            cur = config.review()["verification"].get("reference_current_role", {}).get(p["wb_name"])
            named, readable, tried = p["cited_pages_naming_them"], p["cited_pages_readable"], p["cited_pages_checked"]
            pages = ""
            if tried:
                pages = f" Of the {tried} pages the workbook cites for them, {readable} could be read and {named} of those name the person."
            if p["own_profile_link_status"] in (404, 410):
                pages += " The workbook's own profile link for them no longer exists (HTTP 404)."
            if n < 5:
                papers = f" Only {n} Swiss hepatology/GI paper{'s' if n != 1 else ''} in 2016-2026 (the Scoring Guide's publication threshold is 5)."
            else:
                papers = f" They do have {n} Swiss hepatology/GI papers in 2016-2026" + ("." if isinstance(cur, dict) and cur.get("read") else ", but no current role could be confirmed.")
            listed = f" The workbook lists {p['workbook_lists_papers_2016_2026']} papers for them in 2016-2026; {p['workbook_papers_verified']} check out on PubMed (their name, Swiss affiliation)."
            gone = p["own_profile_link_status"] in (404, 410)
            if gone and isinstance(cur, dict):
                pages += f" Current role {'confirmed' if cur['read'] else 'listed but not verifiable'}: {cur['role']} ({cur['url']})."
            p["reason_category"] = ("Current role listed but not verifiable (reference profile page is gone)" if gone and isinstance(cur, dict) and not cur["read"]
                                    else "No current role found (workbook's own profile page is gone)" if gone and not cur else "Not enough verifiable activity")
            p["reason"] = f"{trace}{pages}{papers}{listed}"
    top35 = {w for w, rk in sorted(((x[0], x[1]) for x in ((rw[0], rw[19]) for rw in wb["Composite scoring"].iter_rows(min_row=2, values_only=True) if rw[0] and rw[19])), key=lambda t: t[1])[:35]}
    marked = any(isinstance(c.value, str) and re.search(r"top\s*-?35|shortlist", c.value, re.I) for ws_ in wb for row in ws_.iter_rows() for c in row)
    summary = {
        "workbook_kols": len(W), "workbook_active_yes": sum(1 for w in W if w["Active"] == "Yes"), "workbook_active_no": sum(1 for w in W if w["Active"] == "No"),
        "our_kols": len(ours), "in_both": len(matched), "in_both_exact_name": sum(1 for m in matched if m["name_match"] == "exact"), "in_both_spelling_variant": sum(1 for m in matched if m["name_match"] != "exact"),
        "in_both_shortlisted": sum(1 for m in matched if m["shortlisted"]),
        "in_both_found_by_our_own_sources": sum(1 for m in matched if m["independent_sources"]),
        "in_both_only_via_workbook_pointed_pages": sum(1 for m in matched if not m["independent_sources"]),
        "reference_only": len(ref_only), "reference_only_by_reason": dict(Counter(p["reason_category"] for p in ref_only)),
        "ours_only_new": len(ours_only), "ours_only_shortlisted": sum(1 for o in ours_only if o["shortlisted"]),
        "shortlisted_total": len(shortlisted), "reference_has_marked_shortlist": marked, "shortlisted_in_reference_top35_by_rank": sum(1 for m in matched if m["shortlisted"] and m["wb_id"] in top35), "shortlisted_in_workbook": sum(1 for m in matched if m["shortlisted"])}
    save_json(config.GOLD_DIR / "reference_check.json", {"summary": summary, "matched": matched, "reference_only": ref_only, "ours_only": ours_only})
    return summary, matched, ref_only, ours_only


if __name__ == "__main__":
    s, m, r, o = run(sys.argv[1] if len(sys.argv) > 1 else str(DEFAULT_WB))
    for k, v in s.items():
        print(k, ":", v)
