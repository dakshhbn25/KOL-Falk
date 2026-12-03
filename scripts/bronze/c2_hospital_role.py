import logging
import os
import re
import time
import warnings
from datetime import datetime, timezone

import openpyxl
import pymupdf
import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from dotenv import load_dotenv

from scripts import config
from scripts.common import BaseConnector, _word, fold, parse_person_name
from scripts.config import read_json


warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
log = logging.getLogger(__name__)


class HospitalTeamsConnector(BaseConnector):
    name = "hospital_teams"
    min_interval = 1.0

    def fetch(self):
        records, collected_at = [], datetime.now(timezone.utc).isoformat()
        for page in self.cfg["pages"]:
            try:
                resp = self._get(page["url"])
            except Exception as exc:
                log.warning("skipped %s: %s", page["url"], exc)
                records.append({"source": self.name, "source_record_id": page["url"], "source_url": page["url"],
                                "collected_at": collected_at, "hospital_id": page["hospital_id"],
                                "label": page["label"], "error": str(exc), "lines": []})
                continue
            soup = BeautifulSoup(resp.content, "lxml")
            for tag in soup(["script", "style", "nav", "footer", "noscript"]):
                tag.decompose()
            lines = []
            for raw in soup.get_text("\n", strip=True).splitlines():
                line = re.sub(r"\s+", " ", raw).strip()
                if line and (not lines or lines[-1] != line):
                    lines.append(line)
            log.info("%-60s %d lines", page["label"], len(lines))
            records.append({"source": self.name, "source_record_id": page["url"], "source_url": page["url"],
                            "collected_at": collected_at, "hospital_id": page["hospital_id"], "label": page["label"],
                            "role_header_regex": page.get("role_header_regex"), "lines": lines})
        return records, {"pages": len(self.cfg["pages"])}


warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
SKIP_SPECIALTY = re.compile(r"oncolog|nursing", re.I)
SHEETS = (("Network_Societies", "Source", "society"), ("Congress-Event", "Source_URL", "congress"),
          ("N5 swiss cohort study", "Source_URL", "cohort"), ("Clinical Trials", "Evidence_Source", "registry"))


def sheet_rows(wb, name):
    r = list(wb[name].iter_rows(values_only=True))
    return [dict(zip(r[0], x)) for x in r[1:] if x[0]]


