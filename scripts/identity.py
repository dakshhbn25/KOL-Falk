import hashlib
import logging
import re
from abc import ABC, abstractmethod
from collections import Counter, defaultdict

from rapidfuzz import fuzz

from scripts import config
from scripts.common import build_city_finder, fold, name_keys, signature
log = logging.getLogger(__name__)


def load_identity_review() -> dict:
    return config.review().get("identity", {"merge": [], "separate": []})


def dedupe(mentions: list[dict], city_aliases: dict, decisions: dict) -> tuple[list[dict], list[dict], dict]:
    find_cities = build_city_finder(city_aliases)
    n = len(mentions)
    keys = [name_keys(m["full_name"]) for m in mentions]
    sigs = [signature(k) for k in keys]
    cities = [find_cities(m["affiliations"] + [str(m["context"].get("city") or ""), str(m["context"].get("site") or "")])
              for m in mentions]
    separate = {frozenset(p) for p in decisions.get("separate", [])}

    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    def members_of(root):
        return [i for i in range(n) if find(i) == root]

    review: list[dict] = []
    attach_notes: dict[int, list[str]] = defaultdict(list)

    by_orcid = defaultdict(list)
    for i, m in enumerate(mentions):
        if m["orcid"]:
            by_orcid[m["orcid"]].append(i)
    for idxs in by_orcid.values():
        for i in idxs[1:]:
            union(idxs[0], i)

    for pair in decisions.get("merge", []):
        targets = [i for i in range(n) if sigs[i] in pair]
        for i in targets[1:]:
            union(targets[0], i)

    def orcids_of(root):
        return {mentions[i]["orcid"] for i in members_of(root) if mentions[i]["orcid"]}

    by_sig = defaultdict(list)
    for i, k in enumerate(keys):
        if k["first"]:
            by_sig[(k["surname"], k["first"])].append(i)
    for (surname, first), idxs in by_sig.items():
        roots = sorted({find(i) for i in idxs})
        if len(roots) == 1:
            continue
        all_orcids = set().union(*(orcids_of(r) for r in roots))
        if len(all_orcids) > 1:
            review.append({"reason": "orcid_conflict", "signatures": [f"{surname}|{first}"],
                           "detail": f"Same name, different ORCIDs {sorted(all_orcids)}: kept as separate people."})
            no_orcid = [r for r in roots if not orcids_of(r)]
            for r in no_orcid[1:]:
                union(no_orcid[0], r)
            continue
        for r in roots[1:]:
            union(roots[0], r)

    full_roots_by_surname = defaultdict(dict)
    for i, k in enumerate(keys):
        if k["first"]:
            full_roots_by_surname[k["surname"]].setdefault(k["first"], find(i))
    for surname, firsts in full_roots_by_surname.items():
        names = sorted(firsts)
        for a in range(len(names)):
            for b in range(a + 1, len(names)):
                x, y = names[a], names[b]
                if find(firsts[x]) == find(firsts[y]):
                    continue
                if (fuzz.ratio(x, y) >= 80 or x.startswith(y) or y.startswith(x)) and not (
                        orcids_of(find(firsts[x])) and orcids_of(find(firsts[y]))
                        and orcids_of(find(firsts[x])) != orcids_of(find(firsts[y]))):
                    review.append({"reason": "similar_first_names", "signatures": [f"{surname}|{x}", f"{surname}|{y}"],
                                   "detail": "Possibly the same person spelled differently. To merge, add this pair under 'merge' in review.json (identity section)."})

    def has_full(root):
        return any(keys[i]["first"] for i in members_of(root))

    full_roots = defaultdict(set)
    for i, k in enumerate(keys):
        if k["first"]:
            full_roots[k["surname"]].add(find(i))
    loose = defaultdict(set)
    for i, k in enumerate(keys):
        if not has_full(find(i)):
            loose[(k["surname"], k["initial"])].add(find(i))

    def root_cities(root):
        return set().union(*(cities[i] for i in members_of(root)))

    def root_sigs(root):
        return {sigs[i] for i in members_of(root)}

    for (surname, initial), roots in loose.items():
        roots = {find(r) for r in roots}
        group = sorted(roots)
        g_cities = set().union(*(root_cities(r) for r in group))
        g_sigs = set().union(*(root_sigs(r) for r in group))
        cands = []
        for fr in {find(r) for r in full_roots.get(surname, set())}:
            fr_first_initials = {keys[i]["initial"] for i in members_of(fr) if keys[i]["first"]}
            if initial is not None and initial not in fr_first_initials:
                continue
            if any(frozenset((a, b)) in separate for a in g_sigs for b in root_sigs(fr)):
                continue
            cands.append(fr)
        if not cands:
            for r in group[1:]:
                union(group[0], r)
            continue
        overlapping = [c for c in cands if g_cities & root_cities(c)]
        if g_cities and overlapping:
            cands = overlapping
        elif g_cities and all(root_cities(c) for c in cands) and not overlapping:
            review.append({"reason": "conflicting_places", "signatures": sorted(g_sigs),
                           "detail": f"Initial-only name in {sorted(g_cities)} but matching full-name person(s) are elsewhere: kept separate."})
            for r in group[1:]:
                union(group[0], r)
            continue
        if len(cands) == 1:
            target = cands[0]
            note = "city_match" if (g_cities & root_cities(target)) else "no_contradicting_evidence"
            for r in group:
                union(target, r)
            attach_notes[find(target)].append(f"{sorted(g_sigs)} attached by {note}")
        else:
            review.append({"reason": "initial_ambiguous", "signatures": sorted(g_sigs),
                           "detail": f"Fits {len(cands)} different full-name people; kept separate."})
            for r in group[1:]:
                union(group[0], r)

    clusters = defaultdict(list)
    for i in range(n):
        clusters[find(i)].append(i)

    candidates = []
    used_ids = set()
    for root, idxs in clusters.items():
        ms = [mentions[i] for i in idxs]
        variants = Counter(m["full_name"] for m in ms)

        def rank(name):
            k = name_keys(name)
            return (k["first"] is not None, len(name), variants[name])
        display = max(variants, key=rank)
        dk = name_keys(display)
        orcids = sorted({m["orcid"] for m in ms if m["orcid"]})
        base = hashlib.sha1(f"{dk['surname']}|{dk['first'] or dk['initial']}|{','.join(orcids)}".encode()).hexdigest()[:8]
        cid = f"PERSON_{base}"
        while cid in used_ids:
            cid += "b"
        used_ids.add(cid)
        candidates.append({
            "candidate_id": cid,
            "display_name": display,
            "name_variants": dict(variants),
            "titles": sorted({m["title"] for m in ms if m.get("title")}),
            "orcids": orcids,
            "swiss_cities_mentioned": sorted(set().union(*(cities[i] for i in idxs))),
            "emails": sorted({m["email"].lower() for m in ms if m.get("email")}),
            "phones": sorted({m["phone"] for m in ms if m.get("phone")}),
            "mention_ids": [m["mention_id"] for m in ms],
            "merge_confidence": "medium" if attach_notes.get(root) else "high",
            "merge_notes": attach_notes.get(root, []),
        })

    stats = {"mentions_in": n, "candidates_out": len(candidates),
             "medium_confidence": sum(1 for c in candidates if c["merge_confidence"] == "medium"),
             "review_items": dict(Counter(r["reason"] for r in review))}
    return candidates, review, stats


