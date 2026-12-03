import logging
import re
import subprocess
from collections import Counter
from datetime import datetime
from functools import lru_cache

from scripts import config
from scripts.common import alnum, classify_role, find_roles, fold
from scripts.identity import classify, dedupe, load_identity_review, load_spec
from scripts.config import save_json
from scripts import hospitals as hosp

log = logging.getLogger(__name__)
SOURCES = ("pubmed", "clinicaltrials", "sasl", "sgg", "sibdc", "congress", "swisshepa_docs", "profile_pages", "easl", "swisshepa_directory", "falk_foundation", "ssai", "events_pages")
STATUS = {"strong": "verified_current_affiliation", "partial": "partially_verified",
          "old": "historical_affiliation", "none": "no_confirmed_affiliation"}
WB_AXIS = {"Hepatology": "Hepatology", "Gastroenterology": "GI/IBD", "Interventional": "Interventional ERCP"}
CLINICAL_TYPES = ("cohort", "trial", "sasl_study", "sasl_center_head", "society_role", "cohort_role", "congress_role", "profile_page")


GENERIC = re.compile(r"^(info|secretariat|sekretariat|secretar|contact|kontakt|gastro|gastroenterologie|hepatologie|epatologia|lugano|praxis|"
                     r"empfang|office|mail|admin|service|sasl|studien|study|anmeldung|zuweisung|sprechstunde|direktion)", re.I)
HEALTH_DOMAINS = ("usz.ch", "uzh.ch", "clarunis.ch", "usb.ch", "unibas.ch", "insel.ch", "unibe.ch", "hug.ch", "unige.ch", "chuv.ch",
                  "unil.ch", "kssg.ch", "h-och.ch", "luks.ch", "ksw.ch", "ksa.ch", "ksbl.ch", "ksgr.ch", "eoc.ch", "usi.ch", "hin.ch",
                  "rhne.ch", "hopitalvs.ch", "h-fr.ch", "unifr.ch", "stadtspital.ch", "kispi.uzh.ch", "ukbb.ch", "swissmedical.net",
                  "hirslanden.ch", "epatocentro.ch", "moncucco.ch", "affidea.ch", "ente.ospedaliero", "unisante.ch", "bluewin.ch",
                  "stadt-zuerich.ch", "sanacare.ch", "lindenhofgruppe.ch", "spitalthurgau.ch", "stgag.ch", "hopitalduvalais.ch",
                  "gastrogeb.ch", "la-tour.ch", "clinique-lacolline.ch", "bethanien.ch", "zgh.ch", "sro.ch", "solothurnerspitaeler.ch",
                  "ethz.ch", "empa.ch", "fmh.ch", "ismett.ch")


@lru_cache(maxsize=None)
def has_mail_servers(domain: str) -> bool:
    try:
        out = subprocess.run(["nslookup", "-type=MX", domain], capture_output=True, text=True, timeout=15).stdout.lower()
    except Exception:
        return False
    return "mail exchanger" in out


FREE_MAIL = ("gmail.com", "googlemail.com", "hotmail.com", "hotmail.ch", "outlook.com", "yahoo.com", "gmx.ch", "gmx.net", "bluewin.ch",
             "sunrise.ch", "icloud.com", "protonmail.com", "me.com", "live.com")


def domain_ok(domain: str) -> bool:
    d = domain.lower()
    if d in FREE_MAIL:
        return False
    return any(d == h or d.endswith("." + h) for h in HEALTH_DOMAINS) or d.endswith(".ch")


def is_department(email: str, surnames: list[str]) -> bool:
    local = fold(email.split("@")[0])
    return bool(GENERIC.match(local)) and not any(s in local for s in surnames)


