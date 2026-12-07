#!/usr/bin/env python3
"""
Georgia School Data Socioeconomic vs. Achievement Regression Analysis

Computes real Ordinary Least Squares (OLS) linear regression between each
school's % Economically Disadvantaged and its Georgia Milestones (EOC/EOG)
achievement rate (% Proficient + Distinguished, "All Students" subgroup) across
the 5 most recent school years (2021-22 through 2025-26):
  - 2021-22 through 2024-25: GOEWS Attendance CSVs (STUDENT_COUNT_ED / STUDENT_COUNT_ALL)
    paired with GOEWS Milestones EOC/EOG CSVs.
  - 2025-26: GaDOE Georgia Insights Attendance Dashboard Data - 2026.xlsx
    (Economically Disadvantaged / All Students, verified 100% identical definition
    to GOEWS Attendance) + FTE 2026-1 grade-span classification paired with GaDOE
    Georgia Insights 2025-26 Milestones EOC/EOG CSVs.

Produces:
  1. server/data/gosa/regression/<test_type>_<content_area_slug>_<year>_<grade>.json
     Copied to client/data/regression/ for on-demand browser fetch.
  2. server/data/gosa/regression/_meta.json (and client/data/regression/_meta.json)
"""

import csv
import glob
import json
import math
import os
from collections import defaultdict

from _xlsx_stdlib import iter_xlsx_dicts
from build_comprehensive_gosa_db import clean_district_name, read_fte_grade_csv, read_gadoe_attendance_2026

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "data", "gosa"))
EOC_DIR = os.path.join(DATA_DIR, "milestones_eoc")
EOG_DIR = os.path.join(DATA_DIR, "milestones_eog")
ATTENDANCE_DIR = os.path.join(DATA_DIR, "attendance")
ENROLLMENT_DIR = os.path.join(DATA_DIR, "enrollment")
OUT_DIR = os.path.join(DATA_DIR, "regression")
CLIENT_OUT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "..", "client", "data", "regression"))

SUPPRESSED_CODES = {"TFS", "--", "*", "N/A"}

KEEP_YEARS = ("2021-22", "2022-23", "2023-24", "2024-25", "2025-26")

# Maps each GOEWS year to file prefix patterns (picking the latest revision on disk).
GOEWS_ATTENDANCE_PATTERNS = {
    "2021-22": "Attendance_2022_*.csv",
    "2022-23": "Attendance_2022-23_*.csv",
    "2023-24": "Attendance_2023-24_*.csv",
    "2024-25": "Attendance_2024-25_*.csv",
}

GADOE_2026_FILES = {
    "EOC": "Milestones Dashboard Data - EOC - Winter 2025 and Spring 2026.csv",
    "EOG": "Milestones Dashboard Data - EOG - Spring 2026.csv",
}

GADOE_CONTENT_AREA_MAP = {
    "United States History": "US History",
    "HS Physical Science": "Physical Science",
}


def parse_num(v):
    if v is None:
        return None
    v = str(v).strip()
    if v == "" or v in SUPPRESSED_CODES:
        return None
    try:
        return float(v)
    except ValueError:
        return None


def classify_level(grades_served):
    grades = set(g.strip() for g in (grades_served or "").split(",") if g.strip())
    if grades & {"09", "10", "11", "12"}:
        return "High"
    if grades & {"06", "07", "08"}:
        return "Middle"
    return "Elementary"


def resolve_goews_attendance_file(year):
    matches = sorted(glob.glob(os.path.join(ATTENDANCE_DIR, GOEWS_ATTENDANCE_PATTERNS[year])))
    if not matches:
        raise FileNotFoundError(f"No GOEWS Attendance CSV found for {year} in {ATTENDANCE_DIR}")
    return matches[-1]


def load_goews_school_info(year):
    path = resolve_goews_attendance_file(year)
    info = {}
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if (row.get("DETAIL_LVL_DESC") or "").strip() != "School":
                continue
            dist_cd = (row.get("SCHOOL_DSTRCT_CD") or "").strip()
            instn = (row.get("INSTN_NUMBER") or "").strip()
            if not dist_cd or not instn:
                continue
            instn = instn.zfill(4) if instn.isdigit() else instn
            all_cnt = parse_num(row.get("STUDENT_COUNT_ALL"))
            ed_cnt = parse_num(row.get("STUDENT_COUNT_ED"))
            if all_cnt is None or ed_cnt is None or all_cnt <= 0:
                continue
            grades_desc = (row.get("GRADES_SERVED_DESC") or "").strip()
            info[(dist_cd, instn)] = {
                "name": (row.get("INSTN_NAME") or "").strip(),
                "districtName": (row.get("SCHOOL_DSTRCT_NM") or "").strip(),
                "grades": grades_desc,
                "level": classify_level(grades_desc),
                "edPct": round(ed_cnt / all_cnt * 100, 1),
            }
    return info


