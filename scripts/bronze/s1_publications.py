import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timezone

import requests
from lxml import etree

from scripts import config
from scripts.common import BaseConnector, alnum, fold, parse_person_name
from scripts.config import read_json


log = logging.getLogger(__name__)
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _text(el) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


class PubMedConnector(BaseConnector):
    name = "pubmed"

    def __init__(self, project):
        super().__init__(project)
        self.min_interval = 0.11 if config.NCBI_API_KEY else 0.35

    def _params(self, **extra) -> dict:
        params = {"db": "pubmed", "tool": config.TOOL_NAME}
        if config.NCBI_API_KEY:
            params["api_key"] = config.NCBI_API_KEY
        if config.NCBI_EMAIL:
            params["email"] = config.NCBI_EMAIL
        params.update(extra)
        return params

    def build_term(self) -> str:
        disease = self.cfg["disease_query"]
        relevance = self.project.get("relevance", {})
        if relevance.get("include_adjacent"):
            disease = f"({disease}) OR ({relevance['adjacent_pubmed_query']})"
        country = config.load_country(self.project["country_config"])
        terms = sorted({*country["name_variants"], *country["city_aliases"]})
        affiliation = " OR ".join(f'"{t}"[ad]' for t in terms)
        return f"({disease}) AND ({affiliation})"

    def search(self, term: str):
        r = self._get(f"{EUTILS}/esearch.fcgi",
                      self._params(term=term, usehistory="y", retmax=0, retmode="json"))
        res = r.json()["esearchresult"]
        return int(res["count"]), res["webenv"], res["querykey"]

    def fetch_batch(self, webenv: str, query_key: str, start: int, size: int) -> bytes:
        r = self._get(f"{EUTILS}/efetch.fcgi",
                      self._params(query_key=query_key, WebEnv=webenv, retstart=start,
                                   retmax=size, rettype="abstract", retmode="xml"))
        return r.content

    def parse(self, xml_bytes: bytes, collected_at: str) -> list[dict]:
        root = etree.fromstring(xml_bytes)
        records = []
        for art in root.findall("PubmedArticle"):
            pmid = art.findtext("MedlineCitation/PMID")
            author_els = art.findall(".//AuthorList/Author")
            authors = []
            for i, a in enumerate(author_els, start=1):
                authors.append({
                    "position": i,
                    "is_first": i == 1,
                    "is_last": i == len(author_els),
                    "last_name": a.findtext("LastName"),
                    "fore_name": a.findtext("ForeName"),
                    "initials": a.findtext("Initials"),
                    "collective_name": a.findtext("CollectiveName"),
                    "orcid": next(iter(a.xpath("Identifier[@Source='ORCID']/text()")), None),
                    "affiliations": [_text(x) for x in a.findall("AffiliationInfo/Affiliation")],
                })
            abstract = " ".join(
                (f"{t.get('Label')}: " if t.get("Label") else "") + _text(t)
                for t in art.findall(".//Abstract/AbstractText"))
            year = art.findtext(".//JournalIssue/PubDate/Year")
            if not year:
                m = re.search(r"\d{4}", art.findtext(".//JournalIssue/PubDate/MedlineDate") or "")
                year = m.group(0) if m else None
            records.append({
                "source": self.name,
                "source_record_id": pmid,
                "source_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "collected_at": collected_at,
                "pmid": pmid,
                "doi": next(iter(art.xpath(".//PubmedData/ArticleIdList/ArticleId[@IdType='doi']/text()")), None),
                "title": _text(art.find(".//ArticleTitle")),
                "abstract": abstract,
                "journal": art.findtext(".//Journal/Title"),
                "year": int(year) if year else None,
                "month": art.findtext(".//JournalIssue/PubDate/Month"),
                "publication_types": [_text(x) for x in art.findall(".//PublicationTypeList/PublicationType")],
                "keywords": [_text(x) for x in art.findall(".//KeywordList/Keyword")],
                "mesh_terms": [_text(x) for x in art.findall(".//MeshHeading/DescriptorName")],
                "author_count": len(authors),
                "authors": authors,
            })
        return records

    def fetch(self):
        term = self.build_term()
        count, webenv, query_key = self.search(term)
        log.info("PubMed: %d records match: %s", count, term)
        size = self.cfg.get("batch_size", 200)
        collected_at = datetime.now(timezone.utc).isoformat()
        records = []
        for start in range(0, count, size):
            xml = self.fetch_batch(webenv, query_key, start, size)
            records.extend(self.parse(xml, collected_at))
            log.info("PubMed: fetched %d/%d", len(records), count)
        return records, {"term": term, "reported_count": count}


