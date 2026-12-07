#!/usr/bin/env python3
"""
Extract all real Georgia school districts and individual schools from the
compiled real directory (georgia_comprehensive_db.json) into
server/data/gosa/georgia_schools_master.json with zero fabricated fields.
"""

import copy
import json
import os
from datetime import datetime, timezone

from build_comprehensive_gosa_db import OUTPUT_FILE as COMPREHENSIVE_JSON, build_comprehensive_db

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "gosa"))
MASTER_JSON = os.path.join(DATA_DIR, "georgia_schools_master.json")


def parse_gosa_schools():
    if not os.path.exists(COMPREHENSIVE_JSON):
        build_comprehensive_db()

    with open(COMPREHENSIVE_JSON, "r", encoding="utf-8") as f:
        comp = json.load(f)

    districts_out = []
    all_schools_out = []

    for d in comp.get("districts", []):
        d_copy = {"code": d["code"], "name": d["name"], "schools": []}
        for s in d.get("schools", []):
            instn = s["code"].split("-", 1)[1] if "-" in s["code"] else s["code"]
            s_copy = copy.deepcopy(s)
            s_copy["instnNumber"] = instn
            d_copy["schools"].append(s_copy)
            all_schools_out.append(s_copy)
        districts_out.append(d_copy)

    output = {
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": comp.get("sources", []),
        "totalDistricts": len(districts_out),
        "totalSchools": len(all_schools_out),
        "districts": districts_out,
        "allSchools": all_schools_out,
    }

    with open(MASTER_JSON, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    print(f"Extracted {len(districts_out)} Georgia districts and {len(all_schools_out):,} schools to {MASTER_JSON}")


if __name__ == "__main__":
    parse_gosa_schools()