def load_gadoe_2026_school_info(prior_year_info):
    """Loads 2025-26 per-school ED% from Attendance Dashboard Data - 2026.xlsx and
    grade-span school level from FTE Enrollment by Grade Fiscal Year2026-1 School.csv
    (falling back to Attendance 2026 Grade Level sheet or 2024-25 GRADES_SERVED_DESC)."""
    xlsx_path = os.path.join(ATTENDANCE_DIR, "Attendance Dashboard Data - 2026.xlsx")
    fte_path = os.path.join(ENROLLMENT_DIR, "FTE Enrollment by Grade Fiscal Year2026-1 School.csv")

    att_2026 = read_gadoe_attendance_2026(xlsx_path)
    fte_2026 = read_fte_grade_csv(fte_path)

    # Fallback grade band detection from Attendance 2026 Grade Level sheet if a school is not in FTE
    att_levels = {}
    if os.path.exists(xlsx_path):
        band_sets = defaultdict(set)
        for row in iter_xlsx_dicts(xlsx_path, "Grade Level"):
            d_code = row.get("System ID", "").strip()
            sch_id = row.get("School ID", "").strip()
            if not d_code or not sch_id or d_code.lower() == "all" or sch_id.lower() == "all" or not sch_id.isdigit():
                continue
            instn = sch_id.zfill(4)
            sg = row.get("Subgroup", "").strip()
            cnt = parse_num(row.get("Total Students"))
            if cnt is not None and cnt > 0:
                band_sets[(d_code, instn)].add(sg)
        for key, sgs in band_sets.items():
            if any(x in sgs for x in ("Grades 9-12", "Grade 9", "Grade 10", "Grade 11", "Grade 12")):
                att_levels[key] = "High"
            elif any(x in sgs for x in ("Grades 6-8", "Grade 6", "Grade 7", "Grade 8")):
                att_levels[key] = "Middle"
            else:
                att_levels[key] = "Elementary"

    canonical_districts = {k[0]: v["districtName"] for k, v in prior_year_info.items()}

    info = {}
    for key, rec in att_2026.items():
        if rec["ecoDisadvPct"] is None:
            continue
        d_code, instn = key
        fte_rec = fte_2026.get(key)
        prior_rec = prior_year_info.get(key)
        if fte_rec and fte_rec["grades"]:
            level = classify_level(fte_rec["grades"])
        elif key in att_levels:
            level = att_levels[key]
        elif prior_rec:
            level = prior_rec["level"]
        else:
            level = "Elementary"

        d_name = canonical_districts.get(d_code) or (fte_rec["districtName"] if fte_rec else clean_district_name(rec["districtName"]))
        info[key] = {
            "name": rec["name"] or (fte_rec["name"] if fte_rec else (prior_rec["name"] if prior_rec else "")),
            "districtName": d_name,
            "level": level,
            "edPct": rec["ecoDisadvPct"],
        }
    return info


def goews_source_files(test_type, by_grade):
    d = EOC_DIR if test_type == "EOC" else EOG_DIR
    if not os.path.exists(d):
        return []
    files = []
    for fn in sorted(os.listdir(d)):
        up = fn.upper()
        if (
            not fn.endswith(".csv")
            or "LEXILE" in up
            or up.startswith("EOCT")
            or up.startswith("GAA2")
            or "MILESTONES DASHBOARD DATA" in up
        ):
            continue
        is_by_grade = "BY_GRADE" in up or "BY_GRAD" in up
        if is_by_grade != by_grade:
            continue
        if not up.startswith(test_type):
            continue
        files.append(os.path.join(d, fn))
    return files


