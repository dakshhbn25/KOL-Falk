import re

from scripts.common import PersonMention, parse_person_name
from scripts.identity import SilverBuilder


ROLE_BY_KIND = {"Session": "chair", "Talk": "speaker", "SatelliteSymposium": "speaker",
                "OralPresentationOfAbstract": "presenter"}


class CongressSilver(SilverBuilder):
    name = "congress"

    def is_swiss(self, city: str) -> bool:
        return self.geo.in_country_text(city) or "," not in city

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            role = ROLE_BY_KIND.get(rec["kind"])
            if not role:
                continue
            for j, person in enumerate(rec["people"]):
                if not self.is_swiss(person["city"]):
                    continue
                parsed = parse_person_name(person["name"])
                if not parsed:
                    continue
                out.append(PersonMention(
                    mention_id=f"congress:{rec['source_record_id']}:{j}", source="congress",
                    source_record_id=rec["source_record_id"], source_url=rec["source_url"],
                    collected_at=rec["collected_at"], role=role, affiliations=[person["city"]],
                    context={"event": rec["event"], "year": rec["year"], "falk_event": rec["falk_event"],
                             "title": rec["title"], "kind": rec["kind"], "time": rec["time"], "room": rec["room"],
                             "city": person["city"]},
                    **parsed).model_dump())
        return out

    def evidence(self, m):
        ctx = m["context"]
        return {"source": "congress", "type": "congress_role", "event": ctx["event"], "year": ctx["year"],
                "role": m["role"], "falk_event": ctx["falk_event"], "id": m["source_record_id"],
                "title": ctx["title"], "time": ctx["time"], "room": ctx["room"],
                "psc_specific": bool(self.psc_re.search(ctx["title"])), "swiss_contact": False,
                "swiss_affiliation": ctx["city"], "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        roles = sorted({e["role"] for e in evs})
        e = evs[0]
        more = f" and {len(evs) - 1} more item(s)" if len(evs) > 1 else ""
        return f"{'/'.join(roles).capitalize()} at {e['event']} {e['year']}: \"{e['title'][:90]}\"{more}."


class SsaiSilver(CongressSilver):
    name = "ssai"


class EventsPagesSilver(SilverBuilder):
    name = "events_pages"

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            parsed = parse_person_name(rec["kol_name"])
            if not parsed:
                continue
            out.append(PersonMention(
                mention_id=f"events_pages:{rec['source_record_id']}", source="events_pages", source_record_id=rec["source_record_id"], source_url=rec["source_url"],
                collected_at=rec["collected_at"], role=rec["role"], affiliations=["Switzerland (programme page)"],
                context={"event": rec["event"], "year": rec["year"], "falk": rec["falk_event"], "window": rec["window"]}, **parsed).model_dump())
        return out

    def evidence(self, m):
        c = m["context"]
        return {"source": "events_pages", "type": "congress_role", "event": c["event"], "year": c["year"], "role": m["role"], "falk_event": c["falk"],
                "id": m["source_record_id"], "title": c["event"], "time": None, "room": None,
                "psc_specific": bool(self.psc_re.search(c["event"] + " " + c["window"])), "swiss_contact": False,
                "swiss_affiliation": "Switzerland (programme page)", "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        e = evs[0]
        return f"Named as {e['role']} on the programme page of {e['event'][:60]} ({e['year']})."


class FalkSilver(SilverBuilder):
    name = "falk_foundation"

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            parsed = parse_person_name(re.sub(r"^(Prof\.|Professor)\s+", "", rec["name"]))
            if not parsed:
                continue
            out.append(PersonMention(
                mention_id=rec["source_record_id"], source="falk_foundation", source_record_id=rec["source_record_id"], source_url=rec["source_url"],
                collected_at=rec["collected_at"], role="falk_" + rec["kind"], affiliations=[rec["affiliation"] if "Switzerland" in rec["affiliation"] or "Zurich" in rec["affiliation"] else "Switzerland (Falk Foundation)"],
                context={"event": rec["event"], "year": rec["year"], "kind": rec["kind"]}, **parsed).model_dump())
        return out

    def evidence(self, m):
        c = m["context"]
        return {"source": "falk_foundation", "type": "congress_role", "event": c["event"], "year": c["year"],
                "role": "faculty" if c["kind"] == "international_faculty" else "speaker", "falk_event": True, "id": m["source_record_id"],
                "title": c["event"], "time": None, "room": None, "psc_specific": False, "swiss_contact": False,
                "swiss_affiliation": m["affiliations"][0], "url": m["source_url"]}

    def keep(self, evs):
        return bool(evs)

    def reason(self, evs, inst):
        e = evs[0]
        return f"{e['role'].capitalize()} at a Falk Foundation event ({e['event'][:60]}, {e['year']})."


SOURCES = {"congress": CongressSilver, "ssai": SsaiSilver, "events_pages": EventsPagesSilver, "falk_foundation": FalkSilver}
