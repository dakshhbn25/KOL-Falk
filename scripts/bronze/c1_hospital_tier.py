import base64
import logging
import os
import re
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import openpyxl
import requests
from dotenv import load_dotenv

from scripts import config, hospitals as hosp
from scripts.common import BaseConnector, fold


log = logging.getLogger(__name__)
TYPOLOGY = {"K111": "University / tertiary hospital", "K112": "Cantonal / public hospital", "K121": "Cantonal / public hospital",
            "K122": "Cantonal / public hospital", "K123": "Cantonal / public hospital"}


class BagHospitalsConnector(BaseConnector):
    name = "bag_hospitals"

    def latest_package(self) -> dict:
        from datetime import datetime
        for year in range(datetime.now().year, 2019, -1):
            r = self.session.get(self.cfg["ckan_api"], params={"id": f"kennzahlen-der-schweizer-spitaler-{year}"}, timeout=30)
            if r.status_code == 200 and r.json().get("success"):
                self.edition = year
                return r.json()["result"]
        self.edition = None
        return self._get(self.cfg["ckan_api"], {"id": self.cfg["dataset_id"]}).json()["result"]

    def fetch(self):
        pkg = self.latest_package()
        def is_data_file(r):
            q = parse_qs(urlparse(r.get("download_url") or r.get("url") or "").query).get("path", [""])[0]
            try:
                return base64.b64decode(q + "==").decode("utf-8", "ignore").endswith("_data.xlsx")
            except Exception:
                return False

        res = next(r for r in pkg["resources"] if is_data_file(r))
        url = res.get("download_url") or res["url"]
        out_dir = config.INPUTS_DIR / "manual" / "bag"
        out_dir.mkdir(parents=True, exist_ok=True)
        xlsx = out_dir / f"{pkg['name']}.xlsx"
        xlsx.write_bytes(self._get(url).content)
        wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
        sheet = max((n for n in wb.sheetnames if n.startswith("KZ20") and not n.startswith("Standorte")), key=lambda n: n[2:6])
        ws = wb[sheet]
        rows = list(ws.iter_rows(values_only=True))
        ix = {k: i for i, k in enumerate(rows[0])}
        records = []
        for r in rows[1:]:
            if not r[ix["Inst"]]:
                continue
            col = "AmbPatKont" if "AmbPatKont" in ix else "AmbKonsT"
            amb = r[ix[col]]
            records.append({
                "source": self.name, "source_record_id": f"{r[ix['JAHR']]}:{r[ix['Inst']]}", "source_url": pkg.get("url") or url,
                "collected_at": None, "year": int(r[ix["JAHR"]]), "canton": r[ix["KT"]], "institution": r[ix["Inst"]],
                "address": r[ix["Adr"]], "place": r[ix["Ort"]], "bfs_type": r[ix["Typ"]],
                "institution_type": TYPOLOGY.get(r[ix["Typ"]]), "sites": int(r[ix["AnzStand"]]) if r[ix["AnzStand"]] else None,
                "outpatient_consultations": int(float(amb)) if amb not in (None, "", "None") else None, "outpatient_measure": col, "dataset": pkg["name"],
                "dataset_issued": pkg.get("issued")})
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        for r in records:
            r["collected_at"] = now
        return records, {"dataset": pkg["name"], "issued": pkg.get("issued"), "sheet": sheet, "file": url}


load_dotenv()
log = logging.getLogger("verify_hospitals")
KEY = os.getenv("TAVILY_API_KEY")
FLAGS = {
    "hepatology": ("Hepatologie Leber Hepatologie Klinik", re.compile(r"hepatolog|h[ée]patolog|epatolog|lebererkrank", re.I)),
    "gi_ibd": ("Gastroenterologie Klinik Magen Darm", re.compile(r"gastroenterolog|gastro-ent[ée]rolog|gastroenterologia|crohn|colitis", re.I)),
    "ercp": ("ERCP Endoskopie Gallengang Endoskopische retrograde", re.compile(r"\bercp\b|retrograd|endoscopie|endoskopie|endoscopia", re.I)),
    "laboratory": ("Labor klinische Chemie Laboratorium Analysen", re.compile(r"\blabor|laboratoire|laboratorio|klinische chemie|chimie clinique|chimica clinica", re.I)),
}


