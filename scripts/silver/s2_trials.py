import re

from scripts.common import PersonMention, is_generic_role, parse_person_name
from scripts.identity import SilverBuilder


ROLE_TEXT = {"site_contact": "Site contact", "principal_investigator": "Principal investigator",
             "study_director": "Study director", "central_contact": "Central contact",
             "overall_official": "Overall official"}


class ClinicalTrialsSilver(SilverBuilder):
    name = "clinicaltrials"

    def category(self, text: str) -> str:
        if self.psc_re.search(text):
            return "psc"
        cats = self.project["sources"]["clinicaltrials"]["trial_categories"]
        for key in ("cholestatic", "rare_liver"):
            if re.search(cats[key], text, re.I):
                return key
        return "other"

    def extract(self, payload):
        out = []
        country_name = self.country["country_name"]

        def add(rec, key, role, raw_name, affiliation, ctx, email=None, phone=None):
            name_part, _, title_part = raw_name.partition(",")
            if is_generic_role(name_part):
                return
            parsed = parse_person_name(name_part)
            if not parsed:
                return
            if title_part.strip():
                parsed["title"] = " ".join(filter(None, [parsed["title"], title_part.strip()]))
            out.append(PersonMention(
                mention_id=f"clinicaltrials:{rec['source_record_id']}:{key}", source="clinicaltrials",
                source_record_id=rec["source_record_id"], source_url=rec["source_url"],
                collected_at=rec["collected_at"], role=role,
                affiliations=[affiliation] if affiliation else [], email=email, phone=phone,
                context=ctx, **parsed).model_dump())

        for rec in payload["records"]:
            p = rec["study"]["protocolSection"]
            status = p.get("statusModule", {})
            ctx = {"nct_id": rec["source_record_id"], "title": p["identificationModule"].get("briefTitle"),
                   "overall_status": status.get("overallStatus"),
                   "start_date": status.get("startDateStruct", {}).get("date"),
                   "phases": p.get("designModule", {}).get("phases"),
                   "sponsor": p.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {}).get("name"),
                   "matched_conditions": rec["matched_conditions"]}
            cl = p.get("contactsLocationsModule", {})
            for i, o in enumerate(cl.get("overallOfficials", [])):
                add(rec, f"official{i}", (o.get("role") or "official").lower(), o["name"], o.get("affiliation"), ctx)
            for i, c in enumerate(cl.get("centralContacts", [])):
                add(rec, f"central{i}", "central_contact", c["name"], None, ctx,
                    email=c.get("email"), phone=c.get("phone"))
            for j, loc in enumerate(cl.get("locations", [])):
                if loc.get("country") != country_name:
                    continue
                site = ", ".join(filter(None, [loc.get("facility"), loc.get("city"), loc.get("country")]))
                for k, c in enumerate(loc.get("contacts", [])):
                    add(rec, f"site{j}-{k}", "site_contact", c["name"], site, {**ctx, "site": site},
                        email=c.get("email"), phone=c.get("phone"))
        return out

    def evidence(self, m):
        ctx = m["context"]
        title = ctx.get("title") or ""
        contact = self.geo.in_country_contact(m.get("email"), m.get("phone"))
        aff = m["affiliations"][0] if m["affiliations"] else None
        swiss_aff = aff if aff and self.geo.in_country_text(aff) else None
        if not (contact or swiss_aff):
            return None
        cat = self.category(title + " " + " ".join(ctx.get("matched_conditions", [])))
        start = (ctx.get("start_date") or "")[:4]
        return {"source": "clinicaltrials",
                "type": "cohort" if re.search(r"cohort|registry", title, re.I) else "trial",
                "id": m["source_record_id"], "title": title, "year": int(start) if start.isdigit() else None,
                "role": m["role"], "swiss_contact": contact,
                "category": cat, "psc_specific": cat == "psc",
                "swiss_affiliation": swiss_aff or "Swiss contact details (email/phone)", "url": m["source_url"]}

    def keep(self, evs):
        return any(e["category"] != "other" for e in evs)

    def reason(self, evs, inst):
        psc = [e for e in evs if e["category"] != "other"]
        roles = sorted({ROLE_TEXT.get(e["role"], e["role"]) for e in psc})
        unique = {e["id"]: e for e in psc}
        items = "; ".join(f"{i} {e['title'][:70]}" for i, e in unique.items())
        where = f" Swiss affiliation: {inst}." if inst else ""
        return f"{' / '.join(roles)} on {len(unique)} PSC trial(s)/registry(ies) (PSC, cholestatic or rare-liver): {items}.{where}"


SOURCES = {"clinicaltrials": ClinicalTrialsSilver}
