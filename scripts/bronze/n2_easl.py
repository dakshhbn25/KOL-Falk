import re

from scripts.common import BaseConnector, COUNTRIES, GOVERNING, HEADING, page_lines, stamp


class EaslConnector(BaseConnector):
    name = "easl"

    def fetch(self):
        url = self.cfg["url"]
        lines = page_lines(self, url)
        records, section, role, ts = [], None, None, stamp()
        for i, l in enumerate(lines[:-1]):
            if lines[i + 1] in COUNTRIES and 2 <= len(l.split()) <= 5 and not re.search(r"\d", l) and l not in COUNTRIES:
                records.append({"source": self.name, "source_record_id": f"easl:{len(records)}:{l}", "source_url": url, "collected_at": ts, "name": l,
                                "country": lines[i + 1], "section": section, "role": role,
                                "level": "governing" if GOVERNING.search(f"{section or ''} {role or ''}") else "committee_or_editorial"})
            elif l not in COUNTRIES and len(l) < 70 and not (2 <= len(l.split()) <= 4 and lines[i + 1] in COUNTRIES):
                if HEADING.search(l) and len(l.split()) <= 8:
                    section = l
                else:
                    role = l
        return records, {"url": url, "people": len(records)}


SOURCES = {"easl": EaslConnector}
