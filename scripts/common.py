import logging
import re
import time
import unicodedata
import warnings
from abc import ABC, abstractmethod
from collections import Counter
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from pydantic import BaseModel, Field
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from scripts import config

log = logging.getLogger(__name__)


class PersonMention(BaseModel):
    mention_id: str
    source: str
    source_record_id: str
    source_url: str
    collected_at: str
    role: str
    full_name: str
    last_name: str | None = None
    fore_name: str | None = None
    initials: str | None = None
    title: str | None = None
    email: str | None = None
    phone: str | None = None
    orcid: str | None = None
    affiliations: list[str] = Field(default_factory=list)
    position: int | None = None
    is_first: bool = False
    is_last: bool = False
    context: dict = Field(default_factory=dict)


class RetryableError(Exception):
    pass


class BaseConnector(ABC):
    name: str = "base"
    min_interval: float = 0.4

    def __init__(self, project: dict):
        self.project = project
        self.cfg = project["sources"][self.name]
        self.session = requests.Session()
        self.session.headers["User-Agent"] = f"{config.TOOL_NAME}/0.1"
        self._last_request = 0.0

    @retry(
        retry=retry_if_exception_type(RetryableError),
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        reraise=True,
    )
    def _get(self, url: str, params: dict | None = None) -> requests.Response:
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        try:
            resp = self.session.get(url, params=params, timeout=30)
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise RetryableError(str(exc)) from exc
        self._last_request = time.monotonic()
        if resp.status_code == 429 or resp.status_code >= 500:
            log.warning("%s returned %s, will retry", url, resp.status_code)
            raise RetryableError(f"HTTP {resp.status_code}")
        resp.raise_for_status()
        return resp

    @abstractmethod
    def fetch(self) -> tuple[list[dict], dict]:
        pass

    def save_raw(self, records: list[dict], query_info: dict):
        payload = {
            "source": self.name,
            "project_id": self.project["project_id"],
            "collected_at": datetime.now(timezone.utc).isoformat(),
            "query": query_info,
            "record_count": len(records),
            "records": records,
        }
        path = config.save_bronze(self.name, payload)
        log.info("saved %d records to %s", len(records), path)
        return path

    def run(self):
        records, query_info = self.fetch()
        return self.save_raw(records, query_info)


TITLE_WORDS = {"prof", "dr", "med", "pd", "phil", "dre", "md", "msc", "dipl", "pharm", "pr",
               "et", "nat", "sc", "rer", "habil", "univ", "hc"}
GENERIC_MARKERS = ("study director", "medical director", "study enquir", "study information",
                   "information center", "clinical trial", "clinical study", "site contact", "study coordinator", "research coordinator")


def strip_titles(words: list[str]) -> tuple[list[str], list[str]]:
    titles = []
    words = list(words)
    while words and words[0].strip(".").lower() in TITLE_WORDS:
        titles.append(words.pop(0))
    while words and words[-1].strip(".").lower() in TITLE_WORDS:
        titles.append(words.pop())
    titles += [w for w in words[1:-1] if w.strip(".").lower() in TITLE_WORDS]
    words = [w for i, w in enumerate(words) if i in (0, len(words) - 1) or w.strip(".").lower() not in TITLE_WORDS]
    return words, titles


def parse_person_name(raw: str) -> dict | None:
    s = re.sub(r"\.(?=[A-Za-z])", ". ", raw.strip())
    words, titles = strip_titles(s.split())
    if not words:
        return None
    last = words[-1]
    fore = " ".join(words[:-1]) or None
    initials = "".join(w[0] for w in fore.replace("-", " ").split()).upper() if fore else None
    return {"full_name": " ".join(words), "last_name": last, "fore_name": fore,
            "initials": initials, "title": " ".join(titles) or None}


def is_generic_role(name: str) -> bool:
    n = name.lower()
    return any(m in n for m in GENERIC_MARKERS)

def fold(s: str | None) -> str:
    s = (s or "").lower().replace("ß", "ss").replace("ø", "o").replace("æ", "ae").replace("ł", "l")
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def alnum(s: str | None) -> str:
    return re.sub(r"[^a-z]", "", fold(s))


