import logging
import re
import warnings

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from lxml import etree

from scripts import config
from scripts.common import _word, fold, parse_person_name
from scripts.config import read_json, save_json

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
log = logging.getLogger("verify")
H = {"User-Agent": f"{config.TOOL_NAME}/0.1"}
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"


def name_tokens(name: str):
    p = parse_person_name(name)
    w = [fold(x).strip(".") for x in p["full_name"].replace("-", " ").split()]
    return w[0], w[1:]


def page_text(url: str, cache: dict) -> str | None:
    if url not in cache:
        try:
            m = re.match(r"https://clinicaltrials\.gov/study/(NCT\d+)", url)
            r = requests.get(f"https://clinicaltrials.gov/api/v2/studies/{m.group(1)}" if m else url, headers=H, timeout=30)
            r.raise_for_status()
            if m:
                cache[url] = fold(r.text)
            elif url.lower().split("?")[0].endswith(".pdf") or r.content[:5] == b"%PDF-":
                import pymupdf
                cache[url] = fold(" ".join(pg.get_text() for pg in pymupdf.open(stream=r.content, filetype="pdf")))
            else:
                s = BeautifulSoup(r.content, "lxml")
                for t in s(["script", "style"]):
                    t.decompose()
                cache[url] = fold(s.get_text(" ", strip=True))
        except Exception as exc:
            log.warning("cannot fetch %s: %s", url, exc)
            cache[url] = None
    return cache[url]


def newer_edition(text: str, year) -> bool:
    years = {int(y) for y in re.findall(r"\b\d{1,2}\.\d{1,2}\.(20\d{2})\b", text)}
    return bool(year) and bool(years) and int(year) not in years and max(years) > int(year)


def fetch_pubmed(pmids: list[str], swiss_terms: list[str]) -> dict:
    out = {}
    for i in range(0, len(pmids), 100):
        params = {"db": "pubmed", "id": ",".join(pmids[i:i + 100]), "retmode": "xml", "tool": config.TOOL_NAME}
        if config.NCBI_API_KEY:
            params["api_key"] = config.NCBI_API_KEY
        root = etree.fromstring(requests.post(EUTILS, data=params, headers=H, timeout=60).content)
        for art in root.findall("PubmedArticle"):
            pmid = art.findtext("MedlineCitation/PMID")
            year = art.findtext(".//JournalIssue/PubDate/Year") or (re.search(r"\d{4}", art.findtext(".//JournalIssue/PubDate/MedlineDate") or "") or [None])[0]
            authors = art.findall(".//AuthorList/Author")
            out[pmid] = {"year": int(year) if year else None, "n": len(authors), "authors": [
                {"last": fold(a.findtext("LastName")), "fore": fold(a.findtext("ForeName")), "pos": j + 1,
                 "aff": fold(" ".join("".join(x.itertext()) for x in a.findall("AffiliationInfo/Affiliation")))}
                for j, a in enumerate(authors)]}
    return out


def check_paper(first: str, last: str, ev: dict, rec: dict | None, swiss: list[str]) -> dict:
    if not rec:
        return {"ok": False, "problem": "pmid_not_found_live"}
    hit = None
    for a in rec["authors"]:
        lastw = a["last"].replace("-", " ").split()
        if any(part in lastw for part in last) and (a["fore"].replace("-", " ").startswith(first[:1]) if a["fore"] else False):
            hit = a
            break
    if not hit:
        return {"ok": False, "problem": "author_not_on_paper"}
    role = "first_author" if hit["pos"] == 1 else "last_author" if hit["pos"] == rec["n"] else "middle_author"
    swiss_ok = any(_word(t, hit["aff"]) for t in swiss)
    problems = []
    if ev["role"] in ("first_author", "last_author") and ev["role"] != role:
        problems.append(f"role_stored_{ev['role']}_live_{role}")
    if rec["year"] and ev["year"] and rec["year"] != ev["year"]:
        problems.append(f"year_stored_{ev['year']}_live_{rec['year']}")
    if not swiss_ok and ev.get("swiss_affiliation"):
        problems.append("author_affiliation_not_swiss")
    return {"ok": not problems, "problem": ";".join(problems) or None, "live_role": role,
            "note": None if (swiss_ok or ev.get("swiss_affiliation")) else "paper_counted_without_swiss_affiliation_on_it"}


def run():
    country = config.load_country()
    swiss = sorted({fold(t) for t in [*country["name_variants"], *country["city_aliases"], "suisse", "schweiz", "svizzera"]})
    kols = read_json(config.GOLD_DIR / "kols.json")["kols"]
    pmids = sorted({e["id"] for k in kols for e in k["evidence"] if e["type"] == "paper"})
    log.info("re-fetching %d PubMed records live", len(pmids))
    live = fetch_pubmed(pmids, swiss)
    cache, results = {}, []
    for k in kols:
        first, last = name_tokens(k["name"])
        checks = []
        for e in k["evidence"]:
            if e["type"] == "paper":
                r = check_paper(first, last, e, live.get(e["id"]), swiss)
                checks.append({"kind": "paper", "claim": f"{e['role']} {e['year']} PMID {e['id']}", "url": e["url"], **r})
            else:
                text = page_text(e["url"], cache)
                ok = text is not None and any(_word(part, text) for part in last) and (_word(first, text) or re.search(rf"(?<![a-z]){first[:1]}[. ]", text) is not None)
                checks.append({"kind": e["type"], "claim": f"{e.get('role')} {e.get('title', '')[:60]}", "url": e["url"], "ok": ok,
                               "problem": None if ok else ("page_not_fetched" if text is None else "page_now_shows_a_newer_edition" if newer_edition(text, e.get("year")) else "name_not_on_page")})
        for tr in k.get("team_page_roles", []):
            text = page_text(tr["page_url"], cache)
            ok = text is not None and fold(tr["matched_line"]) in text
            checks.append({"kind": "team_page", "claim": f"{tr['role_class']}: {(tr['role_text'] or '')[:60]}", "url": tr["page_url"],
                           "ok": ok, "problem": None if ok else "matched_line_not_on_page"})
        bad = [c for c in checks if not c["ok"] and c["problem"] != "page_now_shows_a_newer_edition"]
        stale = [c for c in checks if not c["ok"] and c["problem"] == "page_now_shows_a_newer_edition"]
        results.append({"kol_id": k["kol_id"], "name": k["name"], "tier": k["tier"], "checks": len(checks) - len(stale),
                        "failed": len(bad), "problems": bad, "not_recheckable": stale})

    total = sum(r["checks"] for r in results)
    failed = sum(r["failed"] for r in results)
    summary = {"kols": len(results), "claims_checked": total, "claims_failed": failed,
               "pass_rate": round(1 - failed / total, 3) if total else None,
               "kols_with_any_failure": sum(1 for r in results if r["failed"]),
               "not_recheckable_source_replaced": sum(len(r["not_recheckable"]) for r in results),
               "problem_types": {}}
    for r in results:
        for c in r["problems"]:
            for p in (c["problem"] or "").split(";"):
                label = re.sub(r"_(first|last|middle)_author|_\d{4}", "", p)
                key = c["kind"] + ": " + label
                summary["problem_types"][key] = summary["problem_types"].get(key, 0) + 1
    save_json(config.GOLD_DIR / "verification.json", {"summary": summary, "kols": results})
    log.info("verification: %s", summary)
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    run()