def choose_email(name: str, candidates: list[dict]) -> tuple[str | None, str | None, list[dict]]:
    surnames = [fold(w).strip(".").replace("ue", "u") for w in name.replace("-", " ").split()[1:]]
    surnames += [fold(w).strip(".") for w in name.replace("-", " ").split()[1:]]
    best, status, rejected = None, None, []
    for c in candidates:
        e = (c["email"] or "").strip().lower()
        if "@" not in e:
            continue
        dom = e.split("@")[1]
        if c["origin"] == "curated_workbook":
            rejected.append({**c, "reason": "workbook email is unverified"})
        elif is_department(e, surnames):
            rejected.append({**c, "reason": "department mailbox, not the person"})
        elif c["origin"] == "clinicaltrials" and not any(sn in fold(e.split("@")[0]) for sn in surnames):
            rejected.append({**c, "reason": "registry contact address does not carry the person's name"})
        elif not domain_ok(dom):
            rejected.append({**c, "reason": "domain not a recognised Swiss health/university domain"})
        elif not has_mail_servers(dom):
            rejected.append({**c, "reason": "domain has no mail servers"})
        else:
            rank = 0 if c["origin"] in ("sasl", "sibdc", "swisshepa_docs", "swisshepa_directory", "hospital_team_page", "congress") else 1
            st = "published_on_current_page" if rank == 0 else "published_in_registry_may_be_old"
            if best is None or rank < (0 if status == "published_on_current_page" else 1):
                best, status = e, st
    return best, status, rejected


def hospital_route(hospital: dict, team_roles: list[dict], department_emails: list[str]) -> dict:
    page = next((r["page_url"] for r in team_roles if r.get("page_url") and r.get("hospital_id")), None)
    return {"hospital": hospital.get("hospital_name"), "hospital_website": hospital.get("hospital_url"),
            "department_page": page, "department_email": department_emails[0] if department_emails else None,
            "how": "Approach through the hospital department / medical secretariat; use the published personal email only as a cc."
            if hospital.get("hospital_id") else "Hospital not in client table: find the institution's department secretariat before outreach."}


def assess_presence(evidence: list[dict], policy: dict, this_year: int) -> tuple[str, list[str]]:
    cutoff = this_year - policy["recent_publication_years"]
    strong, partial, old = [], [], []
    swiss_papers = [e for e in evidence if e["type"] == "paper" and e["swiss_affiliation"]]
    recent = [e for e in swiss_papers if (e["year"] or 0) >= cutoff]
    older = [e for e in swiss_papers if (e["year"] or 0) < cutoff]
    for e in evidence:
        t = e["type"]
        if t == "sasl_center_head":
            strong.append("listed by SASL as a Swiss centre head")
        elif t == "society_role":
            strong.append(f"{e['role']} - {e['organisation']} (named on the society page)")
        elif t in ("trial", "cohort", "cohort_role"):
            label = e["role"].replace("_", " ") + f" on {e['id']}"
            (strong if e.get("swiss_contact") else partial).append(label + (" with Swiss contact details" if e.get("swiss_contact") else ""))
        elif t == "profile_page":
            strong.append("named on a public hospital/society profile page")
        elif t == "sasl_study":
            partial.append(f"principal investigator of {e['id']}")
        elif t == "congress_role":
            partial.append(f"{e['role']} at {e['event']} {e['year']} (Swiss city listed)")
    if len(recent) >= policy["min_recent_papers_for_verified"]:
        strong.append(f"{len(recent)} papers since {cutoff} with a Swiss affiliation")
    elif recent:
        partial.append(f"{len(recent)} paper since {cutoff} with a Swiss affiliation")
    if older:
        old.append(f"{len(older)} older paper(s) with a Swiss affiliation")
    if strong:
        return "strong", sorted(set(strong))
    if partial:
        return "partial", sorted(set(partial))
    if old:
        return "old", old
    return "none", []


def decide_tier(presence: str, cls: dict, evidence: list[dict], psc_papers: int, relevant: bool,
                adjacent_only: bool, policy: dict) -> str:
    if cls["label"].startswith("out_of_scope"):
        return "out_of_scope"
    if presence in ("old", "none"):
        return "not_current"
    if not relevant:
        return "network_only"
    clinical = cls["axis"] is not None or any(e["type"] in CLINICAL_TYPES for e in evidence)
    if clinical:
        tier = "confirmed" if presence == "strong" else "probable"
        return "probable" if (adjacent_only and tier == "confirmed") else tier
    return "needs_review" if psc_papers >= policy["review_min_psc_papers"] else "research_only"


def role_class(text: str | None) -> str | None:
    t = (text or "").lower()
    if re.search(r"chefarzt|chef de service|médecin-chef|medecin-chef|primari|direktor|director|head|chair", t):
        return "head_or_director"
    if re.search(r"leitender|oberarzt|senior|consultant", t):
        return "senior_staff"
    return None