METHOD_VERSION = 2
LIVER = ('hepat*[tiab] OR liver[tiab] OR cirrho*[tiab] OR cholest*[tiab] OR biliary[tiab] OR cholangi*[tiab] OR "Liver Diseases"[MeSH Terms] '
         'OR "Biliary Tract Diseases"[MeSH Terms]')
IBD = '"inflammatory bowel"[tiab] OR crohn*[tiab] OR colitis[tiab] OR IBD[tiab] OR "Inflammatory Bowel Diseases"[MeSH Terms]'
EFETCH_BATCH = 100


def _norm(s: str) -> str:
    return fold(s or "").replace("-", " ").lower().strip()


class PubMedAuthorsConnector(PubMedConnector):
    name = "pubmed_authors"

    def identity(self, full_name: str) -> dict:
        parsed = parse_person_name(full_name)
        words = parsed["full_name"].split()
        first = words[0]
        surnames = {words[-1]}
        if len(words) >= 3 and len(words[-2].strip(".")) > 1:
            surnames.add(" ".join(words[-2:]))
        known = "".join(p[0] for p in first.replace(".", "").split("-") if p).upper()
        middle = [w.strip(".") for w in words[1:-1] if len(w.strip(".")) == 1]
        known += "".join(m.upper() for m in middle)
        aliases = config.review()["verification"].get("author_aliases", {}).get(full_name, [])
        alias_keys = []
        for a in aliases:
            sur, _, ini = a.rpartition(" ")
            alias_keys.append((_norm(sur), ini[:1].lower()))
        return {"surnames": {_norm(s) for s in surnames}, "first": fold(first)[:1].lower(), "known": known.lower(), "aliases": alias_keys}

    def name_variants(self, full_name: str, orcid: str | None) -> str:
        parsed = parse_person_name(full_name)
        words = parsed["full_name"].split()
        initial = fold(words[0])[:1].upper()
        surnames = {words[-1]}
        if len(words) >= 3 and len(words[-2].strip(".")) > 1:
            surnames.add(" ".join(words[-2:]))
        parts = [f'"{s.replace(chr(34), "")} {initial}*"[au]' for s in sorted(surnames)]
        if orcid:
            parts.append(f'"{orcid}"[auid]')
        for sur, ini in self.identity(full_name)["aliases"]:
            parts.append(f'"{sur} {ini.upper()}*"[au]')
        return "(" + " OR ".join(parts) + ")"

    def search_ids(self, term: str) -> tuple[int, list[str]]:
        import time
        for attempt in range(4):
            r = self._get(f"{EUTILS}/esearch.fcgi", self._params(term=term, retmax=1000, retmode="json"))
            res = r.json().get("esearchresult", {})
            if "count" in res:
                return int(res["count"]), res["idlist"]
            time.sleep(3 * (attempt + 1))
        raise RuntimeError("PubMed returned no count for: " + term[:80])

    count_and_ids = search_ids

    def read_papers(self, pmids: list[str], cache: dict) -> None:
        todo = [p for p in pmids if p not in cache]
        place = self._swiss_rx()
        for i in range(0, len(todo), EFETCH_BATCH):
            chunk = todo[i:i + EFETCH_BATCH]
            r = self._get(f"{EUTILS}/efetch.fcgi", self._params(id=",".join(chunk), retmode="xml"))
            root = etree.fromstring(r.content)
            seen = set()
            for art in root.iter("PubmedArticle"):
                pmid = art.findtext(".//MedlineCitation/PMID")
                authors, swiss_any = [], False
                for a in art.findall(".//AuthorList/Author"):
                    ln, ini = a.findtext("LastName"), a.findtext("Initials")
                    affs = [x.text or "" for x in a.findall("AffiliationInfo/Affiliation")]
                    swiss_any = swiss_any or any(place.search(_norm(x)) for x in affs)
                    if ln and ini:
                        authors.append((_norm(ln), ini.lower(), affs))
                cache[pmid] = {"authors": authors, "swiss_any": swiss_any}
                seen.add(pmid)
            for p in chunk:
                cache.setdefault(p, {"authors": [], "swiss_any": False})

    def _swiss_rx(self):
        if not hasattr(self, "_rx"):
            country = config.load_country(self.project["country_config"])
            terms = sorted({_norm(t) for t in (*country["name_variants"], *country["city_aliases"])}, key=len, reverse=True)
            self._rx = re.compile(r"(?<![a-z])(" + "|".join(re.escape(t) for t in terms) + r")(?![a-z])")
        return self._rx

    def is_theirs(self, paper: dict, ident: dict) -> bool:
        place = self._swiss_rx()
        for sur, ini, affs in paper["authors"]:
            ok_name = (sur in ident["surnames"] and ini.startswith(ident["first"])
                       and (len(ident["known"]) < 2 or len(ini) < 2 or ini[: len(ident["known"])] == ident["known"] or ini[1:2] == ident["known"][1:2])
                       ) or any(sur == s and ini.startswith(f) for s, f in ident["aliases"])
            if not ok_name:
                continue
            if affs:
                if any(place.search(_norm(x)) for x in affs):
                    return True
            elif paper["swiss_any"]:
                return True
        return False

    def latest_paper(self, ids: list[str]) -> dict | None:
        if not ids:
            return None
        res = self._get(f"{EUTILS}/esummary.fcgi", self._params(id=",".join(ids[:200]), retmode="json")).json()["result"]
        best = None
        for pid in ids[:200]:
            s_ = res.get(pid) or {}
            y = (s_.get("pubdate") or s_.get("epubdate") or "")[:4]
            if y.isdigit() and (best is None or int(y) > best[0] or (int(y) == best[0] and (s_.get("sortpubdate") or "") > best[2])):
                best = (int(y), pid, s_.get("sortpubdate") or "", s_)
        if not best:
            return None
        year, pid, _, s_ = best
        return {"year": year, "pmid": pid, "title": (s_.get("title") or "")[:160], "url": f"https://pubmed.ncbi.nlm.nih.gov/{pid}/", "pubdate": s_.get("pubdate")}

    def count_for(self, full_name: str, orcid: str | None, base_extra: str, cache: dict, topics: bool = False) -> dict:
        country = config.load_country(self.project["country_config"])
        place = " OR ".join(f'"{t}"[ad]' for t in sorted({*country["name_variants"], *country["city_aliases"]}))
        lo, hi = self.project["scoring_windows"]["publications"]
        window = f'("{lo}"[dp] : "{hi}"[dp])'
        who = self.name_variants(full_name, orcid)
        base = f"{who} AND ({place}) AND {window}"
        ident = self.identity(full_name)
        _, hep_ids = self.search_ids(f"{base} AND ({self.cfg['hepgi_query']})")
        _, chol_ids = self.search_ids(f"{base} AND ({self.cfg['cholestatic_rare_liver_query']})")
        self.read_papers(sorted({*hep_ids, *chol_ids}), cache)
        hep = [p for p in hep_ids if self.is_theirs(cache[p], ident)]
        chol = [p for p in chol_ids if self.is_theirs(cache[p], ident)]
        out = {"query": who, "hep": hep, "chol": chol, "rejected": len(hep_ids) - len(hep), "who": who}
        if topics:
            _, liver_ids = self.search_ids(f"{base} AND ({LIVER})")
            _, ibd_ids = self.search_ids(f"{base} AND ({IBD})")
            out.update({"liver": len(set(hep) & set(liver_ids)), "ibd": len(set(hep) & set(ibd_ids)), "latest": self.latest_paper(hep)})
        return out

    def fetch(self):
        gold = config.GOLD_DIR / "kols.json"
        if not gold.exists():
            raise FileNotFoundError("Run `python -m scripts.run gold` first: this pass needs the KOL names.")
        g = read_json(gold)
        kols = (g["kols"] + [{"name": r["name"], "orcid": None} for r in g["network_only"] + g["needs_review"]]
                + [{"name": r["name"], "orcid": None} for r in g["not_in_list"] if r["tier"] == "research_only"])
        seen, pool = set(), []
        for k in kols:
            if alnum(k["name"]) not in seen:
                seen.add(alnum(k["name"]))
                pool.append(k)
        lo, hi = self.project["scoring_windows"]["publications"]
        kol_names = {k["name"] for k in g["kols"]}
        prev = {r["kol_name"]: r for r in config.read_bronze(self.name)["records"] if r.get("method_version") == METHOD_VERSION} if config.has_bronze(self.name) else {}
        cache, records = {}, []
        for k in pool:
            if k["name"] in prev and (k["name"] not in kol_names or "liver_papers" in prev[k["name"]]):
                records.append(prev[k["name"]])
                continue
            c = self.count_for(k["name"], k.get("orcid"), "", cache, topics=k["name"] in kol_names)
            records.append({
                "source": self.name, "source_record_id": alnum(k["name"]),
                "source_url": "https://pubmed.ncbi.nlm.nih.gov/?term=" + c["who"].replace(" ", "+"),
                "collected_at": datetime.now(timezone.utc).isoformat(), "kol_name": k["name"], "author_query": c["who"], "window": [lo, hi],
                "hepatology_gi_papers": len(c["hep"]), "hepatology_gi_pmids": c["hep"],
                "cholestatic_rare_liver_papers": len(c["chol"]), "cholestatic_rare_liver_pmids": c["chol"],
                "rejected_by_author_check": c["rejected"], "method_version": METHOD_VERSION,
                **({"liver_papers": c["liver"], "ibd_papers": c["ibd"], "latest_paper": c["latest"]} if "liver" in c else {}),
                "method": "author name with initials wildcard + Swiss affiliation + window; every paper verified on its author list (surname, initials, Swiss affiliation of that author)"})
            log.info("%-35s hep/GI=%3d  cholestatic/rare=%3d  rejected=%d", k["name"], len(c["hep"]), len(c["chol"]), c["rejected"])
        return records, {"window": [lo, hi], "kols_queried": len(pool), "method_version": METHOD_VERSION}


