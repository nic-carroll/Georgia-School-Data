#!/usr/bin/env python3
"""
Builds the 3-year Accountability, School Climate, Graduation Rate, and Whole Child
Survey workbook index for client/schoolprofile.html and client/slides.html.

Sources (100% official, Python stdlib only via _xlsx_stdlib.py and csv):
1. CCRPI Scoring by Component (2022-23, 2023-24, 2024-25):
   - GaDOE Georgia Insights 2023, 2024, and 2025 CCRPI Scoring by Component .xlsx
2. School Climate Star Ratings (2023-24, 2024-25; paused statewide prior to 2023-24):
   - GaDOE Georgia Insights 2024 and 2025 School Climate Star Ratings .xlsx
3. 4-Year Adjusted Cohort Graduation Rate (ACGR) & Senate Bill 431 On-Time Graduation Rate
   (2022-23, 2023-24, 2024-25):
   - GOEWS Graduation_Rate_2022-23 CSV + GaDOE 2024 & 2025 4-Year Cohort Graduation Rate .xlsx
   - GaDOE 2023, 2024, and 2025 On Time Graduation Rate .xlsx
4. Whole Child Individual School & District Survey Workbooks (Tabs 2 & 3 of Georgia Insights):
   - server/data/gosa/catalog/whole_child_survey_links.json (built by build_georgia_insights_catalog.py)

Suppressed or non-applicable cells ('NA', 'N/A', 'TFS', 'Too Few Students', 'No Data', '*')
remain null and are never estimated or back-computed.
"""

import csv
import glob
import json
import os

from _xlsx_stdlib import iter_xlsx_dicts, list_xlsx_sheets

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
GOSA_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "data", "gosa"))
CCRPI_DIR = os.path.join(GOSA_DIR, "ccrpi")
GRAD_DIR = os.path.join(GOSA_DIR, "graduation_rate")
SURVEY_LINKS_FILE = os.path.join(GOSA_DIR, "catalog", "whole_child_survey_links.json")

SERVER_OUT_DIR = os.path.join(GOSA_DIR, "accountability_profile")
CLIENT_OUT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "..", "client", "data", "accountability"))

YEARS = ["2022-23", "2023-24", "2024-25"]

SUPPRESSED_TOKENS = {
    "",
    "NA",
    "N/A",
    "TFS",
    "TOO FEW STUDENTS",
    "NO DATA",
    "*",
    "--",
    ".",
}


def parse_float(val, digits=1):
    if val is None:
        return None
    s = str(val).strip().replace("%", "").replace(",", "")
    if s.upper() in SUPPRESSED_TOKENS:
        return None
    try:
        return round(float(s), digits)
    except ValueError:
        return None


def parse_int(val):
    if val is None:
        return None
    s = str(val).strip().replace(",", "")
    if s.upper() in SUPPRESSED_TOKENS:
        return None
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def norm_sys_code(raw):
    if raw is None:
        return ""
    s = str(raw).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def norm_school_key(sys_raw, sch_raw):
    sys_c = norm_sys_code(sys_raw)
    sch_c = norm_sys_code(sch_raw)
    if not sys_c or not sch_c:
        return None
    if sys_c.upper() in ("ALL", "STATE") or sch_c.upper() == "STATE":
        return "STATE"
    if sch_c.upper() == "ALL":
        return f"DISTRICT:{sys_c}"
    if sch_c.isdigit():
        return f"{sys_c}-{sch_c.zfill(4)}"
    return None


def find_latest_file(folder, pattern):
    matches = sorted(glob.glob(os.path.join(folder, pattern)))
    return matches[-1] if matches else None


