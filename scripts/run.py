import argparse
import importlib
import logging

from scripts import config

GOLD_STEPS = ("kols", "scores", "shortlist", "network", "verification", "reference_check")
GOLD_DEFAULT = ("kols", "scores", "shortlist", "network")


def run_bronze(dimension: str, source: str | None = None):
    module = importlib.import_module(f"scripts.bronze.{dimension}")
    project = config.load_project()
    for name, obj in module.SOURCES.items():
        if source in (None, name):
            print("saved:", obj(project).run() if isinstance(obj, type) else obj())


def run_silver(dimension: str | None = None, source: str | None = None):
    from scripts.identity import load_spec
    project, country = config.load_project(), config.load_country()
    spec = load_spec(project)
    for dim in config.SILVER_DIMENSIONS:
        if dimension not in (None, dim):
            continue
        module = importlib.import_module(f"scripts.silver.{dim}")
        for name, obj in module.SOURCES.items():
            if source in (None, name):
                print("saved:", obj(project, country, spec).run() if isinstance(obj, type) else obj())


def run_gold(step: str | None = None):
    for s in ([step] if step else GOLD_DEFAULT):
        print(f"--- gold: {s}")
        importlib.import_module(f"scripts.gold.{s}").run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("layer", choices=["bronze", "silver", "gold"])
    parser.add_argument("name", nargs="?", help="bronze: the dimension; silver: a dimension (optional); gold: a step (optional)")
    parser.add_argument("source", nargs="?", help="one source inside the dimension (optional)")
    args = parser.parse_args()
    if args.layer == "bronze":
        if args.name not in config.BRONZE_DIMENSIONS:
            parser.error(f"bronze needs a dimension: {', '.join(config.BRONZE_DIMENSIONS)}")
        run_bronze(args.name, args.source)
    elif args.layer == "silver":
        if args.name and args.name not in config.SILVER_DIMENSIONS:
            parser.error(f"silver dimension must be one of: {', '.join(config.SILVER_DIMENSIONS)}")
        run_silver(args.name, args.source)
    else:
        if args.name and args.name not in GOLD_STEPS:
            parser.error(f"gold step must be one of: {', '.join(GOLD_STEPS)}")
        run_gold(args.name)