def run_pubmed_ercp():
    project = config.load_project()
    conn = PubMedConnector(project)
    country = config.load_country()
    place = " OR ".join(f'"{t}"[ad]' for t in sorted({*country["name_variants"], *country["city_aliases"]}))
    erc = '("ERCP"[tiab] OR "endoscopic retrograde cholangiopancreatography"[tiab] OR "Cholangiopancreatography, Endoscopic Retrograde"[MeSH Terms] OR "endoscopic retrograde"[tiab])'
    term = f'{erc} AND ({place}) AND ("2016"[dp] : "2026"[dp])'
    count, webenv, qk = conn.search(term)
    recs = []
    for start in range(0, count, 200):
        recs += conn.parse(conn.fetch_batch(webenv, qk, start, 200), "")
    swiss_rx = re.compile("|".join(re.escape(fold(t)) for t in {*country["name_variants"], *country["city_aliases"]}))
    by_author = defaultdict(lambda: {"papers": set(), "first_last": 0, "years": []})
    for r in recs:
        n = len(r["authors"])
        for a in r["authors"]:
            if not a.get("last_name") or not any(swiss_rx.search(fold(x)) for x in a["affiliations"]):
                continue
            key = (fold(a["last_name"]), fold((a["fore_name"] or a["initials"] or "")[:1]))
            d = by_author[key]
            d["name"] = f"{a['fore_name'] or a['initials']} {a['last_name']}"
            d["papers"].add(r["pmid"])
            d["first_last"] += a["position"] in (1, n)
            d["years"].append(r["year"])
            d["aff"] = (a["affiliations"] or [""])[0][:90]
    gold = read_json(config.GOLD_DIR / "kols.json")["kols"]
    ours = {}
    for k in gold:
        p = parse_person_name(k["name"])
        w = [fold(x).strip(".") for x in p["full_name"].replace("-", " ").split()]
        ours[k["name"]] = [(s, w[0][:1]) for s in w[1:]]
    rows = []
    for key, d in by_author.items():
        kol = next((n for n, ks in ours.items() if key in ks), None)
        rows.append({"author": d["name"], "ercp_papers_2016_2026": len(d["papers"]), "first_or_last_author": d["first_last"], "latest_year": max(y for y in d["years"] if y),
                     "affiliation_example": d["aff"], "in_our_kol_list": kol})
    rows.sort(key=lambda r: -r["ercp_papers_2016_2026"])
    path = config.save_bronze("pubmed_ercp", {"source": "pubmed_ercp", "collected_at": datetime.now(timezone.utc).isoformat(), "pubmed_ercp_papers_swiss": count, "record_count": len(rows), "records": rows})
    print("ERCP papers with a Swiss affiliation, 2016-2026:", count)
    for r in rows[:28]:
        print(f"{r['ercp_papers_2016_2026']:3} papers ({r['first_or_last_author']:2} first/last, latest {r['latest_year']}) {r['author'][:26]:26} KOL={str(r['in_our_kol_list'])[:24]:24} | {r['affiliation_example'][:60]}")
    return path