def load_achievement(test_type, keep_years):
    """{year: {content_area: {grade: {(dist_cd, instn): met_pct}}}} for School-level
    All Students rows across GOEWS (2021-22..2024-25) and GaDOE (2025-26)."""
    out = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))

    def consume_goews(path, force_all_grade):
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.DictReader(f)
            for row in reader:
                year = (row.get("LONG_SCHOOL_YEAR") or "").strip()
                if year not in keep_years:
                    continue
                if (row.get("SUBGROUP_NAME") or "").strip() != "All Students":
                    continue
                raw_grade = (row.get("ACDMC_LVL") or "").strip()
                if force_all_grade:
                    if raw_grade and raw_grade != "ALL GRADES":
                        continue
                    grade = "ALL"
                else:
                    if not raw_grade or raw_grade == "ALL GRADES":
                        continue
                    grade = raw_grade
                dist_cd = (row.get("SCHOOL_DISTRCT_CD") or "").strip()
                instn = (row.get("INSTN_NUMBER") or "").strip()
                if not dist_cd or not instn or dist_cd == "ALL" or instn == "ALL":
                    continue
                instn = instn.zfill(4) if instn.isdigit() else instn
                content_area = (row.get("TEST_CMPNT_TYP_NM") or "").strip()
                if not content_area:
                    continue
                l3p = parse_num(row.get("PROFICIENT_PCT"))
                l4p = parse_num(row.get("DISTINGUISHED_PCT"))
                if l3p is None or l4p is None:
                    continue
                out[year][content_area][grade][(dist_cd, instn)] = round(l3p + l4p, 1)

    for path in goews_source_files(test_type, by_grade=False):
        consume_goews(path, force_all_grade=True)
    if test_type == "EOG":
        for path in goews_source_files(test_type, by_grade=True):
            consume_goews(path, force_all_grade=False)

    # GaDOE 2025-26 Milestones Dashboard CSV
    if "2025-26" in keep_years:
        d = EOC_DIR if test_type == "EOC" else EOG_DIR
        gadoe_path = os.path.join(d, GADOE_2026_FILES[test_type])
        if os.path.exists(gadoe_path):
            with open(gadoe_path, "r", encoding="utf-8-sig", errors="replace") as f:
                lines = f.read().splitlines()
            header_idx = next(
                (i for i, ln in enumerate(lines[:10]) if "FISCAL YEAR" in ln and "SYSTEM ID" in ln),
                None,
            )
            if header_idx is not None:
                eog_school_grades = defaultdict(list)
                for row in csv.DictReader(lines[header_idx:]):
                    if (row.get("FISCAL YEAR") or "").strip() != "2026":
                        continue
                    if (row.get("SUBGROUP") or "").strip() != "All Students":
                        continue
                    dist_cd = (row.get("SYSTEM ID") or "").strip()
                    sch_id = (row.get("SCHOOL ID") or "").strip()
                    if not dist_cd or not sch_id or dist_cd == "ALL" or sch_id == "ALL":
                        continue
                    instn = sch_id.zfill(4) if sch_id.isdigit() else sch_id
                    raw_area = (row.get("CONTENT AREA") or "").strip()
                    if not raw_area:
                        continue
                    content_area = GADOE_CONTENT_AREA_MAP.get(raw_area, raw_area)
                    n = parse_num(row.get("NUMBER OF TESTS"))
                    l3p = parse_num(row.get("% PROFICIENT LEARNERS"))
                    l4p = parse_num(row.get("% DISTINGUISHED LEARNERS"))
                    met_pct = round(l3p + l4p, 1) if (l3p is not None and l4p is not None) else None

                    if test_type == "EOC":
                        if met_pct is not None:
                            out["2025-26"][content_area]["ALL"][(dist_cd, instn)] = met_pct
                    else:
                        grade = (row.get("GRADE LEVEL") or "").strip()
                        if not grade:
                            continue
                        grade = grade.zfill(2) if grade.isdigit() else grade
                        if met_pct is not None:
                            out["2025-26"][content_area][grade][(dist_cd, instn)] = met_pct
                        eog_school_grades[(content_area, dist_cd, instn)].append((n, l3p, l4p))

                if test_type == "EOG":
                    for (content_area, dist_cd, instn), items in eog_school_grades.items():
                        if any(x[0] is None or x[1] is None or x[2] is None for x in items):
                            continue
                        tot_n = sum(x[0] for x in items)
                        if tot_n > 0:
                            weighted_met = round(sum(x[0] * (x[1] + x[2]) for x in items) / tot_n, 1)
                            out["2025-26"][content_area]["ALL"][(dist_cd, instn)] = weighted_met

    return out


def ols(points):
    n = len(points)
    sum_x = sum(p[0] for p in points)
    sum_y = sum(p[1] for p in points)
    sum_xy = sum(p[0] * p[1] for p in points)
    sum_x2 = sum(p[0] ** 2 for p in points)
    sum_y2 = sum(p[1] ** 2 for p in points)

    denom_slope = n * sum_x2 - sum_x ** 2
    slope = (n * sum_xy - sum_x * sum_y) / denom_slope if denom_slope else 0
    intercept = (sum_y - slope * sum_x) / n

    denom_r = math.sqrt((n * sum_x2 - sum_x ** 2) * (n * sum_y2 - sum_y ** 2))
    r = (n * sum_xy - sum_x * sum_y) / denom_r if denom_r else 0
    return slope, intercept, r, r ** 2


