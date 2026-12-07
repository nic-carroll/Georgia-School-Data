#!/usr/bin/env python3
"""
Multi-Year Real GOEWS ACT Dataset Extractor

Parses 5-Year Historical ACT Composite Performance (2020-21 through 2024-25)
from ingested GOEWS CSV files into server/data/gosa/gosa_multiyear_database.json
with zero fabricated fallback scores (suppressed TFS values stay null).
"""

import csv
import glob
import json
import os
from datetime import datetime, timezone

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "gosa"))
OUTPUT_FILE = os.path.join(DATA_DIR, "gosa_multiyear_database.json")

YEAR_MAP = {
    "2021": "2020-2021",
    "2020-21": "2020-2021",
    "2022": "2021-2022",
    "2021-22": "2021-2022",
    "2022-23": "2022-2023",
    "2023-24": "2023-2024",
    "2024-25": "2024-2025",
}


def parse_score(val):
    s = (val or "").strip()
    if not s or s in ("TFS", "*", "--", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_act_files():
    act_data = {}
    act_files = sorted(glob.glob(os.path.join(DATA_DIR, "act_scores", "*.csv")))
    for filepath in act_files:
        try:
            with open(filepath, "r", encoding="utf-8-sig", errors="replace") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    component = (row.get("TEST_CMPNT_TYP_CD") or "").strip()
                    if component != "Composite":
                        continue
                    raw_year = (row.get("LONG_SCHOOL_YEAR") or "").strip()
                    standard_year = YEAR_MAP.get(raw_year)
                    if not standard_year:
                        continue

                    d_code = (row.get("SCHOOL_DSTRCT_CD") or "").strip()
                    d_name = (row.get("SCHOOL_DSTRCT_NM") or "").strip()
                    sch_name = (row.get("INSTN_NAME") or "").strip()

                    s_score = parse_score(row.get("INSTN_AVG_SCORE_VAL"))
                    d_score = parse_score(row.get("DSTRCT_AVG_SCORE_VAL"))
                    st_score = parse_score(row.get("STATE_AVG_SCORE_VAL"))

                    if s_score is not None and sch_name and d_code:
                        key = (d_code, sch_name)
                        if key not in act_data:
                            act_data[key] = {
                                "districtCode": d_code,
                                "districtName": d_name,
                                "schoolName": sch_name,
                                "years": {},
                            }
                        act_data[key]["years"][standard_year] = {
                            "schoolScore": s_score,
                            "districtScore": d_score,
                            "stateScore": st_score,
                        }
        except Exception as e:
            print(f"Error reading ACT file {filepath}: {e}")

    return act_data


def generate_multiyear_database():
    act_records = parse_act_files()
    records_sorted = sorted(act_records.values(), key=lambda r: (r["districtName"], r["schoolName"]))

    categories = [
        {"id": "act", "name": "ACT Scores (Composite)", "unit": "Average Score (1 to 36)", "min": 14, "max": 36},
        {"id": "ap", "name": "AP Exam Passing Rate (Scores 3 to 5)", "unit": "Passing Percentage %", "min": 0, "max": 100},
        {"id": "gmas_ela", "name": "Georgia Milestones EOG/EOC ELA", "unit": "Proficient and Distinguished %", "min": 0, "max": 100},
        {"id": "gmas_math", "name": "Georgia Milestones EOG/EOC Math", "unit": "Proficient and Distinguished %", "min": 0, "max": 100},
        {"id": "attendance", "name": "Student Attendance Rate", "unit": "Attendance Percentage %", "min": 50, "max": 100},
        {"id": "grad_rate", "name": "4-Year Cohort Graduation Rate", "unit": "Graduation Percentage %", "min": 50, "max": 100},
        {"id": "fesr", "name": "Financial Efficiency Rating (FESR)", "unit": "Star Rating (1.0 to 5.0)", "min": 1.0, "max": 5.0},
        {"id": "ppe", "name": "Per Pupil Expenditure (PPE)", "unit": "Expenditure ($ USD)", "min": 7000, "max": 20000},
    ]

    output = {
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "categories": categories,
        "actParsedCount": len(records_sorted),
        "actRecords": records_sorted,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    print(f"Parsed {len(records_sorted):,} multi-year real ACT school records to {OUTPUT_FILE}")


if __name__ == "__main__":
    generate_multiyear_database()