def load_spec(project: dict) -> dict:
    return {**config.load_specialties(project["specialties_config"]), **project["enrichment"]}


class Geo:
    def __init__(self, country: dict):
        self.country = country
        self._names = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, country["name_variants"])) + r")(?!\w)", re.I)
        self.find_cities = build_city_finder(country["city_aliases"])
        self._email_suffixes = tuple(country["email_domain_suffixes"])
        self._phone_prefixes = tuple(country["phone_prefixes"])

    def in_country_text(self, text: str | None) -> bool:
        text = text or ""
        return bool(self._names.search(text)) or bool(self.find_cities([text]))

    def in_country_contact(self, email: str | None, phone: str | None) -> bool:
        email = (email or "").lower()
        phone = (phone or "").replace(" ", "")
        return email.endswith(self._email_suffixes) or phone.startswith(self._phone_prefixes)

    def segments(self, affiliations: list[str]) -> list[str]:
        out = []
        for aff in affiliations:
            for seg in aff.split(";"):
                seg = re.sub(r"\s+", " ", seg).strip(" .")
                seg = re.sub(r"^[a-z0-9]\s+(?=[A-Z])", "", seg)
                seg = re.sub(r"\s+,", ",", seg)
                if seg and self.in_country_text(seg):
                    out.append(seg)
        return out

    def canton(self, city: str | None) -> str | None:
        return self.country["city_to_canton"].get(city) if city else None


