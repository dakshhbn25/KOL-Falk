from scripts.common import PersonMention, parse_person_name
from scripts.identity import SilverBuilder


class EaslSilver(SilverBuilder):
    name = "easl"

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            if rec["country"] != "Switzerland":
                continue
            parsed = parse_person_name(rec["name"])
            if not parsed:
                continue
            out.append(PersonMention(
                mention_id=rec["source_record_id"], source="easl", source_record_id=rec["source_record_id"], source_url=rec["source_url"],
                collected_at=rec["collected_at"], role="easl_" + rec["level"], affiliations=["Switzerland (EASL leadership page)"],
                context={"section": rec["section"], "role": rec["role"], "level": rec["level"]}, **parsed).model_dump())
        return out

    def evidence(self, m):
        c = m["context"]
        role = " - ".join(x for x in (c["section"], c["role"] if c["role"] and "United States" not in c["role"] else None) if x)
        return {"source": "easl", "type": "society_role", "organisation": "EASL", "role": role or "EASL page", "level": c["level"], "id": "EASL-LEADERSHIP",
                "title": f"EASL: {role}", "year": None, "psc_specific": False, "swiss_contact": False,
                "swiss_affiliation": "Switzerland (EASL leadership page)", "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        return f"Named on the EASL leadership page as a Switzerland-based {evs[0]['role']}."


SOURCES = {"easl": EaslSilver}