def parse_ccrpi_components(schools):
    year_files = {
        "2022-23": find_latest_file(CCRPI_DIR, "2023*CCRPI*Scoring*Component*.xlsx"),
        "2023-24": find_latest_file(CCRPI_DIR, "2024*CCRPI*Scoring*Component*.xlsx"),
        "2024-25": find_latest_file(CCRPI_DIR, "2025*CCRPI*Scoring*Component*.xlsx"),
    }
    cluster_order = {"E": 0, "M": 1, "H": 2}
    for yr, fp in year_files.items():
        if not fp or not os.path.exists(fp):
            print(f"  Warning: Missing CCRPI Scoring by Component file for {yr}")
            continue
        sheet_name = list_xlsx_sheets(fp)[0][0]
        count = 0
        for row in iter_xlsx_dicts(fp, sheet_name, header_row_index=0):
            key = norm_school_key(row.get("System ID"), row.get("School ID"))
            if not key or key.startswith("DISTRICT:") or key == "STATE":
                continue
            cluster = (row.get("Grade Cluster") or "").strip().upper()
            if cluster not in ("E", "M", "H"):
                continue
            cm = parse_float(row.get("Content Mastery"), 1)
            prog = parse_float(row.get("Progress"), 1)
            cg = parse_float(row.get("Closing Gaps"), 1)
            read = parse_float(row.get("Readiness"), 1)
            grad_comp = parse_float(row.get("Graduation Rate"), 1)
            if all(v is None for v in (cm, prog, cg, read, grad_comp)):
                continue

            rec = schools.setdefault(key, {}).setdefault("years", {}).setdefault(yr, {})
            clusters = rec.setdefault("ccrpi", [])
            # Update if cluster already exists, else append
            existing = next((c for c in clusters if c["cluster"] == cluster), None)
            entry = {
                "cluster": cluster,
                "contentMastery": cm,
                "progress": prog,
                "closingGaps": cg,
                "readiness": read,
                "graduationComponent": grad_comp,
            }
            if existing:
                existing.update(entry)
            else:
                clusters.append(entry)
            clusters.sort(key=lambda c: cluster_order.get(c["cluster"], 9))
            count += 1
        print(f"  Parsed {yr} CCRPI components from {os.path.basename(fp)}: {count} school-cluster rows")


def parse_climate_stars(schools):
    year_files = {
        "2023-24": find_latest_file(CCRPI_DIR, "2024*School Climate Star*.xlsx"),
        "2024-25": find_latest_file(CCRPI_DIR, "2025*School Climate Star*.xlsx"),
    }
    for yr, fp in year_files.items():
        if not fp or not os.path.exists(fp):
            print(f"  Warning: Missing School Climate Star Ratings file for {yr}")
            continue
        sheet_name = list_xlsx_sheets(fp)[0][0]
        count = 0
        for row in iter_xlsx_dicts(fp, sheet_name, header_row_index=0):
            sys_id = row.get("System ID") or row.get("District Code")
            sch_id = row.get("School ID") or row.get("School Code")
            key = norm_school_key(sys_id, sch_id)
            if not key or key.startswith("DISTRICT:") or key == "STATE":
                continue
            stars = parse_float(row.get("School Climate Star Rating"), 2)
            if stars is None:
                continue
            comp_group = (row.get("Comparison Group") or "").strip()
            rec = schools.setdefault(key, {}).setdefault("years", {}).setdefault(yr, {})
            rec["climateStars"] = stars
            if comp_group:
                rec["climateGroup"] = comp_group
            count += 1
        print(f"  Parsed {yr} Climate Star Ratings from {os.path.basename(fp)}: {count} schools")


def parse_cohort_graduation(schools):
    # 2022-23 from GOEWS Graduation_Rate_2022-23 CSV (exact class size, graduates, and rate)
    csv_23 = find_latest_file(GRAD_DIR, "Graduation_Rate_2022-23*.csv")
    if csv_23 and os.path.exists(csv_23):
        count = 0
        with open(csv_23, "r", encoding="utf-8-sig", errors="replace") as f:
            for row in csv.DictReader(f):
                if (row.get("DETAIL_LVL_DESC") or "").strip() != "School":
                    continue
                if (row.get("LABEL_LVL_1_DESC") or "").strip() != "Grad Rate -ALL Students":
                    continue
                key = norm_school_key(row.get("SCHOOL_DSTRCT_CD"), row.get("INSTN_NUMBER"))
                if not key or key.startswith("DISTRICT:") or key == "STATE":
                    continue
                rate = parse_float(row.get("PROGRAM_PERCENT"), 2)
                cohort_n = parse_int(row.get("TOTAL_COUNT"))
                grad_n = parse_int(row.get("PROGRAM_TOTAL"))
                if rate is None and cohort_n is None:
                    continue
                rec = schools.setdefault(key, {}).setdefault("years", {}).setdefault("2022-23", {})
                rec["gradRate4Yr"] = rate
                rec["gradCohortSize"] = cohort_n
                rec["gradTotal"] = grad_n
                count += 1
        print(f"  Parsed 2022-23 4-Year Cohort Grad Rate from {os.path.basename(csv_23)}: {count} schools")

    # 2023-24 and 2024-25 from GaDOE 4-Year Cohort Graduation Rate .xlsx (sheet 'ALL Student')
    xlsx_years = {
        "2023-24": find_latest_file(GRAD_DIR, "2024*4-Year Cohort Graduation Rate*.xlsx"),
        "2024-25": find_latest_file(GRAD_DIR, "2025*4-Year Cohort Graduation Rate*.xlsx"),
    }
    for yr, fp in xlsx_years.items():
        if not fp or not os.path.exists(fp):
            print(f"  Warning: Missing 4-Year Cohort Graduation Rate file for {yr}")
            continue
        sheet_name = list_xlsx_sheets(fp)[0][0]
        count = 0
        for row in iter_xlsx_dicts(fp, sheet_name, header_row_index=0):
            if (row.get("Reporting Level") or "").strip() != "School":
                continue
            key = norm_school_key(row.get("System ID"), row.get("School ID"))
            if not key or key.startswith("DISTRICT:") or key == "STATE":
                continue
            rate = parse_float(row.get("Graduation Rate"), 2)
            cohort_n = parse_int(row.get("Graduation Class Size"))
            grad_n = parse_int(row.get("Total Graduated"))
            if rate is None and cohort_n is None:
                continue
            rec = schools.setdefault(key, {}).setdefault("years", {}).setdefault(yr, {})
            rec["gradRate4Yr"] = rate
            rec["gradCohortSize"] = cohort_n
            rec["gradTotal"] = grad_n
            count += 1
        print(f"  Parsed {yr} 4-Year Cohort Grad Rate from {os.path.basename(fp)}: {count} schools")


