from scripts.common import PersonMention, RE_ENDO, classify_role, fold, parse_person_name
from scripts.identity import SilverBuilder, copy_to_silver


class ProfilePagesSilver(SilverBuilder):
    name = "profile_pages"

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            parsed = parse_person_name(rec["name"])
            if not parsed or rec["workbook_active"] == "No":
                continue
            text = " | ".join(rec["window"])
            out.append(PersonMention(
                mention_id=f"profile_pages:{rec['source_record_id']}", source="profile_pages",
                source_record_id=rec["source_record_id"], source_url=rec["source_url"], collected_at=rec["collected_at"],
                role="profile", affiliations=[f"{rec['workbook_institute']}, {rec['workbook_city']}, Switzerland | {text}"],
                context={"text": text, "institute": rec["workbook_institute"], "wb_specialty": rec["workbook_specialty"], "page_kind": rec["page_kind"]}, **parsed).model_dump())
        return out

    def evidence(self, m):
        text = m["context"]["text"]
        return {"source": "profile_pages", "type": "profile_page", "id": m["source_url"], "year": None,
                "page_kind": m["context"]["page_kind"], "role": classify_role(text) or "listed", "workbook_specialty_hint": m["context"]["wb_specialty"], "role_text": text[:200],
                "endoscopy_mention": bool(RE_ENDO.search(fold(text))), "title": f"Named on a cited {m['context']['page_kind']} page: {text[:90]}",
                "psc_specific": False, "swiss_contact": False,
                "swiss_affiliation": m["affiliations"][0].split(" | ")[0], "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        return f"Listed on a public hospital/society profile page ({evs[0]['role_text'][:80]})."


def build_hospital_teams():
    return copy_to_silver("hospital_teams", keep=lambda r: r.get("lines"))


def build_people_enrichment():
    return copy_to_silver("people_enrichment")


SOURCES = {"hospital_teams": build_hospital_teams, "profile_pages": ProfilePagesSilver, "people_enrichment": build_people_enrichment}