def union_count(author_pass: dict | None, key: str, known_psc: list[dict]) -> int | None:
    if not author_pass:
        return None
    ids = author_pass[f"{key}_pmids" if key == "hepatology_gi" else "cholestatic_rare_liver_pmids"]
    count = author_pass["hepatology_gi_papers" if key == "hepatology_gi" else "cholestatic_rare_liver_papers"]
    if count > len(ids):
        return count
    return count + len({e["id"] for e in known_psc} - set(ids))


def c2_block(head: dict | None, team_roles: list[dict], pdl: dict | None = None) -> dict:
    order = {"head_or_director": 0, "senior_staff": 1, "visiting": 2}
    cands = []
    if head:
        cands.append({"role_text": head["contact_role"], "role_class": role_class(head["contact_role"]),
                      "source": "sasl_centre_list", "url": head["url"]})
    cands += [{"role_text": r["role_text"], "role_class": r["role_class"], "source": "hospital_team_page",
               "url": r["page_url"]} for r in team_roles if r["role_class"]]
    if pdl and pdl.get("job_title") and classify_role(pdl["job_title"]):
        cands.append({"role_text": pdl["job_title"], "role_class": classify_role(pdl["job_title"]), "source": "pdl_profile", "url": None})
    cands = [c for c in cands if c["role_class"]]
    if not cands:
        return {"role_text": head["contact_role"] if head else None, "role_class": None,
                "evidence_status": "not_collected" if not team_roles else "found_on_team_page_without_clear_role",
                "urls": sorted({r["page_url"] for r in team_roles})}
    best = min(cands, key=lambda c: order[c["role_class"]])
    return {"role_text": best["role_text"], "role_class": best["role_class"],
            "evidence_status": "from_" + best["source"], "urls": [best["url"]] if best["url"] else []}


