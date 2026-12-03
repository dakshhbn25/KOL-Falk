# PSC KOL Mapping: Switzerland

Pipeline that finds, verifies and scores Swiss key opinion leaders (KOLs) for primary sclerosing cholangitis (PSC), for Dr. Falk Pharma. It follows the scoring rules of the reference workbook `PSC_KOL_Composite_Scoring_Aggressive_Tiering.xlsx`.

## How it works

Data moves through three layers. Each scoring dimension has one scraper, one cleaning script, and one data file with the same name.

| Layer | Folder | What it does |
|---|---|---|
| Bronze | `scripts/bronze` → `data/bronze` | Scrapes the sources, with no interpretation |
| Silver | `scripts/silver` → `data/silver` | Cleans names, merges the same person across sources |
| Gold | `scripts/gold` → `data/gold` | Decides who is a KOL, scores them, builds the shortlist and network |

The 9 dimensions follow the scoring workbook:

| Code | Dimension | Main sources |
|---|---|---|
| S1 | Publications | PubMed API |
| S2 | Trials | ClinicalTrials.gov API |
| N1 | SASL | SASL pages |
| N2 | EASL | EASL pages |
| N3 | Swiss HePa / SGG | Swiss HePa directory, SGG |
| N4 | Congress | SGG-SASL meeting, SSAI, event programmes |
| N5 | Cohort | Swiss IBD Cohort |
| C1 | Hospital tier | BAG statistics and `data/inputs/hospitals.json` |
| C2 | Role at hospital | Hospital team pages and profile pages |

## Setup

```
pip install -r requirements.txt
```

Create a `.env` file (never commit it) with `NCBI_API_KEY`, `NCBI_EMAIL`, and optionally `FIRECRAWL_API_KEY`, `TAVILY_API_KEY` and `PDL_API_KEY`.

Put the reference workbook at `data/inputs/reference/PSC_KOL_Composite_Scoring_Aggressive_Tiering.xlsx`. It is a client file and is not in Git.

## Running

```
python -m scripts.run bronze <dimension> [source]
python -m scripts.run silver [dimension] [source]
python -m scripts.run gold [kols|scores|shortlist|network|verification|reference_check]
```

`gold` with no step runs `kols`, `scores`, `shortlist` and `network`.

Outputs:

```
python -m experiments.workbook        # Excel report
python -m experiments.network_map     # interactive network map (HTML)
```

## Inputs (`data/inputs`)

- `project.json`: scoring rules, shortlist rules, universe cut-off and source settings.
- `hospitals.json`: hospital table used for C1.
- `review.json`: manual decisions, listed below.
- `manual/`: public BAG statistics and two PDFs.

## Results (`data/gold`)

- `kols.json`: verified KOLs with all their evidence.
- `scores.json`: the 9 scores, composite and tier for each KOL.
- `shortlist.json`: the universe (composite at or above the cut-off) and the 35 shortlist (19 hepatology, 12 GI/IBD, 4 ERCP).
- `network.json`: connections among the 35.
- `verification.json`: live re-check of every saved claim.
- `reference_check.json`: comparison with the reference workbook (in both, new, dropped).

## Manual decisions

These are not scraped. They sit in `data/inputs/review.json` with their sources:
- current roles confirmed by hand, for example where a profile page is gone or blocks scripts
- people excluded or replaced
- adult overrides for the paediatric rule

Paediatric specialists are in the universe but kept out of the shortlist of 35, as a deliberate choice.

## Known limits

- Sites that block automated requests, or need JavaScript, are not read. We don't work around the blocks.
- Results change if the live web changes; re-scraping can differ from the saved data.