def name_keys(full_name: str) -> dict:
    toks = full_name.split()
    surname = alnum(toks[-1].split("-")[-1])
    if len(toks) == 1:
        return {"surname": surname, "first": None, "initial": None}
    first_raw = toks[0]
    key = alnum(first_raw)
    if not key:
        return {"surname": surname, "first": None, "initial": None}
    is_initial = len(key) <= 1 or ("." in first_raw and len(key) <= 3)
    return {"surname": surname, "first": None if is_initial else key, "initial": key[0]}


def signature(keys: dict) -> str:
    return f"{keys['surname']}|{keys['first'] or keys['initial'] or '?'}"


def build_city_finder(aliases: dict):
    canon = {fold(k): v for k, v in aliases.items()}
    pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(k) for k in sorted(aliases, key=len, reverse=True)) + r")(?!\w)", re.I)

    def find(texts: list[str]) -> set[str]:
        return {canon[fold(m.group(1))] for t in texts for m in pattern.finditer(t or "") if fold(m.group(1)) in canon}
    return find


def top_topics(mesh_lists: list[list[str]], ignore: list[str], top: int = 6) -> list[str]:
    ignore_set = {i.lower() for i in ignore}
    c = Counter(t for lst in mesh_lists for t in lst if t.lower() not in ignore_set)
    return [t for t, _ in c.most_common(top)]


def keyset(name: str) -> set[str]:
    p = parse_person_name(name)
    toks = [fold(t).strip(".").replace("ue", "u").replace("oe", "o").replace("ae", "a") for t in p["full_name"].replace("-", " ").split()]
    if len(toks) < 2:
        return {toks[0]} if toks else set()
    first, parts = toks[0], toks[1:]
    return {f"{part}|{first[:1]}" for part in parts}


RE_VISITING = re.compile(r"accredited|accreditato|\bagree\b|belegarzt|consultant externe", re.I)
RE_HEAD = re.compile(r"chefarzt|chefarztin|klinikdirektor|direktor|leiter|leiterin|chef de service|medecin[- ]chef|"
                     r"medecin cheffe|medecin-cheffe|head of|director|chief|responsable du|responsabile|primari|caposervizio", re.I)
RE_DEPUTY = re.compile(r"\bstv\b|stellvertret|deputy|suppleant|\bvice\b|\bvize", re.I)
RE_SENIOR = re.compile(r"leitende|leitender|oberarzt|oberarztin|medecins? adjoints?|medecins? associe|senior consultant|"
                       r"senior physician|medico aggiunto", re.I)
RE_ENDO = re.compile(r"ercp|endoscop|endoskop", re.I)
RE_MAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
RE_MAIL_AT = re.compile(r"([\w.+\-]+)\s*\[at\]\s*([\w\-]+(?:\.[\w\-]+)+)|([\w.+\-]+)\(at\)([\w\-]+(?:\.[\w\-]+)+)")
RE_PHONE = re.compile(r"(?:\+41|0041)[\d ()\-]{8,}\d|0\d{2} \d{3} \d{2} \d{2}")
STOP_LINE = re.compile(r"^(tel|t[ée]l|mail|e-mail|spezialgebiete|sp[ée]cialit[ée]s)\b", re.I)


def classify_role(text: str) -> str | None:
    t = fold(text)
    if RE_VISITING.search(t):
        return "visiting"
    if RE_DEPUTY.search(t) or RE_SENIOR.search(t):
        return "senior_staff"
    if RE_HEAD.search(t):
        return "head_or_director"
    if RE_SENIOR.search(t):
        return "senior_staff"
    return None


def _word(token: str, text: str) -> bool:
    return bool(token) and re.search(rf"(?<![a-z]){re.escape(token)}(?![a-z])", text) is not None


