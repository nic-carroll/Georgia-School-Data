#!/usr/bin/env python3
"""
Bundle all real Georgia School Districts and Individual Schools directly into
client/georgia_master_data.js for zero-dependency, offline-first client dropdowns.
"""

import json
import os

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "gosa"))
COMPREHENSIVE_JSON = os.path.join(DATA_DIR, "georgia_comprehensive_db.json")
JS_OUTPUT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "client", "georgia_master_data.js"))


def bundle():
    if not os.path.exists(COMPREHENSIVE_JSON):
        print(f"Error: {COMPREHENSIVE_JSON} missing.")
        return

    with open(COMPREHENSIVE_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)

    districts = data.get("districts", [])
    all_schools = data.get("allSchools", [])

    js_content = (
        f"// Verified Directory of {len(districts)} Georgia School Districts and "
        f"{len(all_schools)} Individual Schools (GOEWS + GaDOE Georgia Insights)\n"
        f"window.GEORGIA_GOSA_MASTER = {json.dumps(data, indent=2)};\n"
    )

    with open(JS_OUTPUT, "w", encoding="utf-8") as f:
        f.write(js_content)

    size_kb = os.path.getsize(JS_OUTPUT) / 1024
    print(f"Bundled {len(districts)} Georgia Districts and {len(all_schools):,} Schools into {JS_OUTPUT} ({size_kb:.0f} KB)")


if __name__ == "__main__":
    bundle()
