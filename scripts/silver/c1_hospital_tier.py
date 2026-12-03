from scripts import config
from scripts import hospitals as hosp


def build_hospital_tier():
    hospitals, rules = hosp.build()
    scored = {hid: hosp.score_hospital(h, rules) for hid, h in hospitals.items()}
    return config.save_silver("hospital_tier", {"source": "hospital_tier", "from": "inputs hospitals + bronze bag_hospitals + bronze hospital_websites",
                                                "record_count": len(hospitals), "hospitals": hospitals, "rules": rules, "scored": scored})


SOURCES = {"hospital_tier": build_hospital_tier}