def parse_ontime_graduation(schools):
    year_files = {
        "2022-23": find_latest_file(GRAD_DIR, "2023*On Time Graduation Rate*.xlsx"),
        "2023-24": find_latest_file(GRAD_DIR, "2024*On Time Graduation Rate*.xlsx"),
        "2024-25": find_latest_file(GRAD_DIR, "2025*On Time Graduation Rate*.xlsx"),
    }
    for yr, fp in year_files.items():
        if not fp or not os.path.exists(fp):
            continue
        sheet_name = list_xlsx_sheets(fp)[0][0]
        count = 0
        # Row 0 is Senate Bill 431 statutory note; Row 1 is the column header row
        for row in iter_xlsx_dicts(fp, sheet_name, header_row_index=1):
            if (row.get("Reporting Level") or "").strip() != "School":
                continue
            if (row.get("Reporting Label") or "").strip().upper() != "ALL STUDENTS":
                continue
            key = norm_school_key(row.get("System ID"), row.get("School ID"))
            if not key or key.startswith("DISTRICT:") or key == "STATE":
                continue
            rate = parse_float(row.get("On-Time Graduation Rate"), 2)
            if rate is None:
                continue
            rec = schools.setdefault(key, {}).setdefault("years", {}).setdefault(yr, {})
            rec["onTimeGradRate"] = rate
            count += 1
        print(f"  Parsed {yr} On-Time Grad Rate from {os.path.basename(fp)}: {count} schools")


def main():
    os.makedirs(SERVER_OUT_DIR, exist_ok=True)
    os.makedirs(CLIENT_OUT_DIR, exist_ok=True)

    schools = {}
    parse_ccrpi_components(schools)
    parse_climate_stars(schools)
    parse_cohort_graduation(schools)
    parse_ontime_graduation(schools)

    survey_links = {"bySchool": {}, "byDistrict": {}, "statewide": []}
    if os.path.exists(SURVEY_LINKS_FILE):
        with open(SURVEY_LINKS_FILE, "r", encoding="utf-8") as f:
            survey_links = json.load(f)

    # Attach school-level survey workbooks directly onto each school entry
    for sch_code, links in survey_links.get("bySchool", {}).items():
        schools.setdefault(sch_code, {})["surveys"] = links

    payload = {
        "years": YEARS,
        "schools": schools,
        "districtSurveys": survey_links.get("byDistrict", {}),
        "statewideSurveys": survey_links.get("statewide", []),
    }

    server_out = os.path.join(SERVER_OUT_DIR, "accountability_profile.json")
    client_out = os.path.join(CLIENT_OUT_DIR, "accountability_profile.json")
    for out_path in (server_out, client_out):
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, separators=(",", ":"))

    print(
        f"Wrote {client_out} ({os.path.getsize(client_out) / (1024 * 1024):.2f} MB) "
        f"covering {len(schools)} schools across {YEARS}."
    )


if __name__ == "__main__":
    main()
