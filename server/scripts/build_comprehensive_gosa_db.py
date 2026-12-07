#!/usr/bin/env python3
"""
Build Comprehensive Georgia School & District Directory Database from real GOEWS
and GaDOE Georgia Insights datasets.

Replaces the legacy version that fabricated per-school metrics with random.uniform().
Every field in server/data/gosa/georgia_comprehensive_db.json is now 100% real or
null when suppressed/unreported:
  - code, name, districtCode, districtName, grades (GRADES_SERVED_DESC)
  - studentCount (latest real Fall FTE or Attendance total, null if suppressed)
  - ecoDisadvPct (latest real Economically Disadvantaged %, null if suppressed)
  - attendanceRate (latest real Average Daily Attendance %, null if unreported)
"""

import csv
import json
import os
import re
from datetime import datetime, timezone

from _xlsx_stdlib import iter_xlsx_dicts

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "data", "gosa"))
ATTENDANCE_CSV_2025 = os.path.join(DATA_DIR, "attendance", "Attendance_2024-25_2026-02-19_00_32_26.csv")
ATTENDANCE_XLSX_2026 = os.path.join(DATA_DIR, "attendance", "Attendance Dashboard Data - 2026.xlsx")
FTE_GRADE_2026 = os.path.join(DATA_DIR, "enrollment", "FTE Enrollment by Grade Fiscal Year2026-1 School.csv")
FTE_GRADE_2027 = os.path.join(DATA_DIR, "enrollment", "FTE Enrollment by Grade Fiscal Year2027-1 School.csv")
OUTPUT_FILE = os.path.join(DATA_DIR, "georgia_comprehensive_db.json")

GRADE_COLUMNS = [
    ("Grade PK", "PK"),
    ("Grade KK", "KK"),
    ("Grade 01", "01"),
    ("Grade 02", "02"),
    ("Grade 03", "03"),
    ("Grade 04", "04"),
    ("Grade 05", "05"),
    ("Grade 06", "06"),
    ("Grade 07", "07"),
    ("Grade 08", "08"),
    ("Grade 09", "09"),
    ("Grade 10", "10"),
    ("Grade 11", "11"),
    ("Grade 12", "12"),
]

CHARTER_PREFIX_RE = re.compile(r"^State Specialty Schools\s+[IVX]+\s*-\s*", re.IGNORECASE)


