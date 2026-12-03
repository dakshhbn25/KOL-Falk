import re

from scripts.common import PersonMention, parse_person_name
from scripts.identity import SilverBuilder


ORGANISATION = "SASL"


def split_investigators(raw: str, place_words: list[str]) -> list[tuple[str, str | None]]:
    place_re = re.compile(r"(?<!\w)(" + "|".join(re.escape(w) for w in place_words) + r")(?!\w)", re.I)
    people: list[list] = []
    for token in re.split(r"[;,]", raw):
        token = token.strip()
        if not token:
            continue
        paren = re.search(r"\(([^)]*)\)", token)
        hint = paren.group(1).strip() if paren else None
        name = re.sub(r"\([^)]*\)", "", token).strip()
        if not name:
            continue
        if place_re.search(name) or re.search(r"\d", name):
            if people:
                people[-1][1] = ", ".join(filter(None, [people[-1][1], name]))
            continue
        people.append([name, hint])
    return [(n, h) for n, h in people]


class SaslSilver(SilverBuilder):
    name = "sasl"

    def extract(self, payload):
        out = []
        place_words = self.country["place_and_institution_words"]
        for rec in payload["records"]:
            base = dict(source="sasl", source_url=rec["source_url"], collected_at=rec["collected_at"])
            if rec["record_type"] == "study":
                ctx = {"study_number": rec["study_number"], "title": rec["title"],
                       "enrolment_status": rec["enrolment_status"], "publication_status": rec["publication_status"],
                       "raw_investigator_string": rec["principal_investigators_raw"]}
                for i, (nm, hint) in enumerate(split_investigators(rec["principal_investigators_raw"], place_words)):
                    parsed = parse_person_name(nm)
                    if parsed:
                        out.append(PersonMention(
                            mention_id=f"sasl:{rec['source_record_id']}:pi{i}", source_record_id=rec["source_record_id"],
                            role="principal_investigator", affiliations=[hint] if hint else [],
                            context=ctx, **base, **parsed).model_dump())
            elif rec["record_type"] == "center_contact":
                parsed = parse_person_name(rec["contact_name"])
                if parsed:
                    out.append(PersonMention(
                        mention_id=f"sasl:{rec['source_record_id']}", source_record_id=rec["source_record_id"],
                        role="center_head", affiliations=[rec["hospital"]], phone=rec.get("phone"),
                        context={"city": rec["city"], "contact_role": rec["contact_role"],
                                 "is_transplant_center": rec["is_transplant_center"],
                                 "section": rec["section"], "website": rec["website"]},
                        **base, **parsed).model_dump())
            elif rec["record_type"] == "council_member":
                if not rec["title"]:
                    continue
                parsed = parse_person_name(f"{rec['title']} {rec['name']}")
                if parsed:
                    out.append(PersonMention(
                        mention_id=f"sasl:{rec['source_record_id']}", source_record_id=rec["source_record_id"],
                        role="council_member", affiliations=[rec["affiliation"]],
                        email=rec.get("email"), phone=rec.get("phone"),
                        context={"section": rec["section"]}, **base, **parsed).model_dump())
        return out

    def evidence(self, m):
        ctx = m["context"]
        if m["role"] == "council_member":
            section = ctx["section"]
            role = "Council member" if section == "Members" else section
            return {"source": "sasl", "type": "society_role", "organisation": ORGANISATION, "role": role,
                    "level": "council", "id": "SASL-COUNCIL", "title": f"SASL Council: {role}", "year": None,
                    "psc_specific": False, "swiss_affiliation": m["affiliations"][0] if m["affiliations"] else None,
                    "swiss_contact": self.geo.in_country_contact(m.get("email"), m.get("phone")),
                    "url": m["source_url"]}
        if m["role"] == "center_head":
            if not self.project["silver"]["keep_sasl_center_heads"]:
                return None
            hospital = m["affiliations"][0] if m["affiliations"] else ""
            return {"source": "sasl", "type": "sasl_center_head", "id": m["source_record_id"], "title": hospital,
                    "year": None, "role": "center_head", "contact_role": ctx.get("contact_role"),
                    "psc_specific": False, "swiss_affiliation": hospital, "url": m["source_url"]}
        title = ctx.get("title") or ""
        if not self.psc_re.search(title):
            return None
        return {"source": "sasl", "type": "sasl_study", "id": ctx.get("study_number"), "title": title,
                "year": None, "role": "principal_investigator", "psc_specific": True,
                "swiss_affiliation": m["affiliations"][0] if m["affiliations"] else "Switzerland (SASL study)",
                "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        parts = []
        council = [e for e in evs if e["type"] == "society_role"]
        studies = [e for e in evs if e["type"] == "sasl_study"]
        heads = [e for e in evs if e["type"] == "sasl_center_head"]
        if council:
            r = council[0]["role"]
            parts.append("President of SASL (Swiss Association for the Study of the Liver)." if r == "President"
                         else f"{r} on the SASL council (Swiss Association for the Study of the Liver).")
        if studies:
            parts.append("Principal investigator of " + "; ".join(f"{e['id']} ({e['title'][:80]})" for e in studies) + ".")
        if heads:
            h = heads[0]
            extra = "" if (studies or council) else " No PSC-specific SASL study found."
            parts.append(f"{h.get('contact_role') or 'Contact'} at {h['title']}, listed by SASL as a Swiss liver centre.{extra}")
        return " ".join(parts)


SOURCES = {"sasl": SaslSilver}
