import re

from scripts.common import PersonMention, parse_person_name
from scripts.identity import SilverBuilder


class SwissHepaDirectorySilver(SilverBuilder):
    name = "swisshepa_directory"

    def extract(self, payload):
        out, seen = [], set()
        for rec in payload["records"]:
            parsed = parse_person_name(re.sub(r",\s*MD.*$|\sMD\s?(PhD)?$", "", rec["name"]))
            if not parsed or parsed["full_name"] in seen:
                continue
            seen.add(parsed["full_name"])
            hosp = [h for h in rec["hospital"] if not re.search(r"Noch keine|Migrationsformular|Facharzt/Spital|Tel\.|Mail", h)][-3:]
            role = " | ".join(r for r in rec["role"] if not re.search(r"Noch keine|Migrationsformular|Facharzt/Spital|Tel\.|Mail", r))
            out.append(PersonMention(
                mention_id=rec["source_record_id"], source="swisshepa_directory", source_record_id=rec["source_record_id"], source_url=rec["source_url"],
                collected_at=rec["collected_at"], role="directory_listed", affiliations=[", ".join(hosp) + ", Switzerland"] if hosp else ["Switzerland"],
                email=rec["email"], context={"role_text": role}, **parsed).model_dump())
        return out

    def evidence(self, m):
        return {"source": "swisshepa_directory", "type": "society_role", "organisation": "Swiss HePa", "role": "Directory listed",
                "level": "directory", "role_text": m["context"]["role_text"], "id": "SWISSHEPA-DIRECTORY", "title": "Swiss HePa specialist directory",
                "year": None, "psc_specific": False, "swiss_contact": False, "swiss_affiliation": m["affiliations"][0], "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        return "Listed in the Swiss HePa specialist directory (hepatology specialists for patients)."


class SggSilver(SilverBuilder):
    name = "sgg"

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            parsed = parse_person_name(rec["name"])
            if not parsed:
                continue
            place = ", ".join(rec["institution_lines"])
            out.append(PersonMention(
                mention_id=f"sgg:{rec['source_record_id']}", source="sgg", source_record_id=rec["source_record_id"],
                source_url=rec["source_url"], collected_at=rec["collected_at"], role="board_member",
                affiliations=[place] if place else [],
                context={"role": rec["role"], "organisation": rec["organisation"], "city": rec["city"]},
                **parsed).model_dump())
        return out

    def evidence(self, m):
        ctx = m["context"]
        return {"source": "sgg", "type": "society_role", "organisation": "SGG-SSG", "role": ctx["role"],
                "level": "board", "id": "SGG-BOARD", "title": f"SGG-SSG board: {ctx['role']}", "year": None,
                "psc_specific": False, "swiss_contact": False,
                "swiss_affiliation": m["affiliations"][0] if m["affiliations"] else "Switzerland (SGG-SSG board)",
                "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        where = f" ({inst})" if inst else ""
        return f"Board member of the Swiss Society of Gastroenterology (SGG-SSG), role: {evs[0]['role']}{where}."


class SwissHepaDocsSilver(SilverBuilder):
    name = "swisshepa_docs"

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            parsed = parse_person_name(rec["name"])
            if not parsed:
                continue
            place = ", ".join(rec["institution_lines"])
            own_contact = bool(rec["contact_is_self"])
            out.append(PersonMention(
                mention_id=f"swisshepa_docs:{rec['source_record_id']}", source="swisshepa_docs",
                source_record_id=rec["source_record_id"], source_url=rec["source_url"], collected_at=rec["collected_at"],
                role="nuc5_investigator" if rec["kind"] == "nuc5_site_list" else "advisory_board",
                affiliations=[place] if place else [], email=rec["contact_email"] if own_contact else None,
                phone=rec["contact_phone"] if own_contact else None,
                context={"kind": rec["kind"], "year": rec["year"], "trial": rec["trial"], "canton": rec["canton"]},
                **parsed).model_dump())
        return out

    def evidence(self, m):
        ctx = m["context"]
        place = m["affiliations"][0] if m["affiliations"] else None
        if ctx["kind"] == "nuc5_site_list":
            return {"source": "swisshepa_docs", "type": "trial", "nuc5": True, "id": ctx["trial"], "role": "investigator",
                    "title": f"{ctx['trial']}: Swiss investigator (Dr. Falk norUDCA PSC phase 3)", "year": ctx["year"],
                    "psc_specific": True, "swiss_contact": True, "swiss_affiliation": place, "url": m["source_url"]}
        return {"source": "swisshepa_docs", "type": "society_role", "organisation": "Swiss HePa",
                "role": "Scientific advisory board", "level": "board", "id": "SWISSHEPA-BOARD",
                "title": "Swiss HePa scientific advisory board", "year": ctx["year"], "psc_specific": False,
                "swiss_contact": False, "swiss_affiliation": f"Switzerland ({ctx['canton']})", "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        e = evs[0]
        if e.get("nuc5"):
            return f"Named Swiss investigator of {e['id']} (Dr. Falk's NUC-5 PSC phase 3 trial)" + (f" at {inst}." if inst else ".")
        return "Member of the Swiss HePa scientific advisory board."


SOURCES = {"swisshepa_directory": SwissHepaDirectorySilver, "sgg": SggSilver, "swisshepa_docs": SwissHepaDocsSilver}