def clean_stale_files(directory, valid_filenames):
    if not os.path.exists(directory):
        return 0
    removed = 0
    for fn in os.listdir(directory):
        if fn.endswith(".json") and fn != "_meta.json" and fn not in valid_filenames:
            os.remove(os.path.join(directory, fn))
            removed += 1
    return removed


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(CLIENT_OUT_DIR, exist_ok=True)

    keep_years = set(KEEP_YEARS)

    print("Loading real per-school ED% and grade-span classification from GOEWS & GaDOE Attendance...")
    school_info_by_year = {}
    for yr in ("2021-22", "2022-23", "2023-24", "2024-25"):
        school_info_by_year[yr] = load_goews_school_info(yr)
    school_info_by_year["2025-26"] = load_gadoe_2026_school_info(school_info_by_year["2024-25"])

    for yr in KEEP_YEARS:
        print(f"  {yr}: {len(school_info_by_year[yr]):,} schools with real ED% on record")

    meta = {
        "EOC": {"years": [], "contentAreasByYear": {}, "gradesByContentAreaYear": {}},
        "EOG": {"years": [], "contentAreasByYear": {}, "gradesByContentAreaYear": {}},
    }
    combo_count = 0
    total_points = 0
    valid_filenames = set()

    for test_type in ("EOC", "EOG"):
        print(f"\n=== {test_type} ===")
        achievement = load_achievement(test_type, keep_years)
        years_with_data = sorted(achievement.keys())
        meta[test_type]["years"] = years_with_data

        for year in years_with_data:
            content_areas = sorted(achievement[year].keys())
            meta[test_type]["contentAreasByYear"][year] = content_areas
            school_info = school_info_by_year.get(year, {})

            for content_area in content_areas:
                grades = sorted(achievement[year][content_area].keys())
                usable_grades = []
                slug = content_area.lower().replace(" ", "-").replace(":", "").replace("/", "-")

                for grade in grades:
                    points = []
                    for (dist_cd, instn), met_pct in achievement[year][content_area][grade].items():
                        info = school_info.get((dist_cd, instn))
                        if not info:
                            continue
                        points.append({
                            "code": f"{dist_cd}-{instn}",
                            "name": info["name"],
                            "districtCode": dist_cd,
                            "districtName": info["districtName"],
                            "level": info["level"],
                            "x": info["edPct"],
                            "y": met_pct,
                        })

                    if len(points) < 5:
                        print(
                            f"  {year} / {content_area} / grade {grade}: only {len(points)} schools "
                            f"with both figures, skipped"
                        )
                        continue

                    usable_grades.append(grade)
                    points.sort(key=lambda p: (p["x"], p["code"]))
                    slope, intercept, r, r_sq = ols([(p["x"], p["y"]) for p in points])

                    sign = "+" if intercept >= 0 else "-"
                    payload = {
                        "testType": test_type,
                        "contentArea": content_area,
                        "year": year,
                        "grade": grade,
                        "ols": {
                            "n": len(points),
                            "slope": round(slope, 3),
                            "intercept": round(intercept, 2),
                            "r": round(r, 3),
                            "rSquared": round(r_sq, 3),
                            "equation": f"y = {slope:.2f}x {sign} {abs(intercept):.1f}",
                        },
                        "points": points,
                    }

                    fname = f"{test_type}_{slug}_{year}_{grade}.json"
                    valid_filenames.add(fname)
                    for out_dir in (OUT_DIR, CLIENT_OUT_DIR):
                        with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as f:
                            json.dump(payload, f, separators=(",", ":"))

                    combo_count += 1
                    total_points += len(points)
                    print(
                        f"  {year} / {content_area} / grade {grade}: n={len(points):,} schools | "
                        f"r={r:.3f} | R^2={r_sq:.3f} | y = {slope:.2f}x {sign} {abs(intercept):.1f}"
                    )

                meta[test_type]["gradesByContentAreaYear"].setdefault(year, {})[content_area] = usable_grades
                if not usable_grades:
                    meta[test_type]["contentAreasByYear"][year].remove(content_area)

    removed_s = clean_stale_files(OUT_DIR, valid_filenames)
    removed_c = clean_stale_files(CLIENT_OUT_DIR, valid_filenames)
    if removed_s or removed_c:
        print(f"Removed out-of-window regression files: server={removed_s}, client={removed_c}")

    for out_dir in (OUT_DIR, CLIENT_OUT_DIR):
        with open(os.path.join(out_dir, "_meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, sort_keys=True)

    print(f"\n=== Regression Build Summary ===")
    print(f"Combinations written: {combo_count} ({total_points:,} school-year data points across all models)")
    print(f"Output: {OUT_DIR}")
    print(f"Client copy: {CLIENT_OUT_DIR}")


if __name__ == "__main__":
    main()