def parse_num(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in ("TFS", "*", "--", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def clean_district_name(name):
    s = (name or "").strip()
    s = CHARTER_PREFIX_RE.sub("State Charter Schools - ", s)
    return s


def read_fte_grade_csv(filepath):
    """Returns {(d_code, instn): {name, districtName, grades, studentCount}} from a GaDOE FTE Grade CSV."""
    if not os.path.exists(filepath):
        return {}
    records = {}
    with open(filepath, "r", encoding="utf-8-sig", errors="replace") as f:
        lines = f.read().splitlines()
    header_idx = None
    for idx, line in enumerate(lines[:10]):
        if "System ID" in line and "Grade PK" in line:
            header_idx = idx
            break
    if header_idx is None:
        return {}

    reader = csv.DictReader(lines[header_idx:])
    for raw_row in reader:
        row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items()}
        d_code = row.get("System ID", "")
        d_name = clean_district_name(row.get("System Name", ""))
        sch_raw = row.get("SChool Name") or row.get("School Name") or ""
        if not d_code or "-" not in sch_raw or sch_raw.lower() == "system total":
            continue
        instn_part, sch_name = sch_raw.split("-", 1)
        instn_part = instn_part.strip()
        if not instn_part.isdigit():
            continue
        instn = instn_part.zfill(4)
        sch_name = sch_name.strip()

        served = []
        for col_name, grade_code in GRADE_COLUMNS:
            cell = row.get(col_name, "")
            if cell == "*":
                served.append(grade_code)
            else:
                num = parse_num(cell)
                if num is not None and num > 0:
                    served.append(grade_code)

        total_num = parse_num(row.get("Total"))
        records[(d_code, instn)] = {
            "name": sch_name,
            "districtName": d_name,
            "grades": ", ".join(served),
            "studentCount": int(round(total_num)) if total_num is not None else None,
        }
    return records


def read_gadoe_attendance_2026(filepath):
    """Returns {(d_code, instn): {name, districtName, studentCount, ecoDisadvPct, attendanceRate}}."""
    if not os.path.exists(filepath):
        return {}
    totals = {}
    for row in iter_xlsx_dicts(filepath, "All Students"):
        d_code = row.get("System ID", "").strip()
        sch_id = row.get("School ID", "").strip()
        if not d_code or not sch_id or d_code.lower() == "all" or sch_id.lower() == "all":
            continue
        if not sch_id.isdigit():
            continue
        instn = sch_id.zfill(4)
        all_cnt = parse_num(row.get("Total Students"))
        ada_raw = parse_num(row.get("Average Daily Attendance Rate"))
        ada_pct = round(ada_raw * 100, 1) if (ada_raw is not None and ada_raw <= 1.0) else (
            round(ada_raw, 1) if ada_raw is not None else None
        )
        totals[(d_code, instn)] = {
            "name": row.get("School Name", "").strip(),
            "districtName": row.get("System Name", "").strip(),
            "allCount": all_cnt,
            "edCount": None,
            "edSuppressed": False,
            "attendanceRate": ada_pct,
        }

    for row in iter_xlsx_dicts(filepath, "Subgroups"):
        if row.get("Subgroup", "").strip() != "Economically Disadvantaged":
            continue
        d_code = row.get("System ID", "").strip()
        sch_id = row.get("School ID", "").strip()
        if not d_code or not sch_id or d_code.lower() == "all" or sch_id.lower() == "all":
            continue
        if not sch_id.isdigit():
            continue
        instn = sch_id.zfill(4)
        entry = totals.get((d_code, instn))
        if not entry:
            continue
        raw_ed = row.get("Total Students", "").strip()
        if raw_ed in ("*", "TFS", "--"):
            entry["edSuppressed"] = True
        else:
            entry["edCount"] = parse_num(raw_ed)

    out = {}
    for key, entry in totals.items():
        all_cnt = entry["allCount"]
        ed_cnt = entry["edCount"]
        ed_pct = None
        if all_cnt and all_cnt > 0 and not entry["edSuppressed"]:
            if ed_cnt is not None:
                ed_pct = round(ed_cnt / all_cnt * 100, 1)
            else:
                # School present in All Students with no suppressed marker and no ED subgroup row -> 0 ED students
                ed_pct = 0.0
        out[key] = {
            "name": entry["name"],
            "districtName": entry["districtName"],
            "studentCount": int(round(all_cnt)) if all_cnt is not None else None,
            "ecoDisadvPct": ed_pct,
            "attendanceRate": entry["attendanceRate"],
        }
    return out


def build_comprehensive_db():
    districts_names = {}
    schools_by_key = {}

    # 1. Baseline 2024-25 GOEWS Attendance directory (canonical district names and GRADES_SERVED_DESC)
    if os.path.exists(ATTENDANCE_CSV_2025):
        with open(ATTENDANCE_CSV_2025, "r", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.DictReader(f)
            for row in reader:
                d_code = (row.get("SCHOOL_DSTRCT_CD") or "").strip()
                d_name = (row.get("SCHOOL_DSTRCT_NM") or "").strip()
                inst_num = (row.get("INSTN_NUMBER") or "").strip()
                inst_name = (row.get("INSTN_NAME") or "").strip()
                detail_desc = (row.get("DETAIL_LVL_DESC") or "").strip()
                grades = (row.get("GRADES_SERVED_DESC") or "").strip()

                if not d_code or not d_name or d_code == "ALL":
                    continue
                districts_names[d_code] = d_name

                if detail_desc.lower() == "school" or (inst_num and inst_num != "ALL" and inst_name != "All Column Values"):
                    instn = inst_num.zfill(4) if inst_num.isdigit() else inst_num
                    all_cnt = parse_num(row.get("STUDENT_COUNT_ALL"))
                    ed_cnt = parse_num(row.get("STUDENT_COUNT_ED"))
                    ed_pct = round(ed_cnt / all_cnt * 100, 1) if (all_cnt and all_cnt > 0 and ed_cnt is not None) else None
                    schools_by_key[(d_code, instn)] = {
                        "name": inst_name,
                        "districtCode": d_code,
                        "districtName": d_name,
                        "grades": grades,
                        "studentCount": int(round(all_cnt)) if all_cnt is not None else None,
                        "ecoDisadvPct": ed_pct,
                        "attendanceRate": None,
                    }
        print(f"Loaded {len(schools_by_key):,} baseline schools across {len(districts_names)} districts from 2024-25 GOEWS Attendance.")
    else:
        print(f"Warning: {ATTENDANCE_CSV_2025} not found on disk.")

    # 2. Layer 2025-26 GaDOE Attendance Dashboard Data (updates real ED%, ADA%, and adds any new 2025-26 schools)
    att_2026 = read_gadoe_attendance_2026(ATTENDANCE_XLSX_2026)
    added_2026_att = 0
    for (d_code, instn), info in att_2026.items():
        d_name = districts_names.setdefault(d_code, clean_district_name(info["districtName"]))
        existing = schools_by_key.get((d_code, instn))
        if existing:
            if info["name"]:
                existing["name"] = info["name"]
            if info["studentCount"] is not None:
                existing["studentCount"] = info["studentCount"]
            if info["ecoDisadvPct"] is not None:
                existing["ecoDisadvPct"] = info["ecoDisadvPct"]
            if info["attendanceRate"] is not None:
                existing["attendanceRate"] = info["attendanceRate"]
        else:
            schools_by_key[(d_code, instn)] = {
                "name": info["name"],
                "districtCode": d_code,
                "districtName": d_name,
                "grades": "",
                "studentCount": info["studentCount"],
                "ecoDisadvPct": info["ecoDisadvPct"],
                "attendanceRate": info["attendanceRate"],
            }
            added_2026_att += 1
    if att_2026:
        print(f"Merged {len(att_2026):,} schools from 2025-26 GaDOE Attendance ({added_2026_att} newly opened schools added).")

    # 3. Layer 2025-26 and 2026-27 GaDOE October FTE Enrollment (updates latest Fall enrollment, grades served, and new schools)
    for yr_label, fte_path in (("2025-26", FTE_GRADE_2026), ("2026-27", FTE_GRADE_2027)):
        fte_records = read_fte_grade_csv(fte_path)
        added_fte = 0
        for (d_code, instn), info in fte_records.items():
            d_name = districts_names.setdefault(d_code, info["districtName"])
            existing = schools_by_key.get((d_code, instn))
            if existing:
                if info["grades"]:
                    existing["grades"] = info["grades"]
                if info["studentCount"] is not None:
                    existing["studentCount"] = info["studentCount"]
            else:
                schools_by_key[(d_code, instn)] = {
                    "name": info["name"],
                    "districtCode": d_code,
                    "districtName": d_name,
                    "grades": info["grades"],
                    "studentCount": info["studentCount"],
                    "ecoDisadvPct": None,
                    "attendanceRate": None,
                }
                added_fte += 1
        if fte_records:
            print(f"Merged {len(fte_records):,} schools from {yr_label} GaDOE October FTE ({added_fte} new schools added).")

    districts_map = {
        d_code: {"code": d_code, "name": d_name, "schools": []}
        for d_code, d_name in districts_names.items()
    }
    all_schools = []

    for (d_code, instn), rec in schools_by_key.items():
        sch_obj = {
            "code": f"{d_code}-{instn}",
            "name": rec["name"],
            "districtCode": d_code,
            "districtName": districts_names[d_code],
            "grades": rec["grades"],
            "studentCount": rec["studentCount"],
            "ecoDisadvPct": rec["ecoDisadvPct"],
            "attendanceRate": rec["attendanceRate"],
        }
        districts_map[d_code]["schools"].append(sch_obj)
        all_schools.append(sch_obj)

    districts_list = sorted(districts_map.values(), key=lambda d: d["name"])
    for d in districts_list:
        d["schools"].sort(key=lambda s: s["name"])
    all_schools.sort(key=lambda s: (s["districtName"], s["name"], s["code"]))

    output = {
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": ["GOEWS Downloadable Data Repository", "GaDOE Georgia Insights Data Downloads"],
        "totalDistricts": len(districts_list),
        "totalSchools": len(all_schools),
        "districts": districts_list,
        "allSchools": all_schools,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    print(f"Built real Georgia directory database: {len(districts_list)} districts, {len(all_schools):,} schools (zero fabricated fields).")
    print(f"Saved to: {OUTPUT_FILE}")


if __name__ == "__main__":
    build_comprehensive_db()
