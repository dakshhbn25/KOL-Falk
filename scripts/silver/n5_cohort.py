from scripts.common import PersonMention, parse_person_name
from scripts.identity import SilverBuilder


class SibdcSilver(SilverBuilder):
    name = "sibdc"

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            parsed = parse_person_name(rec["name"])
            if not parsed:
                continue
            place = ", ".join([rec["centre"], *rec["address_lines"]])
            out.append(PersonMention(
                mention_id=f"sibdc:{rec['source_record_id']}", source="sibdc", source_record_id=rec["source_record_id"],
                source_url=rec["source_url"], collected_at=rec["collected_at"], role="cohort_investigator",
                affiliations=[place], email=rec.get("email"),
                context={"cohort": rec["cohort"], "centre": rec["centre"], "role": rec["role"]},
                **parsed).model_dump())
        return out

    def evidence(self, m):
        ctx = m["context"]
        role = ctx["role"].lower().replace("-", "_").replace(" ", "_")
        return {"source": "sibdc", "type": "cohort_role", "cohort": ctx["cohort"], "cohort_kind": "ibd",
                "role": role, "id": "SIBDCS", "title": f"{ctx['cohort']}: {ctx['role']} at {ctx['centre']}",
                "year": None, "psc_specific": False,
                "swiss_contact": self.geo.in_country_contact(m.get("email"), m.get("phone")),
                "swiss_affiliation": m["affiliations"][0], "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        e = evs[0]
        return f"{e['role'].replace('_', ' ').capitalize()} in the {e['cohort']} at {inst or 'a Swiss study centre'}."


SOURCES = {"sibdc": SibdcSilver}
