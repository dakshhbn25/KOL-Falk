import logging
import os
import re
import warnings
from datetime import datetime, timezone

import openpyxl
import pymupdf
import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from dotenv import load_dotenv

from scripts import config
from scripts.common import BaseConnector, TITLE_START, _word, fold, keyset, page_lines, parse_person_name, stamp
from scripts.config import read_json


log = logging.getLogger(__name__)


class CongressConnector(BaseConnector):
    name = "congress"

    def parse_unibas_program(self, html: str, event: dict, collected_at: str) -> list[dict]:
        soup = BeautifulSoup(html, "lxml")
        records = []
        for i, row in enumerate(soup.select("tr")):
            cells = row.find_all("td")
            if len(cells) < 2 or "event-cell" not in (cells[0].get("class") or []):
                continue
            kind = next((c for c in cells[0].get("class") if c != "event-cell"), "Item")
            detail = cells[1]
            title = next((s.strip() for s in detail.stripped_strings), "")
            speakers = [s.get_text(strip=True).rstrip(",").strip() for s in detail.select("span.speakers")]
            cities = [s.get_text(strip=True) for s in detail.select("span.cities")]
            people = [{"name": n, "city": c} for n, c in zip(speakers, cities) if n]
            records.append({
                "source": self.name,
                "source_record_id": f"{event['name']} {event['year']}::{i:04d}",
                "source_url": event["url"], "collected_at": collected_at, "record_type": "program_item",
                "event": event["name"], "year": event["year"], "falk_event": event.get("falk_event", False),
                "kind": kind,
                "time": cells[0].select_one(".event-time").get_text(strip=True) if cells[0].select_one(".event-time") else None,
                "room": cells[0].select_one(".locations").get_text(strip=True) if cells[0].select_one(".locations") else None,
                "title": title, "people": people,
            })
        return records

    def fetch(self):
        collected_at = datetime.now(timezone.utc).isoformat()
        records = []
        for event in self.cfg["events"]:
            items = self.parse_unibas_program(self._get(event["url"]).text, event, collected_at)
            log.info("Congress %s %s: %d program items", event["name"], event["year"], len(items))
            records += items
        return records, {"events": [f"{e['name']} {e['year']}" for e in self.cfg["events"]]}


load_dotenv()
PEOPLE = re.compile(r"^[A-ZÀ-ÝÄÖÜ][^;,#\[\]|]{2,60}, [^;#\[\]|]{2,40}(;\s*[A-ZÀ-ÝÄÖÜ][^;,#\[\]|]{2,60}, [^;#\[\]|]{2,40})*$")
SSAI_TIME = re.compile(r"^(\d{1,2}:\d{2})\s*[–-]\s*(\d{1,2}:\d{2})$")
ROOM = re.compile(r"^(Sala|Room|Salle|Aula|Saal)\s+\w+", re.I)
SKIP = re.compile(r"registration|coffee|lunch|break|dinner|welcome desk|poster", re.I)


class SsaiConnector(BaseConnector):
    name = "ssai"
    min_interval = 2.0

    def scrape(self, url: str) -> str:
        r = requests.post("https://api.firecrawl.dev/v1/scrape", headers={"Authorization": f"Bearer {os.getenv('FIRECRAWL_API_KEY')}", "Content-Type": "application/json"},
                          json={"url": url, "formats": ["markdown"], "waitFor": 4000, "onlyMainContent": True}, timeout=180)
        r.raise_for_status()
        return (r.json().get("data") or {}).get("markdown") or ""

    def parse(self, md: str, ev: dict, ts: str) -> list[dict]:
        lines = [l.strip() for l in md.splitlines()]
        recs, time, room, title, kind, n = [], None, None, None, None, 0
        for i, l in enumerate(lines):
            if not l:
                continue
            m = SSAI_TIME.match(l)
            if m:
                time, room = f"{m.group(1)}-{m.group(2)}", None
            elif ROOM.match(l):
                room = l
            elif l.startswith("#### "):
                title, kind = l[5:].strip(), "Talk"
            elif l.startswith("## "):
                title, kind = l[3:].strip(), "Session"
            elif title and PEOPLE.match(l) and not l.startswith(("-", "[", "!")):
                if not SKIP.search(title):
                    people = []
                    if re.search(r"\d{2}\.\d{2}\.\d{4}", l) or re.match(r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)", l):
                        title = None
                        continue
                    for part in l.split(";"):
                        nm, _, city = part.strip().rpartition(", ") if part.count(",") == 1 else (part.split(",")[0], ",", ",".join(part.split(",")[1:]))
                        people.append({"name": nm.strip(), "city": city.strip()})
                    n += 1
                    recs.append({"source": self.name, "source_record_id": f"{ev['year']}:{n}", "source_url": ev["url"], "collected_at": ts, "event": ev["event"],
                                 "year": ev["year"], "falk_event": False, "kind": kind, "title": title, "time": time, "room": room, "people": people})
                title = None
        return recs

    def fetch(self):
        ts, records = datetime.now(timezone.utc).isoformat(), []
        for ev in self.cfg["events"]:
            try:
                md = self.scrape(ev["url"])
            except Exception as exc:
                log.warning("SSAI %s not fetched: %s", ev["year"], exc)
                continue
            recs = self.parse(md, ev, ts)
            log.info("SSAI %s: %d chars markdown, %d programme items with people", ev["year"], len(md), len(recs))
            records += recs
        return records, {"events": [e["year"] for e in self.cfg["events"]]}


warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
HOST_RX = re.compile(r"welcome by|begr[üu]ssung|willkommen|host(ed)? by|gastgeber|"+r"\bhost\b", re.I)
COMMITTEE_RX = re.compile(r"scientific committee|organi[sz]ing committee|wissenschaftliche leitung|programmkomitee|comit[ée] scientifique|comit[ée] d.organisation", re.I)
ROLE_RX = [("chair", r"\bchairs?\b|vorsitz|co-?chair|chaired by|session chair"), ("faculty", r"\bfaculty\b"),
           ("speaker", r"speaker|referent|vortrag|presenter|\btalk\b|lecture|intervenant|orateur"),
           ("moderator", r"moderat|mod[ée]rat")]
EVENTS_TIME = re.compile(r"\b\d{1,2}[:.]\d{2}\b")
SKIP_URL = re.compile(r"sgg-sgvc-sasl\.unibas\.ch|ssai-congress\.ch|researchgate|scribd|linkedin", re.I)


class EventsPagesConnector(BaseConnector):
    name = "events_pages"
    min_interval = 0.7

    def lines_of(self, url, cache):
        if url in cache:
            return cache[url]
        out = None
        try:
            resp = self._get(url)
            if url.lower().split("?")[0].endswith(".pdf") or "pdf" in (resp.headers.get("content-type") or ""):
                out = [l.strip() for pg in pymupdf.open(stream=resp.content, filetype="pdf") for l in pg.get_text().splitlines() if l.strip()]
            else:
                soup = BeautifulSoup(resp.content, "lxml")
                for t in soup(["script", "style", "nav", "footer"]):
                    t.decompose()
                out = [re.sub(r"\s+", " ", l).strip() for l in soup.get_text(chr(10), strip=True).splitlines() if l.strip()]
        except Exception as exc:
            log.debug("not fetched %s: %s", url, str(exc)[:60])
        cache[url] = out
        return out

    def fetch(self):
        gold = read_json(config.GOLD_DIR / "kols.json")
        ours = {k["name"]: keyset(k["name"]) for k in gold["kols"]}
        wb = openpyxl.load_workbook(config.input_path(self.cfg["workbook_path"]), data_only=True)
        rows = list(wb["Congress-Event"].iter_rows(values_only=True))
        head = rows[0]
        lo, hi = self.project["scoring_windows"]["congress"]
        ts, cache, records, tried = datetime.now(timezone.utc).isoformat(), {}, [], 0
        for r in rows[1:]:
            c = dict(zip(head, r))
            try:
                year = int(c["Event_Year"])
            except Exception:
                continue
            url = str(c["Source_URL"] or "").split(";")[0].strip()
            if not (lo <= year <= hi) or not url.startswith("http") or SKIP_URL.search(url):
                continue
            name = next((n for n, ks in ours.items() if ks & keyset(c["KOL_Name"])), None) or str(c["KOL_Name"] or "").strip() or None
            if not name:
                continue
            tried += 1
            lines = self.lines_of(url, cache)
            if not lines:
                continue
            p = parse_person_name(name)
            w = [fold(x).strip(".") for x in p["full_name"].replace("-", " ").split()]
            first, last = w[0], w[1:]
            flines = [fold(l) for l in lines]
            hit = None
            for i, fl in enumerate(flines):
                if any(_word(s, fl) for s in last) and (_word(first, " ".join(flines[max(0, i - 1):i + 2])) or re.search(rf"(?<![a-z]){first[:1]}[. ]", fl)):
                    hit = i
                    break
            if hit is None:
                continue
            window = " ".join(lines[max(0, hit - 3):hit + 3])
            near = " ".join(lines[max(0, hit - 1):hit + 2])
            if HOST_RX.search(near):
                role = "host"
            elif COMMITTEE_RX.search(near):
                role = "committee"
            elif re.search(ROLE_RX[0][1], fold(" ".join(lines[max(0, hit - 3):hit + 2]))):
                role = "chair"
            else:
                role = next((k for k, rx in ROLE_RX[1:] if re.search(rx, fold(near))), None)
                if role is None:
                    role = "speaker" if EVENTS_TIME.search(near) else "listed"
            falk = bool(re.search(r"falk", fold(window + " " + url)) or "falk" in fold(" ".join(lines[:40])))
            records.append({"source": self.name, "source_record_id": f"{name}:{year}:{url[-40:]}", "source_url": url, "collected_at": ts, "kol_name": name,
                            "event": str(c["Congress_Name"]), "year": year, "role": role, "falk_event": falk, "window": window[:300]})
            log.info("%-26s %s %-9s falk=%s %s", name, year, role, falk, str(c["Congress_Name"])[:40])
        return records, {"seed_rows_tried": tried, "named_on_page": len(records)}