def scoring_inputs(evidence: list[dict], windows: dict, head: dict | None, nuc_checked: list[str],
                   hospital: dict, author_pass: dict | None, team_roles: list[dict], pdl: dict | None = None) -> dict:
    p_lo, p_hi = windows["publications"]
    c_lo, c_hi = windows["congress"]
    papers = [e for e in evidence if e["type"] == "paper" and e["psc_specific"]]
    in_window = [e for e in papers if e["year"] and p_lo <= e["year"] <= p_hi]
    sasl = [e for e in evidence if e["type"] == "society_role" and e["organisation"] == "SASL"]
    sgg = [e for e in evidence if e["type"] == "society_role" and e["organisation"] == "SGG-SSG"]
    hepa = [e for e in evidence if e["type"] == "society_role" and e["organisation"] == "Swiss HePa"]
    easl = [e for e in evidence if e["type"] == "society_role" and e["organisation"] == "EASL"]
    nuc5 = [e for e in evidence if e.get("nuc5")]
    events = [e for e in evidence if e["type"] == "congress_role" and e["year"] and c_lo <= e["year"] <= c_hi]
    psc_coh = [e for e in evidence if e["type"] in ("cohort", "sasl_study") and e["psc_specific"]]
    ibd_coh = [e for e in evidence if e["type"] == "cohort_role"]

    def level(roles):
        if any(r in ("President", "Secretary/Treasurer") for r in roles):
            return "president_or_secretary"
        return "council_member" if roles else "none"

    return {
        "S1_publications": {
            "psc_papers_in_window": len(in_window), "window": [p_lo, p_hi],
            "first_or_last_author": sum(1 for e in in_window if e["role"] in ("first_author", "last_author")),
            "total_hepatology_gi_papers": union_count(author_pass, "hepatology_gi", in_window),
            "cholestatic_or_rare_liver_papers": union_count(author_pass, "cholestatic_rare_liver", in_window),
            "author_query_url": author_pass["source_url"] if author_pass else None,
            "evidence_status": "author_level_pass_done_homonyms_possible" if author_pass else "psc_papers_only_author_level_pass_pending"},
        "S2_trials": {
            "psc_trials_with_named_swiss_role": len({e["id"] for e in evidence if e["type"] in ("trial", "cohort") and e["psc_specific"] and (str(e["id"]).startswith("NCT") or e.get("nuc5"))}),
            "nuc_trials_checked": nuc_checked,
            "nuc_role": "confirmed_swiss_investigator" if nuc5 else "none_found_in_registry_or_swiss_notice",
            "nuc_source_urls": sorted({e["url"] for e in nuc5}),
            "cholestatic_or_rare_liver_trials": len({e["id"] for e in evidence if e["type"] in ("trial", "cohort")
                                                     and e.get("category") in ("cholestatic", "rare_liver")}),
            "cholestatic_rare_liver_trial_ids": sorted({e["id"] for e in evidence if e["type"] in ("trial", "cohort")
                                                        and e.get("category") in ("cholestatic", "rare_liver")})},
        "N1_sasl": {"level": level([e["role"] for e in sasl]), "evidence_status": "named_on_society_page" if sasl else "not_on_current_council",
                    "urls": sorted({e["url"] for e in sasl})},
        "N2_easl": {"level": ("leadership" if any(e["level"] == "governing" for e in easl) else "committee_or_editorial" if easl else "none"),
                    "roles": [e["role"] for e in easl] or None,
                    "evidence_status": "named_on_easl_leadership_page" if easl else "not_on_easl_leadership_page_membership_list_not_public",
                    "urls": sorted({e["url"] for e in easl})},
        "N3_swiss_gi": {"sgg_ssg_board": [e["role"] for e in sgg] or None, "swiss_hepa": [e["role"] for e in hepa] or None,
                        "evidence_status": "named_on_society_page" if (sgg or hepa) else "not_on_sgg_board_or_swiss_hepa_report",
                        "urls": sorted({e["url"] for e in sgg + hepa})},
        "N4_congress": {"events_in_window": [{"event": e["event"], "year": e["year"], "role": e["role"], "title": e["title"],
                                              "falk_event": e["falk_event"]} for e in events],
                        "window": [c_lo, c_hi], "falk_event_roles": [e["role"] for e in events if e.get("falk_event")],
                        "highest_role": "chair" if any(e["role"] == "chair" for e in events)
                        else ("speaker_or_presenter" if events else "none")},
        "N5_cohort": {"swiss_psc_cohort": [{"id": e["id"], "title": e["title"], "role": e["role"]} for e in psc_coh],
                      "swiss_ibd_cohort": [{"cohort": e["cohort"], "role": e["role"], "title": e["title"]} for e in ibd_coh]},
        "C1_hospital_tier": hospital,
        "C2_hospital_role": c2_block(head, team_roles, pdl),
    }


def freshness(evidence: list[dict], sources: list[str], team_roles: list[dict], pdl: dict | None, collected: dict, web_review: bool = False,
              latest_paper: dict | None = None) -> dict:
    years = [e["year"] for e in evidence if e.get("year")]
    live = bool(team_roles) or bool(pdl) or any(e["type"] in ("society_role", "sasl_center_head", "profile_page") for e in evidence)
    latest = max(years) if years else None
    if live:
        status = "confirmed_by_current_page"
    elif web_review:
        status = "confirmed_by_web_review_page"
    elif latest and latest >= 2024:
        status = "recent_evidence"
    else:
        status = "evidence_older_than_2024_no_current_page"
    return {"status": status, "latest_dated_evidence_year": latest,
            "latest_hepatology_gi_paper_year": (latest_paper or {}).get("year"), "latest_paper_url": (latest_paper or {}).get("url"),
            "scraped_on": {s: collected.get(s) for s in sources if collected.get(s)},
            "current_page_checked_on": collected.get("hospital_teams") if team_roles else None}


def ercp_evidence(name: str, authors: list[dict], team_roles: list[dict], pdl: dict | None, certificate: bool) -> dict:
    papers = next((a["ercp_papers_2016_2026"] for a in authors if a.get("in_our_kol_list") == name), 0)
    texts = [t["role_text"] for t in team_roles if t.get("role_text")] + ([pdl.get("job_title") or ""] if pdl else [])
    explicit_txt = any(re.search(r"interventional endosc|endoscopie interventionnelle|interventionelle endosk|\bercp\b", x, re.I) for x in texts)
    lead_txt = any(re.search(r"(leiter|leiterin|leitung|responsable|head|chef|direktor)\W.{0,30}endosc|endosk\w*.{0,20}(leiter|leitung)|fachbereichsleit\w* endosk|secteur d.endoscopie", x, re.I) for x in texts)
    explicit = papers >= 3 or certificate or explicit_txt
    return {"ercp_explicit": explicit, "endoscopy_unit_lead": lead_txt, "swiss_ercp_papers_2016_2026": papers,
            "ercp_skills_certificate_on_page": certificate, "page_or_profile_text": [x[:120] for x in texts if re.search(r"endosc|endosk", x, re.I)][:2]}


