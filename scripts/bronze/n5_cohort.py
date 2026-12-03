import logging
import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from scripts.common import BaseConnector


log = logging.getLogger(__name__)


class SibdcConnector(BaseConnector):
    name = "sibdc"

    def fetch(self):
        url = self.cfg["centers_url"]
        collected_at = datetime.now(timezone.utc).isoformat()
        soup = BeautifulSoup(self._get(url).text, "lxml")
        records = []
        for centre_el in soup.select("div.accordeon__element"):
            header = centre_el.select_one("a.accordeon__header")
            if not header:
                continue
            centre = header.get_text(" ", strip=True)
            address = []
            for p in centre_el.select("div.accordeon__contentWrapper p"):
                strong = p.find("strong")
                lines = [ln.strip() for ln in p.get_text("\n").split("\n") if ln.strip()]
                if strong and re.search(r"investigator", strong.get_text(), re.I):
                    role = strong.get_text(" ", strip=True)
                    mail = p.find("a", href=lambda h: h and h.startswith("mailto:"))
                    person = next((ln for ln in lines[1:] if "@" not in ln), None)
                    if person:
                        records.append({
                            "source": self.name, "source_record_id": f"{centre}::{person}", "source_url": url,
                            "collected_at": collected_at, "record_type": "cohort_investigator",
                            "cohort": self.cfg["cohort"], "centre": centre, "role": role, "name": person,
                            "email": mail.get_text(strip=True) if mail else None, "address_lines": address,
                        })
                else:
                    address = lines
        log.info("SIBDC: %d investigators", len(records))
        return records, {"centers_url": url}


SOURCES = {"sibdc": SibdcConnector}