class ProfilePagesConnector(BaseConnector):
    name = "profile_pages"
    min_interval = 0.6

    def lines_of(self, url: str, cache: dict) -> list[str] | None:
        if url in cache:
            return cache[url]
        lines = None
        try:
            m = re.match(r"https://clinicaltrials\.gov/study/(NCT\d+)", url)
            resp = self._get(f"https://clinicaltrials.gov/api/v2/studies/{m.group(1)}" if m else url)
            if m:
                lines = [resp.text]
            elif url.lower().endswith(".pdf"):
                lines = [l.strip() for pg in pymupdf.open(stream=resp.content, filetype="pdf") for l in pg.get_text().splitlines() if l.strip()]
            else:
                soup = BeautifulSoup(resp.content, "lxml")
                for tag in soup(["script", "style", "nav", "footer"]):
                    tag.decompose()
                lines = [re.sub(r"\s+", " ", l).strip() for l in soup.get_text(chr(10), strip=True).splitlines()]
                lines = [l for l in lines if l]
        except Exception as exc:
            log.debug("not fetched %s: %s", url, str(exc)[:60])
        cache[url] = lines
        return lines

    def find(self, name: str, lines: list[str]):
        parsed = parse_person_name(name)
        w = [fold(x).strip(".") for x in parsed["full_name"].replace("-", " ").split()]
        first, last = w[0], w[1:]
        if len(lines) == 1:
            t = fold(lines[0])
            return ["name found in the registry record"] if any(_word(p, t) for p in last) and _word(first, t) else None
        for i, l in enumerate(lines):
            fl = fold(l)
            if any(_word(p, fl) for p in last) and (_word(first, " ".join(fold(x) for x in lines[max(0, i - 2):i + 2]))
                                                     or re.search(rf"(?<![a-z]){first[:1]}[. ]", fl)):
                return lines[max(0, i - 1):i + 4]
        return None

    def fetch(self):
        wb = openpyxl.load_workbook(config.input_path(self.cfg["workbook_path"]), data_only=True)
        seeds = [r for r in sheet_rows(wb, "KOL") if r.get("Active") != "No" and not SKIP_SPECIALTY.search(r.get("Primary Specialty") or "")]
        cited = {}
        for sheet, col, kind in SHEETS:
            for r in sheet_rows(wb, sheet):
                for u in str(r.get(col) or "").replace(";", " ").split():
                    if u.startswith("http") and "doi.org" not in u:
                        cited.setdefault(r["KOL_ID"], {}).setdefault(kind, [])
                        if u not in cited[r["KOL_ID"]][kind]:
                            cited[r["KOL_ID"]][kind].append(u)
        collected_at, cache, records, none_found = datetime.now(timezone.utc).isoformat(), {}, [], []
        for s in seeds:
            tries = []
            if s.get("Profile link") and str(s["Profile link"]).startswith("http"):
                tries.append(("profile", str(s["Profile link"])))
            for kind in ("society", "congress", "cohort", "registry"):
                tries += [(kind, u) for u in cited.get(s["KOL_ID"], {}).get(kind, [])]
            hit = None
            for kind, url in tries:
                lines = self.lines_of(url, cache)
                window = self.find(s["KOL_Name"], lines) if lines else None
                if window:
                    hit = (kind, url, window)
                    break
            if not hit:
                none_found.append(s["KOL_Name"])
                continue
            kind, url, window = hit
            records.append({"source": self.name, "source_record_id": s["KOL_ID"], "source_url": url, "collected_at": collected_at,
                            "name": s["KOL_Name"], "page_kind": kind, "pages_tried": len(tries), "window": window,
                            "workbook_institute": s["Primary Institute/Hospital"], "workbook_city": s["City"],
                            "workbook_specialty": s["Primary Specialty"], "workbook_active": s["Active"]})
            log.info("named on %-8s page: %s", kind, s["KOL_Name"])
        return records, {"seeds": len(seeds), "no_cited_page_names_them": none_found}


load_dotenv()
log = logging.getLogger("people_enrichment")
RESEARCH = re.compile(r"lab manager|laborleit|research associate|research assistant|postdoc|post-doc|phd student|doktorand|"
                      r"wissenschaftliche[rn]? mitarbeit|staff scientist|research group|forschungsgruppe|biomedicine|biomedical research|"
                      r"quantitative biomedicine|institute of|institut f", re.I)
DOMAIN_OK = re.compile(r"^(?!.*(researchgate|scholar\.google|academia\.edu|wikipedia))", re.I)
BLOCK = re.compile(r"linkedin\.com|facebook\.com|instagram\.com|xing\.com", re.I)
TITLE = re.compile(r"chefarzt|chefaerztin|leitende[rn]? (?:arzt|aerzt)|oberarzt|oberaerztin|belegarzt|facharzt|medecin|physician|\bdr\. med|prof\. dr\. med|\bpd dr|privatdoz|specialist in|gastroenterologist|hepatologist|primario|caposervizio", re.I)
MEDICAL = re.compile(r"hospital|spital|klinik|clinic|clinique|ospedale|universit|hug|chuv|usz|insel|gastro|hepat|medic|medizin|"
                     r"arzt|physician|doctor|chef|oberarzt|professor|prof\b|centre|center|zentrum|kantonsspital|epatocentro", re.I)


def name_parts(name: str):
    p = parse_person_name(name)
    w = p["full_name"].replace(".", ". ").split()
    return w[0].strip("."), w[-1], p["full_name"]


