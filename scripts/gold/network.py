import json
import itertools
from collections import defaultdict

import networkx as nx

from scripts import config
from scripts.config import read_json, save_json

SHORT = {"Universitätsspital Zürich (USZ)": "USZ", "Inselspital Bern (Universitätsspital Bern)": "Inselspital Bern", "Hôpitaux Universitaires de Genève (HUG)": "HUG",
         "Centre Hospitalier Universitaire Vaudois (CHUV)": "CHUV", "Universitätsspital Basel / Clarunis": "USB / Clarunis", "Kantonsspital St. Gallen / HOCH Health Ostschweiz": "KSSG St. Gallen",
         "Luzerner Kantonsspital (LUKS)": "LUKS Luzern", "Ente Ospedaliero Cantonale (EOC)": "EOC Ticino", "Ospedale Regionale di Lugano, Civico (EOC)": "EOC Lugano",
         "Kantonsspital Baselland (KSBL)": "KSBL Liestal", "Kantonsspital Aarau (KSA)": "KSA Aarau"}


def pair(a, b):
    return tuple(sorted((a, b)))


def coauthor_edges(papers: dict) -> list[dict]:
    edges = {}
    for pmid, p in papers.items():
        names = sorted(p["kols"])
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                e = edges.setdefault((a, b), {"a": a, "b": b, "shared_papers": 0, "weight_fractional": 0.0, "papers_excl_mega": 0, "first_last_papers": 0, "years": [], "pmids": []})
                e["shared_papers"] += 1
                e["weight_fractional"] += 1 / max(p["n_authors"] - 1, 1)
                e["papers_excl_mega"] += p["n_authors"] <= 30
                e["first_last_papers"] += p["kols"][a]["first_or_last"] or p["kols"][b]["first_or_last"]
                e["years"].append(p["year"])
                e["pmids"].append(pmid)
    return sorted(({**e, "weight_fractional": round(e["weight_fractional"], 3)} for e in edges.values()), key=lambda e: -e["shared_papers"])