class FalkFoundationConnector(BaseConnector):
    name = "falk_foundation"
    SWISS = re.compile(r"((?:Prof\.|Professor|PD Dr\.|PD|Dr\.)\s+(?:Dr\.\s+)?(?:med\.\s+)?[^()]{3,70}?)\s*\(([^()]*?Switzerland)\)")

    def fetch(self):
        base, ts, records = self.cfg["base_url"], stamp(), []
        lines = page_lines(self, base + self.cfg["faculty_path"])
        for i, l in enumerate(lines):
            if TITLE_START.match(l) and 2 <= len(l.split()) <= 6 and "and the Falk Foundation" not in l:
                block = " ".join(lines[i:i + 14])
                if re.search(r"Switzerland|Zurich|Zürich", block):
                    records.append({"source": self.name, "source_record_id": f"falk_faculty:{l}", "source_url": base + self.cfg["faculty_path"], "collected_at": ts,
                                    "kind": "international_faculty", "name": l, "event": "Falk Foundation International Faculty", "year": datetime.now().year,
                                    "affiliation": " ".join(lines[i + 1:i + 9])[:220]})
        soup = BeautifulSoup(self._get(base + self.cfg["literature_path"]).content, "lxml")
        items = []
        for a in soup.find_all("a", href=True):
            if "/download-literature/" in a["href"] and "falk-news-symposium" in a["href"]:
                card = a
                for _ in range(6):
                    card = card.parent
                    txt = card.get_text(" ", strip=True)
                    if "Falk News" in txt:
                        break
                m = re.search(r"Falk News - (.+?)\s+([A-Z][\w ]+\([^)]+\),?\s+[A-Za-z]+ [\d\- –to]+,?\s*(20\d\d))", txt)
                items.append((a["href"], (m.group(1) if m else a["href"].split("/")[-2]), int(m.group(3)) if m else None))
        lo, hi = self.cfg["years"]
        for href, title, year in items:
            if year is None or not (lo <= year <= hi):
                continue
            pdf = pymupdf.open(stream=self._get(base + href).content, filetype="pdf")
            text = re.sub(r"\s+", " ", " ".join(p.get_text() for p in pdf))
            seen = set()
            for name, place in self.SWISS.findall(text):
                name = re.sub(r"\s+", " ", name).strip(" ,.")
                if name in seen or len(name.split()) < 3:
                    continue
                seen.add(name)
                records.append({"source": self.name, "source_record_id": f"falk_symposium:{title[:40]}:{name}", "source_url": base + href, "collected_at": ts,
                                "kind": "symposium_speaker", "name": name, "event": title, "year": year, "affiliation": place})
            log.info("Falk '%s' (%s): %d Swiss speakers", title[:50], year, len(seen))
        return records, {"events_in_window": [t for _, t, y in items if y and lo <= y <= hi]}


SOURCES = {"congress": CongressConnector, "ssai": SsaiConnector, "events_pages": EventsPagesConnector, "falk_foundation": FalkFoundationConnector}
