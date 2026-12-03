import logging
import re
from datetime import datetime, timezone

import pymupdf
from bs4 import BeautifulSoup

from scripts import config
from scripts.common import BaseConnector, TITLE_START, page_lines, stamp


class SwissHepaDirectoryConnector(BaseConnector):
    name = "swisshepa_directory"

    def fetch(self):
        url = self.cfg["url"]
        lines = page_lines(self, url)
        records, ctx, cur, ts = [], [], None, stamp()
        for l in lines:
            if re.fullmatch(r"[A-Z]{2}", l) and l in self.cfg["cantons"]:
                cur, ctx = None, []
                pass
                continue
            if TITLE_START.match(l) and len(l.split()) <= 9 and "@" not in l:
                cur = {"name": l, "hospital": list(ctx), "role": [], "email": None}
                records.append({"source": self.name, "source_record_id": f"hepa_dir:{len(records)}:{l}", "source_url": url, "collected_at": ts, **cur})
                continue
            if cur is None:
                ctx.append(l)
            else:
                rec = records[-1]
                if "@" in l:
                    rec["email"] = l
                elif not (l.startswith("+41") or l.startswith("www") or l.startswith("http")):
                    if len(rec["role"]) < 2 and len(l) < 120:
                        rec["role"].append(l)
        return records, {"url": url, "entries": len(records)}


log = logging.getLogger(__name__)


class SggConnector(BaseConnector):
    name = "sgg"

    def fetch(self):
        url = self.cfg["board_url"]
        collected_at = datetime.now(timezone.utc).isoformat()
        soup = BeautifulSoup(self._get(url).text, "lxml")
        records = []
        for block in soup.select("div.ce-bodytext"):
            strong = block.find("strong")
            if not strong:
                continue
            role = block.find("h2")
            paragraphs = block.find_all("p")
            lines = [ln.strip() for p in paragraphs for ln in p.get_text("\n").split("\n") if ln.strip()]
            name = strong.get_text(" ", strip=True)
            detail = [ln for ln in lines if ln != name]
            city = next((m.group(1) for ln in reversed(detail) if (m := re.match(r"\d{4}\s+(.+)$", ln))), None)
            records.append({
                "source": self.name, "source_record_id": f"BOARD::{name}", "source_url": url,
                "collected_at": collected_at, "record_type": "board_member",
                "organisation": self.cfg["organisation"],
                "role": role.get_text(" ", strip=True) if role else "Board member",
                "name": name, "institution_lines": detail, "city": city,
            })
        log.info("SGG-SSG: %d board members", len(records))
        return records, {"board_url": url}


PDF_DIR = config.INPUTS_DIR / "manual" / "pdfs"
TITLE = r"(?:Prof\.?|PD|Dr\.?ssa|Dre|Dr\.?|med\.?|phil\.?|nat\.?|h\.c\.|Dr)"
TITLE_RUN = re.compile(rf"^(?:{TITLE}\s+)+", re.I)
PERSON_START = re.compile(rf"^(?:{TITLE}\s+)+\S", re.I)
CANTON_END = re.compile(r"\(([A-Z]{2})\)\s*$")


def lines_from(pdf_path, start_marker: str) -> list[str]:
    text = "\n".join(page.get_text() for page in pymupdf.open(pdf_path))
    i = text.find(start_marker)
    if i < 0:
        raise ValueError(f"marker {start_marker!r} not found in {pdf_path.name}")
    return [l.strip() for l in text[i + len(start_marker):].splitlines() if l.strip()]


def clean_name(raw: str) -> str:
    name = re.sub(r"\(.*?\)|,.*$", "", raw).strip()
    return TITLE_RUN.sub("", name).strip()


def parse_nuc5(lines: list[str]) -> list[dict]:
    people, cur = [], None
    for l in lines:
        if l.startswith("N° d'étude") or l.startswith("Annonce de recrutement") or re.match(r"Page \d de \d", l):
            continue
        if re.match(r"Conta(?:ct|tt)", l, re.I):
            if cur:
                who = re.sub(r"^Conta\w*\s*:\s*", "", l, flags=re.I)
                cur["contact_line"] = who
                cur["contact_email"] = (re.search(r"[\w.\-]+@[\w.\-]+", who) or [None])[0]
                cur["contact_phone"] = (re.search(r"\+41[\d ]+\d", who) or [None])[0]
                cur["contact_is_self"] = clean_name(cur["raw_name"]).lower() in who.lower()
                people.append(cur)
                cur = None
            continue
        if PERSON_START.match(l) and cur is None:
            cur = {"raw_name": l, "institution_lines": []}
        elif cur is not None:
            cur["institution_lines"].append(l)
    return people


def parse_board(lines: list[str]) -> list[dict]:
    people = []
    for l in lines:
        if l == ":":
            continue
        m = CANTON_END.search(l)
        if not m:
            break
        people.append({"raw_name": l, "institution_lines": [], "canton": m.group(1)})
    return people


class SwissHepaDocsConnector(BaseConnector):
    name = "swisshepa_docs"

    def fetch(self):
        records, collected_at = [], datetime.now(timezone.utc).isoformat()
        for doc in self.cfg["documents"]:
            if doc["kind"] == "advisory_board_web":
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(self._get(doc["url"]).content, "lxml")
                lines = [re.sub(r"\s+", " ", l).strip() for l in soup.get_text(chr(10), strip=True).splitlines()]
                found = [{"raw_name": l, "institution_lines": [], "canton": CANTON_END.search(l).group(1)}
                         for l in lines if CANTON_END.search(l) and PERSON_START.match(l)]
                for p in found:
                    name = clean_name(p["raw_name"])
                    records.append({"source": self.name, "source_record_id": f"advisory_board:{re.sub(r'[^a-z]', '', name.lower())}",
                                    "source_url": doc["url"], "collected_at": collected_at, "kind": "advisory_board", "year": doc["year"],
                                    "trial": None, "name": name, "raw_name": p["raw_name"], "institution_lines": [], "canton": p["canton"],
                                    "contact_email": None, "contact_phone": None, "contact_is_self": None, "local_file": None})
                log.info("advisory_board (web): %d people", len(found))
                continue
            path = PDF_DIR / doc["file"]
            if not path.exists():
                log.warning("missing %s - save the PDF there first", path)
                continue
            lines = lines_from(path, doc["section_start"])
            found = parse_nuc5(lines) if doc["kind"] == "nuc5_site_list" else parse_board(lines)
            for p in found:
                name = clean_name(p["raw_name"])
                records.append({
                    "source": self.name, "source_record_id": f"{doc['kind']}:{re.sub(r'[^a-z]', '', name.lower())}",
                    "source_url": doc["url"], "collected_at": collected_at, "kind": doc["kind"], "year": doc["year"],
                    "trial": doc.get("trial"), "name": name, "raw_name": p["raw_name"],
                    "institution_lines": p["institution_lines"], "canton": p.get("canton"),
                    "contact_email": p.get("contact_email"), "contact_phone": p.get("contact_phone"),
                    "contact_is_self": p.get("contact_is_self"), "local_file": str(path.relative_to(config.BASE_DIR))})
            log.info("%s: %d people", doc["kind"], len(found))
        return records, {"documents": [d.get("file") or d["url"] for d in self.cfg["documents"]]}


SOURCES = {"swisshepa_directory": SwissHepaDirectoryConnector, "sgg": SggConnector, "swisshepa_docs": SwissHepaDocsConnector}