if __name__ == "__main__":
    run_pubmed_ercp()


S = requests.Session()


def keys_for(name: str, aliases: list[str]) -> set[str]:
    words = parse_person_name(name)["full_name"].split()
    ini = fold(words[0])[:1].lower()
    out = {fold(words[-1]).replace("-", " ").lower() + " " + ini}
    if len(words) >= 3:
        out.add(fold(" ".join(words[-2:])).replace("-", " ").lower() + " " + ini)
    for a in aliases:
        p = a.rsplit(" ", 1)
        out.add(fold(p[0]).replace("-", " ").lower() + " " + p[1][:1].lower())
    return out


def fetch(pmids: list[str]) -> list:
    params = {"db": "pubmed", "tool": config.TOOL_NAME, "id": ",".join(pmids), "retmode": "xml"}
    if config.NCBI_API_KEY:
        params["api_key"] = config.NCBI_API_KEY
    for attempt in range(4):
        r = S.post(f"{EUTILS}/efetch.fcgi", data=params, timeout=90)
        if r.ok:
            return list(etree.fromstring(r.content).iter("PubmedArticle"))
        time.sleep(3 * (attempt + 1))
    raise RuntimeError("efetch failed")


def run_pubmed_coauthors():
    sh = config.read_json(config.GOLD_DIR / "shortlist.json")["shortlist"]
    bronze = {r["kol_name"]: r for r in config.read_bronze("pubmed_authors")["records"]}
    aliases = config.review()["verification"].get("author_aliases", {})
    kol_keys = {x["name"]: keys_for(x["name"], aliases.get(x["name"], [])) for x in sh}
    pmids = sorted({p for x in sh for p in bronze[x["name"]]["hepatology_gi_pmids"]})
    papers = {}
    for i in range(0, len(pmids), 150):
        for art in fetch(pmids[i:i + 150]):
            pmid = art.findtext(".//PMID")
            year = art.findtext(".//JournalIssue/PubDate/Year") or (art.findtext(".//JournalIssue/PubDate/MedlineDate") or "")[:4]
            auths = []
            for a in art.findall(".//AuthorList/Author"):
                ln, ini = a.findtext("LastName"), a.findtext("Initials")
                if ln and ini:
                    auths.append(fold(ln).replace("-", " ").lower() + " " + ini[0].lower())
            hits = {}
            for n, ks in kol_keys.items():
                pos = [j for j, a in enumerate(auths) if a in ks]
                if pos:
                    hits[n] = {"position": pos[0] + 1, "first_or_last": pos[0] == 0 or pos[0] == len(auths) - 1}
            papers[pmid] = {"year": year, "n_authors": len(auths), "title": (art.findtext(".//ArticleTitle") or "")[:160], "kols": hits}
        time.sleep(0.2)
    return config.save_bronze("pubmed_coauthors", {
        "source": "pubmed_coauthors", "collected_at": datetime.now(timezone.utc).isoformat(), "record_count": len(papers),
        "method": "PubMed efetch author lists; the shortlisted KOLs found on each paper (surname + first initial, plus hand-found spellings)",
        "kols": sorted(kol_keys), "records": papers})


SOURCES = {"pubmed": PubMedConnector, "pubmed_authors": PubMedAuthorsConnector, "pubmed_ercp": run_pubmed_ercp, "pubmed_coauthors": run_pubmed_coauthors}