def search(domain: str, query: str):
    r = requests.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {KEY}"},
                      json={"query": query, "max_results": 5, "include_domains": [domain]}, timeout=60)
    r.raise_for_status()
    return r.json().get("results", [])


def run_hospital_websites(footfall_only: bool = False):
    ref = config.hospitals()
    table = {h["hospital_id"]: h for h in ref["workbook_table"]["hospitals"] if not h["duplicate_of"]}
    src = ref["public_sources"]["hospitals"]
    rules = config.tier_rules()
    recs = config.read_bronze("bag_hospitals")["records"]
    latest = max(r["year"] for r in recs)
    bag = {r["institution"]: r for r in recs if r["year"] == latest}
    prev = {r["hospital_id"]: r["website"] for r in config.read_bronze("hospital_websites")["records"]} if footfall_only else {}
    out = []
    for hid, h in table.items():
        cfg = src.get(hid, {})
        b = bag.get(cfg.get("bag")) if cfg.get("bag") else None
        rec = {"hospital_id": hid, "name": h["name"], "workbook": {k: h[k] for k in ("institution_type", "canton", "annual_outpatients", "hepatology_dept",
                                                                                      "gi_ibd_dept", "ercp_facility", "laboratory")}}
        if b:
            wb_pts = hosp.score_hospital(h, rules)
            h_pub = {**h, "annual_outpatients": b["outpatient_consultations"]}
            pub_pts = hosp.score_hospital(h_pub, rules)
            rec["bag"] = {"institution": b["institution"], "year": b["year"], "canton": b["canton"], "bfs_type": b["bfs_type"], "type": b["institution_type"],
                          "outpatient_consultations": b["outpatient_consultations"], "sites_in_institution": b["sites"], "source": b["source_url"]}
            rec["footfall"] = {"workbook": h["annual_outpatients"], "public_bag": b["outpatient_consultations"],
                               "workbook_points": wb_pts["points"]["footfall"], "public_points": pub_pts["points"]["footfall"],
                               "tier_workbook": wb_pts["tier"], "tier_with_public_footfall": pub_pts["tier"]}
            rec["canton_agrees"] = b["canton"] == h["canton"]
            rec["type_agrees"] = (b["institution_type"] == "University / tertiary hospital") == (h["institution_type"] == "University / tertiary hospital")
        else:
            rec["bag"] = None
        dom = cfg.get("domain")
        rec["website"] = {}
        for flag, (query, rx) in ({} if hid in prev else FLAGS).items():
            wb_val = {"hepatology": h["hepatology_dept"], "gi_ibd": h["gi_ibd_dept"], "ercp": h["ercp_facility"], "laboratory": h["laboratory"]}[flag]
            hit_url, status = None, "not_found"
            if dom:
                try:
                    for res in search(dom, f"{h['name']} {query}"):
                        if rx.search(fold(f"{res.get('title', '')} {res.get('content', '')}")) or rx.search(f"{res.get('title', '')} {res.get('content', '')}"):
                            hit_url, status = res["url"], "confirmed"
                            break
                except Exception as exc:
                    status = f"error:{str(exc)[:40]}"
                time.sleep(0.4)
            rec["website"][flag] = {"workbook": wb_val, "status": status, "url": hit_url,
                                    "verdict": ("agree" if (wb_val and status == "confirmed") else "workbook_yes_not_confirmed" if wb_val
                                                else "CONFLICT_workbook_no_but_site_mentions" if status == "confirmed" else "agree_not_seen")}
        if hid in prev:
            rec["website"] = prev[hid]
        out.append(rec)
        log.info("%s %-45s bag=%s", hid, h["name"][:45], (rec["bag"] or {}).get("outpatient_consultations"))
    return config.save_bronze("hospital_websites", {"source": "hospital_websites", "collected_at": datetime.now(timezone.utc).isoformat(), "record_count": len(out), "records": out})


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run_hospital_websites()


SOURCES = {"bag_hospitals": BagHospitalsConnector, "hospital_websites": run_hospital_websites}
