import json
import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
INPUTS_DIR = DATA_DIR / "inputs"
BRONZE_DIR = DATA_DIR / "bronze"
SILVER_DIR = DATA_DIR / "silver"
GOLD_DIR = DATA_DIR / "gold"


def input_path(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else BASE_DIR / p


NCBI_API_KEY = os.getenv("NCBI_API_KEY")
NCBI_EMAIL = os.getenv("NCBI_EMAIL")
TOOL_NAME = "kol_intelligence_platform"


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path: Path, obj) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


BRONZE_DIMENSIONS = {
    "s1_publications": ("pubmed", "pubmed_authors", "pubmed_ercp", "pubmed_coauthors"),
    "s2_trials": ("clinicaltrials",),
    "n1_sasl": ("sasl",),
    "n2_easl": ("easl",),
    "n3_swiss_hepa_sgg": ("swisshepa_directory", "sgg", "swisshepa_docs"),
    "n4_congress": ("congress", "ssai", "events_pages", "falk_foundation"),
    "n5_cohort": ("sibdc",),
    "c1_hospital_tier": ("bag_hospitals", "hospital_websites"),
    "c2_hospital_role": ("hospital_teams", "profile_pages", "people_enrichment"),
}
SILVER_DIMENSIONS = {
    "s1_publications": ("pubmed", "pubmed_authors", "pubmed_ercp", "pubmed_coauthors"),
    "s2_trials": ("clinicaltrials",),
    "n1_sasl": ("sasl",),
    "n2_easl": ("easl",),
    "n3_swiss_hepa_sgg": ("swisshepa_directory", "sgg", "swisshepa_docs"),
    "n4_congress": ("congress", "ssai", "events_pages", "falk_foundation"),
    "n5_cohort": ("sibdc",),
    "c1_hospital_tier": ("hospital_tier",),
    "c2_hospital_role": ("hospital_teams", "profile_pages", "people_enrichment"),
}


def _file(layer: str, source: str) -> Path:
    table, folder = (BRONZE_DIMENSIONS, BRONZE_DIR) if layer == "bronze" else (SILVER_DIMENSIONS, SILVER_DIR)
    return folder / f"{next(d for d, ss in table.items() if source in ss)}.json"


def _has(layer: str, source: str) -> bool:
    path = _file(layer, source)
    return path.exists() and source in read_json(path)["sections"]


def _read(layer: str, source: str) -> dict:
    path = _file(layer, source)
    if not path.exists() or source not in read_json(path)["sections"]:
        raise FileNotFoundError(f"{source} not found in {path}. Run: python -m scripts.run {layer} {path.stem} {source}")
    return read_json(path)["sections"][source]


def _save(layer: str, source: str, envelope: dict) -> Path:
    path = _file(layer, source)
    data = read_json(path) if path.exists() else {"dimension": path.stem, "sections": {}}
    data["sections"][source] = envelope
    return save_json(path, data)


def has_bronze(source: str) -> bool:
    return _has("bronze", source)


def read_bronze(source: str) -> dict:
    return _read("bronze", source)


def save_bronze(source: str, envelope: dict) -> Path:
    return _save("bronze", source, envelope)


def has_silver(source: str) -> bool:
    return _has("silver", source)


def read_silver(source: str) -> dict:
    return _read("silver", source)


def save_silver(source: str, envelope: dict) -> Path:
    return _save("silver", source, envelope)


@lru_cache(maxsize=1)
def _project_file() -> dict:
    return read_json(INPUTS_DIR / "project.json")


def load_project(project_id: str | None = None) -> dict:
    return _project_file()["project"]


def load_country(country_config: str | None = None) -> dict:
    return _project_file()["country"]


def load_specialties(name: str | None = None) -> dict:
    return _project_file()["specialties"]


def scoring_rules() -> dict:
    return _project_file()["scoring_rules"]


def tier_rules() -> dict:
    return _project_file()["hospital_tier"]


def shortlist_rules() -> dict:
    return _project_file()["shortlist"]


def hospitals() -> dict:
    return read_json(INPUTS_DIR / "hospitals.json")


def review() -> dict:
    return read_json(INPUTS_DIR / "review.json")