def k_name_keys(name: str) -> set[str]:
    from scripts.common import keyset
    return keyset(name)


def load_workbook_contacts(project: dict) -> dict:
    path = project["sources"].get("profile_pages", {}).get("workbook_path")
    out = {}
    if not path:
        return out
    import openpyxl
    ws = openpyxl.load_workbook(config.input_path(path), data_only=True)["KOL"]
    rows = list(ws.iter_rows(values_only=True))
    head = rows[0]
    for r in rows[1:]:
        d = dict(zip(head, r))
        if not d.get("KOL_Name"):
            continue
        email = d.get("Email") if d.get("Email") and "@" in str(d["Email"]) else None
        phone = d.get("Phone") if d.get("Phone") and str(d["Phone"]).strip().upper() != "NA" else None
        if email or phone:
            out[frozenset(k_name_keys(d["KOL_Name"]))] = {"email": email, "phone": str(phone) if phone else None}
    return out


def run():
    project = config.load_project()
    country = config.load_country()
    policy = project["geographic_eligibility"]
    spec = load_spec(project)
    windows = project["scoring_windows"]
    nuc = [t["nct"] for t in project["sources"]["clinicaltrials"].get("fixed_trials", [])]
    this_year = datetime.now().year
    web_review = config.review()["verification"]
    collected = {}
    for src in (*SOURCES, "hospital_teams", "pubmed_authors"):
        if config.has_bronze(src):
            collected[src] = config.read_bronze(src).get("collected_at", "")[:10]
    ercp_authors = config.read_silver("pubmed_ercp")["records"] if config.has_silver("pubmed_ercp") else []
    enrich = config.read_silver("people_enrichment")["records"] if config.has_silver("people_enrichment") else {}
    wb_contacts = load_workbook_contacts(project)
    hospitals, hospital_rules = hosp.load()
    team_pages = config.read_silver("hospital_teams")["records"] if config.has_silver("hospital_teams") else []
    author_pass = {r["source_record_id"]: r for r in config.read_silver("pubmed_authors")["records"]} if config.has_silver("pubmed_authors") else {}
    latest_papers = {r["kol_name"]: r.get("latest_paper") for r in author_pass.values()}

    silver = {s: config.read_silver(s)["kols"] for s in SOURCES if config.has_silver(s)}
    order = [s for s in SOURCES if s in silver]

    pseudo, by_id = [], {}
    for s, kols in silver.items():
        for k in kols:
            by_id[k["silver_id"]] = (s, k)
            pseudo.append({
                "mention_id": k["silver_id"], "source": s, "source_record_id": k["silver_id"], "role": "silver",
                "full_name": k["name"], "orcid": k["orcid"], "affiliations": k["swiss_affiliations"],
                "title": None, "email": k["email"], "phone": k["phone"], "context": {"city": k["city"]},
            })
    clusters, identity_review, _ = dedupe(pseudo, country["city_aliases"], load_identity_review())

    people, others, needs_review, network_only = [], [], [], []
    for c in clusters:
        group = [by_id[mid] for mid in c["mention_ids"]]
        group.sort(key=lambda sk: order.index(sk[0]))
        sources = sorted({s for s, _ in group}, key=order.index)
        evidence = [e for _, k in group for e in k["evidence"]]
        presence, basis = assess_presence(evidence, policy, this_year)
        cls = classify([a for _, k in group for a in k["swiss_affiliations"]], spec)
        if cls["axis"] is None:
            hint = next((WB_AXIS.get((e.get("workbook_specialty_hint") or "").strip()) for e in evidence
                         if e["type"] == "profile_page" and WB_AXIS.get((e.get("workbook_specialty_hint") or "").strip())), None)
            if hint:
                cls = {**cls, "axis": hint, "label": "axis_from_workbook_hint_unverified"}

        psc_papers = {e["id"]: e for e in evidence if e["type"] == "paper" and e["psc_specific"]}
        adjacent_papers = {e["id"] for e in evidence if e["type"] == "paper" and e.get("adjacent")}
        psc_trials = {e["id"] for e in evidence if e["type"] == "trial" and e["psc_specific"]}
        psc_cohorts = {e["id"] for e in evidence if e["type"] in ("cohort", "sasl_study") and e["psc_specific"]}
        psc_congress = {e["id"] for e in evidence if e["type"] == "congress_role" and e["psc_specific"]}
        head = next((e for e in evidence if e["type"] == "sasl_center_head"), None)
        psc_any = bool(psc_papers or psc_trials or psc_cohorts or psc_congress)
        chol_rare = bool({e["id"] for e in evidence if e["type"] in ("trial", "cohort") and e.get("category") in ("cholestatic", "rare_liver")})
        ap = author_pass.get(alnum(c["display_name"]))
        hepgi_n = (ap["hepatology_gi_papers"] if ap else 0)
        chol_papers = (ap["cholestatic_rare_liver_papers"] if ap else 0)
        wide_ok = hepgi_n >= project["relevance"]["min_hepatology_gi_papers"]
        relevant = psc_any or chol_rare or head is not None or bool(adjacent_papers) or wide_ok
        adjacent_only = not (psc_any or head or chol_rare or wide_ok)
        psc_relevance = ("psc_specific" if psc_any else "cholestatic_rare_liver" if (chol_rare or chol_papers) else
                         "hepatology_gi_only" if wide_ok else "psc_adjacent")
        team_roles = find_roles(c["display_name"], team_pages) + [
            {"hospital_id": None, "page": "profile page", "page_url": e["url"], "matched_line": None, "role_text": e["role_text"],
             "section_header": None, "role_class": e["role"] if e["role"] in ("head_or_director", "senior_staff", "visiting") else None,
             "endoscopy_mention": e["endoscopy_mention"]} for e in evidence if e["type"] == "profile_page"]
        if web_review.get("recency_review", {}).get("role_updates", {}).get(c["display_name"]):
            presence = "strong" if presence in ("old", "none") else presence
            relevant = True
        tier = decide_tier(presence, cls, evidence, len(psc_papers), relevant, adjacent_only, policy)
        if tier in policy["eligible_tiers"] and not psc_any and cls["axis"] is None and not team_roles:
            tier = "needs_review"
        etypes = {e["type"] for e in evidence}
        role_evidence = (any(r["role_class"] for r in team_roles) or bool(etypes & {"society_role", "sasl_center_head", "cohort_role", "profile_page"})
                         or any(e["type"] in ("trial", "cohort") and e.get("swiss_contact") for e in evidence))
        domain_ok = cls["axis"] is not None or bool(team_roles)
        rr = web_review.get("recency_review", {})
        upd = rr.get("role_updates", {}).get(c["display_name"])
        if upd:
            team_roles = [{"hospital_id": upd["hospital_id"], "page": "recency web review", "page_url": upd["url"], "matched_line": upd["match"],
                           "role_text": upd["role_text"], "section_header": None, "role_class": upd["role_class"],
                           "contacts": {"emails": [], "phones": [], "email_is_personal": False}, "endoscopy_mention": bool(upd.get("ercp"))}] + team_roles
            if upd.get("ercp"):
                cls = {**cls, "axis": "Interventional ERCP", "label": "ercp_skill_certificate_on_practice_page"}
            domain_ok = role_evidence = True
        web_ok = web_review["verified_clinician"].get(c["display_name"])
        verified = (domain_ok and (role_evidence or (len(sources) >= 2 and presence == "strong"))) or bool(web_ok)
        why_not = [m for ok, m in ((domain_ok, "no hepatology/GI department or hospital role found"),
                                   (role_evidence or (len(sources) >= 2 and presence == "strong"),
                                    "only a stray paper or single source: no role, society, registry or hospital-page evidence")) if not ok]
        if tier in policy["eligible_tiers"] and not verified:
            tier = "unverified"
        if c["display_name"] in web_review.get("excluded", {}):
            tier, why_not = "unverified", ["excluded after review: " + web_review["excluded"][c["display_name"]]]
        elif c["display_name"] in rr.get("moved_out_of_switzerland", {}):
            tier, why_not = "not_current", ["moved abroad: " + rr["moved_out_of_switzerland"][c["display_name"]]]
        elif c["display_name"] in rr.get("unconfirmed_current", {}) and tier in policy["eligible_tiers"]:
            tier, why_not = "unverified", ["current role unconfirmed: " + rr["unconfirmed_current"][c["display_name"]]]

        first = lambda key: next((k[key] for _, k in group if k[key]), None)
        evidence.sort(key=lambda e: -(e["year"] or 0))
        if tier == "network_only":
            network_only.append({"name": c["display_name"], "institution": first("institution"), "city": first("city"),
                                 "sources": sources, "evidence": evidence})
            continue
        if tier not in policy["eligible_tiers"]:
            row = {"name": c["display_name"], "tier": tier, "presence": STATUS[presence], "sources": sources,
                   "psc_papers": len(psc_papers), "institution": first("institution"),
                   "why_not_verified": (why_not + ["web review: " + web_review["dropped"][c["display_name"]]] if c["display_name"] in web_review["dropped"] else why_not) if tier == "unverified" else (why_not if c["display_name"] in rr.get("moved_out_of_switzerland", {}) else None)}
            (needs_review if tier == "needs_review" else others).append(row)
            continue

        affs = [a for a in [first("institution"), *[a for _, k in group for a in k["swiss_affiliations"]]] if a]
        hospital = None
        if upd and upd.get("hospital_id") is None:
            hospital = {"hospital_id": None, "tier": None, "c1_points": None,
                        "evidence_status": "current_workplace_not_a_scored_hospital: " + upd["role_text"][:90]}
        for tr in ([] if hospital else team_roles):
            if tr.get("hospital_id") and (tr.get("role_class") in ("head_or_director", "senior_staff") or tr.get("page") == "recency web review"):
                hospital = hosp.map_by_id(tr["hospital_id"], hospitals, hospital_rules, tr["page_url"])
                if hospital:
                    break
        if not hospital:
            emp = ((enrich.get(c["display_name"]) or {}).get("pdl") or {}).get("employer")
            cand_h = hosp.map_hospital([emp] if emp else [], hospitals, hospital_rules) if emp else None
            hospital = cand_h if cand_h and cand_h.get("hospital_id") else hosp.map_hospital(affs, hospitals, hospital_rules)
        team_title = next((r["role_text"].split(" | ")[0] for r in team_roles if r["role_class"] and r["role_text"]), None)
        cand = [{"email": k["email"], "origin": s, "url": k.get("source_url")} for s, k in group if k.get("email")]
        dept_emails = []
        for tr in team_roles:
            for em in (tr.get("contacts") or {}).get("emails", []):
                cand.append({"email": em, "origin": "hospital_team_page", "url": tr["page_url"]})
        wbc = wb_contacts.get(frozenset(k_name_keys(c["display_name"])))
        if wbc and wbc.get("email"):
            cand.append({"email": wbc["email"], "origin": "curated_workbook", "url": None})
        email, email_status, rejected = choose_email(c["display_name"], cand)
        dept_emails = [r["email"] for r in rejected if r["reason"].startswith("department")]
        route = hospital_route(hospital, team_roles, dept_emails)
        years = sorted(e["year"] for e in psc_papers.values() if e["year"])
        titles = sorted({t.rstrip(".") for _, k in group for t in k["titles"]})
        topics = list(dict.fromkeys(t for _, k in group for t in k["research_topics"]))[:6]
        people.append({
            "kol_id": None,
            "name": c["display_name"],
            "designation": " / ".join(filter(None, [", ".join(titles) or None, head["contact_role"] if head else None, team_title])) or None,
            "data_freshness": freshness(evidence, sources, team_roles, (enrich.get(c["display_name"]) or {}).get("pdl"), collected, bool(web_ok),
                                       latest_papers.get(c["display_name"])),
            "ercp_evidence": ercp_evidence(c["display_name"], ercp_authors, team_roles, (enrich.get(c["display_name"]) or {}).get("pdl"),
                                           bool(upd and upd.get("ercp"))),
            "team_page_roles": team_roles,
            "enrichment": {"professional_profile": (enrich.get(c["display_name"]) or {}).get("pdl"),
                           "web_pages_naming_them": (enrich.get(c["display_name"]) or {}).get("clinical_pages", [])},
            "ercp_endoscopy_mention": any(r["endoscopy_mention"] for r in team_roles),
            "institution": first("institution"),
            "city": first("city"),
            "canton": first("canton"),
            "country": country["country_name"],
            "specialty": cls["axis"],
            "specialty_status": cls["label"],
            "paediatric": cls["paediatric"],
            "orcid": c["orcids"][0] if c["orcids"] else None,
            "email": email, "email_status": email_status or "no_verified_email",
            "hospital_route": route, "emails_not_used": [{"email": r["email"], "reason": r["reason"]} for r in rejected],
            "sources": sources,
            "tier": tier,
            "verification": {"grade": "verified_by_web_review" if (web_ok and not (domain_ok and (role_evidence or (len(sources) >= 2 and presence == "strong")))) else "verified",
                             "role_evidence": role_evidence, "independent_sources": len(sources), "web_review": web_ok},
            "eligibility": {"status": STATUS[presence], "basis": basis},
            "psc_relevance": psc_relevance,
            "hepatology_gi_papers_2016_2026": hepgi_n if ap else None,
            "psc_papers": len(psc_papers),
            "psc_first_author_papers": sum(1 for e in psc_papers.values() if e["role"] == "first_author"),
            "psc_last_author_papers": sum(1 for e in psc_papers.values() if e["role"] == "last_author"),
            "psc_paper_years": [years[0], years[-1]] if years else None,
            "adjacent_papers": len(adjacent_papers),
            "psc_trials": len(psc_trials),
            "psc_cohorts_or_studies": len(psc_cohorts),
            "research_topics": topics,
            "why_selected": [{"source": s, "reason": k["reason"]} for s, k in group],
            "scoring_inputs": scoring_inputs(evidence, windows, head, nuc, hospital, author_pass.get(alnum(c["display_name"])), team_roles,
                                           (enrich.get(c["display_name"]) or {}).get("pdl")),
            "evidence": evidence,
            "review_flags": (["identity_merge_medium_confidence"] if c["merge_confidence"] == "medium" else [])
            + (["relevance_from_author_name_query"] if (wide_ok and not (psc_any or chol_rare or head or adjacent_papers)) else []),
            "score": None, "rank": None,
        })

    for p in people:
        ev = p["ercp_evidence"]
        p["ercp_slot_candidate"] = bool(ev["ercp_explicit"] or ev["endoscopy_unit_lead"])
        if p["specialty"] == "Interventional ERCP":
            p["specialty_status"] = "ercp_verified_by_publications_or_page_or_certificate" if ev["ercp_explicit"] else "ercp_label_unverified"

    tier_order = {"confirmed": 0, "probable": 1}
    people.sort(key=lambda p: (tier_order.get(p["tier"], 9),
                               -(p["psc_papers"] + 3 * p["psc_trials"] + 2 * p["psc_cohorts_or_studies"] + 0.3 * p["adjacent_papers"]),
                               p["name"]))
    for i, p in enumerate(people, start=1):
        p["kol_id"] = f"KOL_{i:03d}"

    stats = {
        "silver_people": {s: len(v) for s, v in silver.items()},
        "merged_people": len(clusters),
        "eligible_kols": len(people),
        "by_tier": dict(Counter(p["tier"] for p in people)),
        "by_specialty": dict(Counter(p["specialty"] or "unclassified" for p in people)),
        "not_in_list": dict(Counter(o["tier"] for o in others)),
        "network_only_people": len(network_only),
        "needs_review": len(needs_review),
        "in_multiple_sources": sum(1 for p in people if len(p["sources"]) > 1),
        "identity_review_items": len(identity_review),
        "recent_window_from_year": this_year - policy["recent_publication_years"],
    }
    out = save_json(config.GOLD_DIR / "kols.json", {
        "stats": stats, "kols": people,
        "needs_review": sorted(needs_review, key=lambda r: -r["psc_papers"]),
        "network_only": network_only, "not_in_list": others, "identity_review": identity_review})
    log.info("gold -> %s: %s", out, stats)
    return people, stats


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    run()
