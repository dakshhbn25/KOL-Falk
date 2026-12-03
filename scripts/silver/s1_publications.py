import re

from scripts.common import PersonMention, top_topics
from scripts.identity import SilverBuilder, copy_to_silver


ORCID_RE = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]")


def clean_orcid(value: str | None) -> str | None:
    m = ORCID_RE.search(value or "")
    return m.group(0) if m else None


INITIALS_TAG = re.compile(r"\(((?:[A-Z]\.[A-Z.\- ]*)(?:\s*(?:,|;|&|and)\s*[A-Z]\.[A-Z.\- ]*)*)\)\.?\s*$")
COUNTRY_ABBREVIATIONS = {"UK", "USA", "US", "UAE"}


def own_affiliations(author: dict) -> list[str]:
    initials = re.sub(r"[^A-Z]", "", author["initials"] or "")
    mine = initials + (author["last_name"] or "")[:1].upper()
    kept = []
    for full in author["affiliations"]:
        for aff in re.split(r";\s*", full):
            m = INITIALS_TAG.search(aff.strip())
            if m:
                tags = {re.sub(r"[^A-Z]", "", t) for t in re.split(r",|&|\band\b", m.group(1))} - {""}
                if tags and not (tags & COUNTRY_ABBREVIATIONS):
                    if not any(t == mine or (len(mine) > 1 and t[0] == mine[0] and t[-1] == mine[-1]) for t in tags):
                        continue
            if aff.strip():
                kept.append(aff)
    return kept


class PubMedSilver(SilverBuilder):
    name = "pubmed"

    def prepare(self, payload):
        self.by_pmid = {r["pmid"]: r for r in payload["records"]}
        rel = self.project.get("relevance", {})
        self.adjacent_re = re.compile(rel["adjacent_regex"], re.I) if rel.get("include_adjacent") else None

    def extract(self, payload):
        out = []
        for rec in payload["records"]:
            for a in rec["authors"]:
                if not a["last_name"]:
                    continue
                given = a["fore_name"] or a["initials"] or ""
                out.append(PersonMention(
                    mention_id=f"pubmed:{rec['pmid']}:{a['position']}", source="pubmed",
                    source_record_id=rec["pmid"], source_url=rec["source_url"], collected_at=rec["collected_at"],
                    role="author", full_name=f"{given} {a['last_name']}".strip(),
                    last_name=a["last_name"], fore_name=a["fore_name"], initials=a["initials"],
                    orcid=clean_orcid(a["orcid"]), affiliations=own_affiliations(a),
                    position=a["position"], is_first=a["is_first"], is_last=a["is_last"],
                    context={"title": rec["title"], "year": rec["year"], "doi": rec["doi"],
                             "author_count": rec["author_count"]},
                ).model_dump())
        return out

    def evidence(self, m):
        rec = self.by_pmid.get(m["source_record_id"], {})
        blob = " ".join([rec.get("title", ""), rec.get("abstract", ""), " ".join(rec.get("keywords", [])),
                         " ".join(rec.get("mesh_terms", []))])
        psc = bool(self.psc_re.search(blob))
        adjacent = bool(self.adjacent_re and not psc and self.adjacent_re.search(blob))
        segs = self.geo.segments(m["affiliations"])
        role = "first_author" if m["is_first"] else "last_author" if m["is_last"] else "author"
        return {"source": "pubmed", "type": "paper", "id": m["source_record_id"], "title": m["context"]["title"],
                "year": m["context"]["year"], "role": role, "psc_specific": psc, "adjacent": adjacent,
                "swiss_affiliation": segs[0] if segs else None, "url": m["source_url"],
                "_mesh": rec.get("mesh_terms", [])}

    def keep(self, evs):
        return any(e["swiss_affiliation"] and (e["psc_specific"] or e["adjacent"]) for e in evs)

    def topics(self, evs):
        return top_topics([e.get("_mesh", []) for e in evs if e["psc_specific"] or e["adjacent"]],
                          self.spec["generic_mesh_terms_to_ignore"])

    def reason(self, evs, inst):
        psc = sorted([e for e in evs if e["psc_specific"]], key=lambda e: -(e["year"] or 0))
        adj = sorted([e for e in evs if e["adjacent"]], key=lambda e: -(e["year"] or 0))
        where = f" Swiss affiliation: {inst}." if inst else ""
        if not psc:
            top = next((e for e in adj if e["swiss_affiliation"]), adj[0])
            return (f"Author of {len(adj)} PSC-adjacent (cholestatic/autoimmune liver) paper(s), no PSC-specific paper."
                    f"{where} Most recent: \"{top['title']}\" (PMID {top['id']}, {top['year']}).")
        years = [e["year"] for e in psc if e["year"]]
        first = sum(1 for e in psc if e["role"] == "first_author")
        last = sum(1 for e in psc if e["role"] == "last_author")
        top = next((e for e in psc if e["swiss_affiliation"]), psc[0])
        span = f" ({min(years)}-{max(years)})" if years else ""
        extra = f" Plus {len(adj)} PSC-adjacent paper(s)." if adj else ""
        return (f"Author of {len(psc)} PSC paper(s){span}, first author on {first} and last author on {last}."
                f"{extra}{where} Most recent with Swiss affiliation: \"{top['title']}\" (PMID {top['id']}, {top['year']}).")


def build_pubmed_authors():
    return copy_to_silver("pubmed_authors")


def build_pubmed_ercp():
    return copy_to_silver("pubmed_ercp")


def build_pubmed_coauthors():
    return copy_to_silver("pubmed_coauthors")


SOURCES = {"pubmed": PubMedSilver, "pubmed_authors": build_pubmed_authors, "pubmed_ercp": build_pubmed_ercp, "pubmed_coauthors": build_pubmed_coauthors}