def pdl(name: str, key: str, city: str | None) -> dict | None:
    first, last, _ = name_parts(name)
    r = requests.get("https://api.peopledatalabs.com/v5/person/enrich", headers={"X-Api-Key": key},
                     params={"first_name": first, "last_name": last, "location": f"{city}, Switzerland" if city else "Switzerland", "min_likelihood": 6}, timeout=60)
    if r.status_code != 200:
        return None
    d = r.json().get("data") or {}
    text = f"{d.get('job_title') or ''} {d.get('job_company_name') or ''} {d.get('job_company_industry') or ''}"
    if (d.get("location_country") or "").lower() != "switzerland" or not MEDICAL.search(text):
        return None
    return {"likelihood": r.json().get("likelihood"), "job_title": d.get("job_title"), "employer": d.get("job_company_name"),
            "industry": d.get("job_company_industry"), "country": d.get("location_country"),
            "profile_url_from_provider": d.get("linkedin_url"), "source": "People Data Labs"}


def tavily(name: str, key: str) -> list[dict]:
    r = requests.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {key}"},
                      json={"query": f'"{name}" Hepatologie Gastroenterologie Arzt Schweiz', "max_results": 6, "search_depth": "basic",
                            "exclude_domains": ["linkedin.com", "facebook.com", "instagram.com", "xing.com"]}, timeout=60)
    r.raise_for_status()
    return r.json().get("results", [])


def judge(name: str, results: list[dict]) -> dict:
    first, last, full = name_parts(name)
    w = [fold(x).strip(".") for x in full.replace("-", " ").split()]
    clinical, research, pages = [], [], []
    for h in results:
        url, text = h.get("url") or "", f"{h.get('title') or ''} {h.get('content') or ''}"
        ft = fold(text)
        if BLOCK.search(url) or not (any(_word(s, ft) for s in w[1:]) and _word(w[0], ft)):
            continue
        pages.append({"title": (h.get("title") or "")[:100], "url": url})
        if RESEARCH.search(text):
            research.append(url)
        elif TITLE.search(fold(text)) and DOMAIN_OK.search(url):
            clinical.append(url)
    return {"web_verdict": "clinical" if clinical else "researcher" if research else "not_found",
            "clinical_pages": clinical[:3], "research_pages": research[:2], "pages": pages[:4]}


def run_people_enrichment():
    pdl_key, tav_key = os.getenv("PDL_API_KEY"), os.getenv("TAVILY_API_KEY")
    gold = read_json(config.GOLD_DIR / "kols.json")
    dec = config.review()["verification"]
    names = [k["name"] for k in gold["kols"]] + list(dec["dropped"])
    city_of = {k["name"]: k["city"] for k in gold["kols"]}
    out, hits = {}, 0
    for n in dict.fromkeys(names):
        rec = {"pdl": None}
        try:
            rec["pdl"] = pdl(n, pdl_key, city_of.get(n))
        except Exception as exc:
            log.warning("pdl failed %s: %s", n, exc)
        try:
            rec.update(judge(n, tavily(n, tav_key)))
        except Exception as exc:
            log.warning("tavily failed %s: %s", n, exc)
            rec.update({"web_verdict": "error", "clinical_pages": [], "research_pages": [], "pages": []})
        hits += bool(rec["pdl"])
        out[n] = rec
        log.info("%-30s pdl=%s web=%s", n, "yes" if rec["pdl"] else "-", rec["web_verdict"])
        time.sleep(0.4)
    path = config.save_bronze("people_enrichment", {"source": "people_enrichment", "collected_at": datetime.now(timezone.utc).isoformat(), "record_count": len(out), "records": out})
    log.info("done: %d people, %d accepted PDL matches", len(out), hits)
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run_people_enrichment()


SOURCES = {"hospital_teams": HospitalTeamsConnector, "profile_pages": ProfilePagesConnector, "people_enrichment": run_people_enrichment}
