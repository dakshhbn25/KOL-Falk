import logging
import re
from datetime import datetime, timezone

import openpyxl

from scripts import config
from scripts.common import BaseConnector


log = logging.getLogger(__name__)
API = "https://clinicaltrials.gov/api/v2/studies"


class ClinicalTrialsConnector(BaseConnector):
    name = "clinicaltrials"

    def fetch(self):
        collected_at = datetime.now(timezone.utc).isoformat()
        studies: dict[str, dict] = {}
        counts = {}
        for condition in self.cfg["conditions"]:
            params = {
                "query.cond": condition,
                "query.locn": self.cfg["location"],
                "pageSize": self.cfg.get("page_size", 100),
                "countTotal": "true",
            }
            page_token = None
            while True:
                if page_token:
                    params["pageToken"] = page_token
                data = self._get(API, params).json()
                counts[condition] = data.get("totalCount")
                for study in data.get("studies", []):
                    nct = study["protocolSection"]["identificationModule"]["nctId"]
                    rec = studies.setdefault(nct, {
                        "source": self.name,
                        "source_record_id": nct,
                        "source_url": f"https://clinicaltrials.gov/study/{nct}",
                        "collected_at": collected_at,
                        "matched_conditions": [],
                        "study": study,
                    })
                    if condition not in rec["matched_conditions"]:
                        rec["matched_conditions"].append(condition)
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
            log.info("ClinicalTrials.gov: '%s' -> %s studies", condition, counts[condition])
        for fixed in self.cfg.get("fixed_trials", []):
            nct = fixed["nct"]
            study = self._get(f"{API}/{nct}").json()
            rec = studies.setdefault(nct, {
                "source": self.name, "source_record_id": nct,
                "source_url": f"https://clinicaltrials.gov/study/{nct}", "collected_at": collected_at,
                "matched_conditions": [], "study": study})
            rec["fixed_trial_label"] = fixed["label"]
            log.info("ClinicalTrials.gov: fixed trial %s (%s)", nct, fixed["label"])
        if self.cfg.get("workbook_path"):
            wb = openpyxl.load_workbook(config.input_path(self.cfg["workbook_path"]), read_only=True, data_only=True)
            rows = list(wb["Clinical Trials"].iter_rows(values_only=True))
            cited = sorted({m for r in rows[1:] for m in re.findall(r"NCT\d{8}", " ".join(str(x) for x in r if x))})
            for nct in cited:
                if nct in studies:
                    studies[nct].setdefault("cited_in_reference_workbook", True)
                    continue
                try:
                    study = self._get(f"{API}/{nct}").json()
                except Exception as exc:
                    log.warning("ClinicalTrials.gov: cited trial %s not fetched: %s", nct, str(exc)[:80])
                    continue
                studies[nct] = {"source": self.name, "source_record_id": nct, "source_url": f"https://clinicaltrials.gov/study/{nct}", "collected_at": collected_at,
                                "matched_conditions": [], "study": study, "cited_in_reference_workbook": True}
            log.info("ClinicalTrials.gov: %d trials cited in the reference workbook", len(cited))
        return list(studies.values()), {
            "conditions": self.cfg["conditions"],
            "fixed_trials": [f["nct"] for f in self.cfg.get("fixed_trials", [])],
            "location": self.cfg["location"],
            "reported_counts": counts,
        }


SOURCES = {"clinicaltrials": ClinicalTrialsConnector}