def find_roles(name: str, pages: list[dict]) -> list[dict]:
    parsed = parse_person_name(name)
    if not parsed:
        return []
    words = [fold(w).strip(".") for w in parsed["full_name"].replace("-", " ").split()]
    if len(words) < 2:
        return []
    first, surname_parts = words[0], words[1:]
    out = []
    for page in pages:
        lines, flines = page.get("lines", []), [fold(l) for l in page.get("lines", [])]
        header_re = re.compile(page["role_header_regex"], re.I) if page.get("role_header_regex") else None
        cand = []
        for i, fl in enumerate(flines):
            if not all(_word(p, fl) or _word(p, " ".join(flines[max(0, i - 2):i + 1])) for p in surname_parts[-1:]):
                continue
            near = " ".join(flines[max(0, i - 3):i + 2])
            if not (_word(first, near) or (len(first) <= 1 and re.search(rf"(?<![a-z]){first}", near))):
                continue
            after = []
            for l in lines[i + 1:i + 4]:
                if STOP_LINE.match(fold(l)):
                    break
                after.append(l)
            header = None
            if header_re:
                for l in reversed(lines[:i]):
                    if header_re.search(fold(l)):
                        header = l
                        break
            block = " ".join(lines[i:i + 6])
            emails = RE_MAIL.findall(block) + [(a + "@" + b) if a else (c + "@" + d) for a, b, c, d in RE_MAIL_AT.findall(block)]
            emails = [e for e in dict.fromkeys(x.strip(".") for x in emails if x and "@" in x)]
            phones = [re.sub(r"\s+", " ", x).strip() for x in RE_PHONE.findall(block)]
            personal = [e for e in emails if any(p in fold(e.split("@")[0]) for p in surname_parts)]
            role_text = " | ".join(after[:2]) if after else ""
            role_class = classify_role(role_text) or (classify_role(header) if header else None)
            cand.append({"hospital_id": page["hospital_id"], "page": page["label"], "page_url": page["source_url"],
                        "matched_line": lines[i], "role_text": role_text or header, "section_header": header,
                        "role_class": role_class,
                        "contacts": {"emails": emails[:2], "phones": phones[:2], "email_is_personal": bool(personal)},
                        "endoscopy_mention": bool(RE_ENDO.search(fold(" ".join(lines[i - 1:i + 4]) if i else role_text)))})
        if cand:
            out.append(next((c for c in cand if c["role_class"]), cand[0]))
    order = {"head_or_director": 0, "senior_staff": 1, "visiting": 2, None: 3}
    return sorted(out, key=lambda r: order[r["role_class"]])


warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
TITLE_START = re.compile(r"^(Prof\.|Professor|PD\b|Dr\.|Dre\b|Dr\b)", re.I)
COUNTRIES = {"Switzerland", "Germany", "France", "Italy", "Spain", "United Kingdom", "the Netherlands", "Netherlands", "Belgium", "Austria", "Denmark", "Sweden",
             "Norway", "Finland", "Greece", "Portugal", "Poland", "Croatia", "Israel", "United States", "Canada", "Australia", "Hong Kong", "China", "Japan",
             "India", "Ireland", "Turkey", "Czech Republic", "Hungary", "Romania", "Serbia", "Singapore", "Brazil", "Egypt", "Saudi Arabia", "Lithuania", "Slovenia",
             "Bulgaria", "Argentina", "Mexico", "South Korea", "Taiwan", "Russia", "Ukraine", "Luxembourg", "Iceland", "Estonia", "Latvia", "Cyprus", "Malta"}
GOVERNING = re.compile(r"Governing Board|Management Committee|Scientific Committee|Secretary General|Vice-Secretary|Treasurer|Councillor|President", re.I)
HEADING = re.compile(r"Committee|Board|Editorial|Task Force|Special Interest|Council|Management|Group|Faculty|Representatives", re.I)


def page_lines(connector, url):
    soup = BeautifulSoup(connector._get(url).content, "lxml")
    for t in soup(["script", "style", "nav", "footer"]):
        t.decompose()
    return [re.sub(r"\s+", " ", l).strip() for l in soup.get_text(chr(10), strip=True).splitlines() if l.strip()]


def stamp():
    return datetime.now(timezone.utc).isoformat()
