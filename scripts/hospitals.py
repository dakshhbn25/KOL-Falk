import re

from scripts import config
from scripts.common import fold


def build(footfall_basis: str | None = None, flag_basis: str | None = None):
    ref = config.hospitals()
    rules = config.tier_rules()
    hospitals = {h["hospital_id"]: h for h in ref["workbook_table"]["hospitals"] if not h["duplicate_of"]}
    for h in ref["public_extra"]["hospitals"]:
        hospitals[h["hospital_id"]] = h
    if (footfall_basis or rules.get("footfall_basis")) == "bag_public":
        attach_public_footfall(hospitals)
    if (flag_basis or rules.get("infrastructure_flag_basis")) == "verified_only":
        apply_verified_flags(hospitals)
    return hospitals, rules


def apply_verified_flags(hospitals: dict) -> None:
    if not config.has_bronze("hospital_websites"):
        return
    cc = {r["hospital_id"]: r["website"] for r in config.read_bronze("hospital_websites")["records"]}
    team_hospitals = {p["hospital_id"] for p in config.load_project()["sources"]["hospital_teams"]["pages"]}
    keys = {"hepatology": "hepatology_dept", "gi_ibd": "gi_ibd_dept", "ercp": "ercp_facility", "laboratory": "laboratory"}
    for hid, h in hospitals.items():
        web = cc.get(hid)
        if web is None:
            continue
        unverified = []
        for flag, key in keys.items():
            if not h[key]:
                continue
            confirmed = web.get(flag, {}).get("status") == "confirmed" or (flag in ("hepatology", "gi_ibd") and hid in team_hospitals)
            if not confirmed:
                h[key] = False
                unverified.append(flag)
        h["flags_not_scored_unverified"] = unverified


def attach_public_footfall(hospitals: dict) -> None:
    if not config.has_bronze("bag_hospitals"):
        return
    bag = {r["institution"]: r for r in config.read_bronze("bag_hospitals")["records"]}
    src = config.hospitals()["public_sources"]["hospitals"]
    for hid, h in hospitals.items():
        name = (src.get(hid) or {}).get("bag")
        h["footfall_source"] = "workbook_estimate_unverified"
        if hid in ("HOS_036", "HOS_037", "HOS_038", "HOS_039") or not name or name not in bag or not bag[name]["outpatient_consultations"]:
            continue
        h["annual_outpatients_workbook"] = h["annual_outpatients"]
        h["annual_outpatients"] = bag[name]["outpatient_consultations"]
        h["footfall_source"] = f"BAG {bag[name]['year']} outpatient consultations ({bag[name]['institution']})"


def score_hospital(h: dict, rules: dict) -> dict:
    ff = h["annual_outpatients"]
    fr = rules["footfall"]
    if ff is None:
        footfall = fr["unknown_points"]
    else:
        footfall = 3 if ff >= fr["high_min"] else 2 if ff >= fr["medium_min"] else 1
    full = h["hepatology_dept"] and h["gi_ibd_dept"] and h["ercp_facility"] and h["laboratory"]
    infra = 3 if full else 2 if (h["hepatology_dept"] and h["gi_ibd_dept"]) else 1
    inst = rules["institution_type_points"][h["institution_type"]]
    cp = rules["canton_points"]
    canton = (cp["high"]["points"] if h["canton"] in cp["high"]["cantons"]
              else cp["mid"]["points"] if h["canton"] in cp["mid"]["cantons"] else cp["default"])
    total = footfall + infra + inst + canton
    cut = rules["tier_cutoffs"]
    tier = 1 if total >= cut["tier1_min"] else 2 if total >= cut["tier2_min"] else 3
    capped = False
    private_full = h["hepatology_dept"] and h["gi_ibd_dept"] and h["ercp_facility"]
    if h["institution_type"] == "Private hospital" and not private_full and tier < rules["private_without_full_infrastructure_cap_tier"]:
        tier, capped = rules["private_without_full_infrastructure_cap_tier"], True
    return {"points": {"footfall": footfall, "infrastructure": infra, "institution_type": inst, "canton": canton},
            "total_of_12": total, "tier": tier, "c1_points": rules["c1_points_by_tier"][str(tier)],
            "footfall_unknown": ff is None, "footfall_source": h.get("footfall_source"), "flags_not_scored_unverified": h.get("flags_not_scored_unverified", []), "private_cap_applied": capped}


def _matches(text: str, hospitals: dict) -> list[str]:
    t = fold(text)
    hit = {}
    for hid, h in hospitals.items():
        for frag in h["match"]:
            if re.search(rf"(?<![a-z]){re.escape(frag)}(?![a-z])", t):
                hit[hid] = max(hit.get(hid, 0), len(frag))
    for hid in list(hit):
        parent = hospitals[hid].get("parent")
        if parent in hit:
            hit.pop(parent)
    return sorted(hit)


def map_by_id(hid: str, hospitals: dict, rules: dict, page_url: str) -> dict | None:
    h = hospitals.get(hid)
    if not h:
        return None
    return {"hospital_id": hid, "hospital_name": h["name"], "tier": None, "evidence_status": "mapped_from_current_team_page",
            "matched_affiliation": page_url, "hospital_source": "curated_workbook", "hospital_url": h["url"], **score_hospital(h, rules)}


def map_hospital(affiliations: list[str], hospitals: dict, rules: dict) -> dict:
    seen_ambiguous = []
    for text in affiliations:
        ids = _matches(text, hospitals)
        if len(ids) == 1:
            h = hospitals[ids[0]]
            return {"hospital_id": h["hospital_id"], "hospital_name": h["name"], "tier": None,
                    "evidence_status": "mapped_from_affiliation_text", "matched_affiliation": text[:200],
                    "hospital_source": "curated_workbook", "hospital_url": h["url"],
                    **score_hospital(h, rules)}
        if len(ids) > 1:
            seen_ambiguous.append(ids)
    return {"hospital_id": None, "tier": None, "c1_points": None,
            "evidence_status": "ambiguous_affiliation" if seen_ambiguous else "hospital_not_in_client_table"}


def load():
    section = config.read_silver("hospital_tier")
    return section["hospitals"], section["rules"]