def classify(segments: list[str], spec: dict) -> dict:
    hay = fold(" | ".join(segments))

    def score(kws):
        pattern = "|".join(re.escape(fold(k)) for k in sorted(kws, key=len, reverse=True))
        return len(re.findall(pattern, hay))

    target = {n: score(k) for n, k in spec["target_axes"].items()}
    excluded = {n: score(k) for n, k in spec["excluded"].items()}
    t_name, t_best = max(target.items(), key=lambda kv: kv[1])
    e_name, e_best = max(excluded.items(), key=lambda kv: kv[1])
    paediatric = any(fold(p) in hay for p in spec["paediatric_markers"])
    if t_best == 0 and e_best == 0:
        label, axis = "unclassified", None
    elif e_best > t_best:
        label, axis = f"out_of_scope:{e_name}", None
    else:
        label, axis = "in_scope", t_name
    return {"label": label, "axis": axis, "paediatric": paediatric}


class SilverBuilder(ABC):
    name: str = "base"

    def __init__(self, project: dict, country: dict, spec: dict):
        self.project, self.country, self.spec = project, country, spec
        self.geo = Geo(country)
        self.psc_re = re.compile(spec["psc_regex"], re.I)

    def prepare(self, payload: dict) -> None:
        pass

    @abstractmethod
    def extract(self, payload: dict) -> list[dict]:
        pass

    @abstractmethod
    def evidence(self, m: dict) -> dict | None:
        pass

    @abstractmethod
    def keep(self, evs: list[dict]) -> bool:
        pass

    @abstractmethod
    def reason(self, evs: list[dict], inst: str | None) -> str:
        pass

    def topics(self, evs: list[dict]) -> list[str]:
        return []

    def build(self, payload: dict):
        self.prepare(payload)
        mentions = self.extract(payload)
        by_id = {m["mention_id"]: m for m in mentions}
        cands, review, _ = dedupe(mentions, self.country["city_aliases"], load_identity_review())

        kols, dropped = [], Counter()
        for c in cands:
            ms = [by_id[mid] for mid in c["mention_ids"]]
            evs = [e for e in (self.evidence(m) for m in ms) if e]
            if not self.keep(evs):
                dropped["no_swiss_psc_evidence"] += 1
                continue
            segs = self.geo.segments([a for m in ms for a in m["affiliations"]])
            cls = classify(segs, self.spec)
            if cls["label"].startswith("out_of_scope"):
                dropped[cls["label"]] += 1
                continue
            inst = Counter(segs).most_common(1)[0][0] if segs else next(
                (e["swiss_affiliation"] for e in evs if e["swiss_affiliation"]
                 and not e["swiss_affiliation"].startswith(("Swiss contact", "Switzerland ("))), None)
            cities = sorted(self.geo.find_cities([inst or ""])) or c["swiss_cities_mentioned"][:1]
            city = cities[0] if cities else None
            topics = self.topics(evs)
            for e in evs:
                e.pop("_mesh", None)
            evs.sort(key=lambda e: -(e["year"] or 0))
            kols.append({
                "silver_id": f"{self.name}:{c['candidate_id']}",
                "name": c["display_name"],
                "name_variants": sorted(c["name_variants"]),
                "titles": c["titles"],
                "orcid": c["orcids"][0] if c["orcids"] else None,
                "email": c["emails"][0] if c["emails"] else None,
                "phone": c["phones"][0] if c["phones"] else None,
                "institution": inst,
                "swiss_affiliations": [s for s, _ in Counter(segs).most_common(4)],
                "city": city,
                "canton": self.geo.canton(city),
                "specialty": cls["axis"],
                "specialty_label": cls["label"],
                "paediatric": cls["paediatric"],
                "research_topics": topics,
                "reason": self.reason(evs, inst),
                "evidence": evs,
            })
        kols.sort(key=lambda k: (-len(k["evidence"]), k["name"]))
        stats = {"mentions": len(mentions), "people_in_source": len(cands), "kept": len(kols),
                 "dropped": dict(dropped),
                 "by_specialty": dict(Counter(k["specialty"] or "unclassified" for k in kols)),
                 "identity_review_items": len(review)}
        return kols, stats, review

    def run(self):
        kols, stats, review = self.build(config.read_bronze(self.name))
        out = config.save_silver(self.name, {
            "source": self.name, "from": f"bronze {self.name}", "stats": stats,
            "identity_review": review, "kols": kols})
        log.info("silver/%s -> %s: %s", self.name, out, stats)
        return out


def copy_to_silver(source: str, keep=None):
    bronze = config.read_bronze(source)
    records = bronze["records"]
    if keep and isinstance(records, list):
        records = [r for r in records if keep(r)]
    envelope = {k: v for k, v in bronze.items() if k != "records"}
    envelope.update({"from": f"bronze {source}", "record_count": len(records), "records": records})
    return config.save_silver(source, envelope)