def run():
    sh = read_json(config.GOLD_DIR / "shortlist.json")["shortlist"]
    gold = {k["kol_id"]: k for k in read_json(config.GOLD_DIR / "kols.json")["kols"]}
    co = {"edges": coauthor_edges(config.read_silver("pubmed_coauthors")["records"])}
    ids = {x["name"]: x["id"] for x in sh}
    edges = defaultdict(dict)

    for e in co["edges"]:
        if e["a"] in ids and e["b"] in ids:
            edges[pair(e["a"], e["b"])]["coauthorship"] = {
                "class": "documented", "shared_papers": e["shared_papers"], "papers_excl_large": e["papers_excl_mega"], "first_or_last_author_papers": e["first_last_papers"],
                "weight_fractional": e["weight_fractional"], "only_large_papers": e["papers_excl_mega"] == 0, "latest_year": max(e["years"]),
                "pmids": e["pmids"][:12], "evidence_url": "https://pubmed.ncbi.nlm.nih.gov/" + e["pmids"][0] + "/"}

    urls = {}
    groups = {"shared_trial": defaultdict(set), "shared_cohort": defaultdict(set), "shared_session": defaultdict(set)}
    for x in sh:
        for ev in gold[x["id"]]["evidence"]:
            if ev["type"] == "trial":
                k_ = ev.get("trial_id") or ev.get("nct") or ev.get("id") or json.dumps(ev)[:80]
                groups["shared_trial"][k_].add(x["name"])
                urls.setdefault(("shared_trial", k_), ev.get("url"))
            elif ev["type"] in ("cohort", "cohort_role"):
                k_ = ev.get("cohort") or ev.get("name") or ev.get("title") or json.dumps(ev)[:80]
                groups["shared_cohort"][k_].add(x["name"])
                urls.setdefault(("shared_cohort", k_), ev.get("url"))
            elif ev["type"] == "congress_role":
                k_ = (ev["event"], ev["year"], ev.get("title"), ev.get("time"), ev.get("room"))
                groups["shared_session"][k_].add(x["name"])
                urls.setdefault(("shared_session", k_), ev.get("url"))
    for kind, d in groups.items():
        for key, members in d.items():
            if kind == "shared_session" and len(members) > 8:
                continue
            label = key if isinstance(key, str) else f"{key[0]} {key[1]}: {key[2]}"
            for a, b in itertools.combinations(sorted(members), 2):
                e = edges[(a, b)].setdefault(kind, {"class": "documented" if kind == "shared_trial" else "inferred", "count": 0, "items": [], "urls": []})
                e["count"] += 1
                e["items"].append(label[:110])
                e["urls"].append(urls.get((kind, key)))
    hosp = {x["name"]: SHORT.get(x["hospital"], x["hospital"]) for x in sh}
    for a, b in itertools.combinations(sorted(ids), 2):
        if hosp[a] and hosp[a] == hosp[b]:
            edges[(a, b)]["same_hospital"] = {"class": "inferred", "hospital": hosp[a]}

    G = nx.Graph()
    G.add_nodes_from(ids)
    for (a, b), kinds in edges.items():
        w = kinds.get("coauthorship", {}).get("papers_excl_large", 0)
        G.add_edge(a, b, weight=w, any=1)
    cop = nx.Graph((a, b, {"weight": k["coauthorship"]["papers_excl_large"]}) for (a, b), k in edges.items() if k.get("coauthorship", {}).get("papers_excl_large"))
    cop.add_nodes_from(ids)
    comm = {n: i for i, c in enumerate(nx.community.greedy_modularity_communities(cop, weight="weight")) for n in c}
    betw = nx.betweenness_centrality(cop)
    nodes = []
    for x in sh:
        n = x["name"]
        k = gold[x["id"]]
        ranked = sorted(((o, d["coauthorship"]["papers_excl_large"]) for (a, b), d in edges.items() if "coauthorship" in d and n in (a, b)
                         for o in [b if a == n else a] if d["coauthorship"]["papers_excl_large"]), key=lambda t: -t[1])
        nodes.append({"id": x["id"], "name": n, "axis": x["axis"], "hospital": hosp[n], "city": k["city"], "canton": k["canton"], "composite": x["composite"], "tier": x["tier"],
                      "overall_rank": x["rank"], "degree": cop.degree(n), "weighted_degree": cop.degree(n, weight="weight"), "betweenness": round(betw[n], 4),
                      "community": comm[n], "top_connections": [{"name": o, "shared_papers_excl_large": w} for o, w in ranked[:5]],
                      "links_by_type": {t: sum(1 for (a, b), d in edges.items() if n in (a, b) and t in d) for t in ("coauthorship", "shared_trial", "shared_cohort", "shared_session", "same_hospital")}})
    hospitals = defaultdict(list)
    for n in nodes:
        hospitals[n["hospital"]].append(n["name"])
    names = sorted(ids)
    heat = [[0 if a == b else edges.get(pair(a, b), {}).get("coauthorship", {}).get("papers_excl_large", 0) for b in names] for a in names]
    out = {"scope": "the 35 shortlisted KOLs only", "n_nodes": len(nodes), "nodes": nodes,
           "edges": [{"a": a, "b": b, "types": sorted(k), "detail": k} for (a, b), k in sorted(edges.items())],
           "institutional_clusters": {h: m for h, m in sorted(hospitals.items(), key=lambda t: -len(t[1]))},
           "heatmap": {"order": names, "matrix_shared_papers_excl_large": heat},
           "edge_type_counts": {t: sum(1 for k in edges.values() if t in k) for t in ("coauthorship", "shared_trial", "shared_cohort", "shared_session", "same_hospital")},
           "limitations": ["Referral flows between physicians are not public: not mapped.", "Trial network is sparse: few public Swiss PSC trials name these KOLs.",
                           "Co-authorship counts papers in the collected hepatology/GI Swiss 2016-2026 lists; matching is by name+initial on the fetched author list (few ORCIDs).",
                           "same_hospital, shared_cohort and shared_session links are inferred shared participation, not proof of collaboration."]}
    save_json(config.GOLD_DIR / "network.json", out)
    print("nodes", len(nodes), "| edge types", out["edge_type_counts"], "| linked pairs", len(out["edges"]))
    print("communities", len(set(comm.values())), "| top betweenness", [(n["name"].split()[-1], n["betweenness"]) for n in sorted(nodes, key=lambda n: -n["betweenness"])[:5]])
