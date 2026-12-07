#!/usr/bin/env python3
"""
Georgia School Profile Enrollment & Demographics Builder

Parses real per-school Fall total enrollment and race/ethnicity/gender percentages
across the 4 most recent school years (2023-24, 2024-25, 2025-26, and Fall 2026-27):
  - 2023-24 and 2024-25: GOEWS Enrollment_by_Grade_*.csv (Fall snapshot) and
    Enrollment_by_Subgroup_Metrics_*.csv.
  - 2025-26 (FTE 2026-1, Oct 7, 2025) and 2026-27 (FTE 2027-1, Oct 6, 2026):
    GaDOE Georgia Insights October FTE Enrollment by Grade and FTE Enrollment by
    Race_Ethnicity and Gender School CSVs (with 2025-26 gender counts cross-checked
    against Attendance Dashboard Data - 2026.xlsx when small race-by-gender cells
    are masked with '*').

Suppression rules:
  - GOEWS "TFS" and GaDOE "*" cells become null (never estimated).
  - If any grade row feeding a GOEWS total enrollment sum was suppressed,
    enrollmentPartial is true.

Produces:
  server/data/gosa/enrollment_profile/enrollment_profile.json
  client/data/enrollment/enrollment_profile.json
"""

import csv
import glob
import json
import os

from _xlsx_stdlib import iter_xlsx_dicts

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "data", "gosa"))
ENROLLMENT_DIR = os.path.join(DATA_DIR, "enrollment")
ATTENDANCE_DIR = os.path.join(DATA_DIR, "attendance")
OUT_DIR = os.path.join(DATA_DIR, "enrollment_profile")
CLIENT_OUT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "..", "client", "data", "enrollment"))

SUPPRESSED_CODES = {"TFS", "*", "--", "N/A"}

GOEWS_YEARS = {
    "2023-24": {
        "grade_pattern": "Enrollment_by_Grade_2023-24_*.csv",
        "subgroup_pattern": "Enrollment_by_Subgroup_Metrics_2023-24_*.csv",
    },
    "2024-25": {
        "grade_pattern": "Enrollment_by_Grade_2024-25_*.csv",
        "subgroup_pattern": "Enrollment_by_Subgroup_Metrics_2024-25_*.csv",
    },
}

GADOE_FTE_YEARS = {
    "2025-26": {
        "grade": "FTE Enrollment by Grade Fiscal Year2026-1 School.csv",
        "race_gender": "FTE Enrollment by Race_Ethnicity and Gender Fiscal Year2026-1 School.csv",
        "attendance_xlsx": "Attendance Dashboard Data - 2026.xlsx",
    },
    "2026-27": {
        "grade": "FTE Enrollment by Grade Fiscal Year2027-1 School.csv",
        "race_gender": "FTE Enrollment by Race_Ethnicity and Gender Fiscal Year2027-1 School.csv",
        "attendance_xlsx": None,
    },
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


def resolve_latest_file(directory, pattern):
    matches = sorted(glob.glob(os.path.join(directory, pattern)))
    if not matches:
        raise FileNotFoundError(f"No file matching {pattern} in {directory}")
    return matches[-1]


def load_goews_total_enrollment(path):
    totals = {}
    partial = {}
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if (row.get("DETAIL_LVL_DESC") or "").strip() != "School":
                continue
            if (row.get("ENROLLMENT_PERIOD") or "").strip() != "Fall":
                continue
            dist_cd = (row.get("SCHOOL_DSTRCT_CD") or "").strip()
            instn = (row.get("INSTN_NUMBER") or "").strip()
            if not dist_cd or not instn:
                continue
            instn = instn.zfill(4) if instn.isdigit() else instn
            key = (dist_cd, instn)
            count = parse_num(row.get("ENROLLMENT_COUNT"))
            if count is None:
                partial[key] = True
                continue
            totals[key] = totals.get(key, 0) + count
            partial.setdefault(key, False)

    return {
        key: {"totalEnrollment": int(round(total)), "enrollmentPartial": partial.get(key, False)}
        for key, total in totals.items()
    }


def load_goews_demographics(path):
    out = {}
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
            out[(dist_cd, instn)] = {
                "pctAsian": parse_num(row.get("ENROLL_PCT_ASIAN")),
                "pctNative": parse_num(row.get("ENROLL_PCT_NATIVE")),
                "pctBlack": parse_num(row.get("ENROLL_PCT_BLACK")),
                "pctHispanic": parse_num(row.get("ENROLL_PCT_HISPANIC")),
                "pctMultiracial": parse_num(row.get("ENROLL_PCT_MULTIRACIAL")),
                "pctWhite": parse_num(row.get("ENROLL_PCT_WHITE")),
                "pctMale": parse_num(row.get("ENROLL_PCT_MALE")),
                "pctFemale": parse_num(row.get("ENROLL_PCT_FEMALE")),
            }
    return out


def load_attendance_gender_pcts(xlsx_path):
    if not xlsx_path or not os.path.exists(xlsx_path):
        return {}
    counts = {}
    for row in iter_xlsx_dicts(xlsx_path, "Subgroups"):
        if row.get("Group", "").strip() != "Gender":
            continue
        d_code = row.get("System ID", "").strip()
        sch_id = row.get("School ID", "").strip()
        if not d_code or not sch_id or d_code.lower() == "all" or sch_id.lower() == "all" or not sch_id.isdigit():
            continue
        instn = sch_id.zfill(4)
        sg = row.get("Subgroup", "").strip()
        cnt = parse_num(row.get("Total Students"))
        if cnt is not None and sg in ("Male", "Female"):
            counts.setdefault((d_code, instn), {})[sg] = cnt

    out = {}
    for key, gmap in counts.items():
        if "Male" in gmap and "Female" in gmap and (gmap["Male"] + gmap["Female"]) > 0:
            tot = gmap["Male"] + gmap["Female"]
            out[key] = (round(gmap["Male"] / tot * 100, 1), round(gmap["Female"] / tot * 100, 1))
    return out


def load_gadoe_fte_year(grade_file, race_gender_file, attendance_xlsx_name=None):
    grade_path = os.path.join(ENROLLMENT_DIR, grade_file)
    rg_path = os.path.join(ENROLLMENT_DIR, race_gender_file)
    att_path = os.path.join(ATTENDANCE_DIR, attendance_xlsx_name) if attendance_xlsx_name else None
    att_gender = load_attendance_gender_pcts(att_path)

    totals = {}
    with open(grade_path, "r", encoding="utf-8-sig", errors="replace") as f:
        lines = f.read().splitlines()
    g_hdr = next(i for i, ln in enumerate(lines[:10]) if "System ID" in ln and "Grade PK" in ln)
    for raw_row in csv.DictReader(lines[g_hdr:]):
        row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items()}
        d_code = row.get("System ID", "")
        sch_raw = row.get("SChool Name") or row.get("School Name") or ""
        if not d_code or "-" not in sch_raw or sch_raw.lower() == "system total":
            continue
        instn_part = sch_raw.split("-", 1)[0].strip()
        if not instn_part.isdigit():
            continue
        instn = instn_part.zfill(4)
        tot = parse_num(row.get("Total"))
        totals[(d_code, instn)] = {
            "totalEnrollment": int(round(tot)) if tot is not None else None,
            "enrollmentPartial": False,
        }

    rg_rows = {}
    with open(rg_path, "r", encoding="utf-8-sig", errors="replace") as f:
        rg_lines = f.read().splitlines()
    r_hdr = next(i for i, ln in enumerate(rg_lines[:10]) if "System ID" in ln and "Ethnic Hispanic" in ln)
    for raw_row in csv.DictReader(rg_lines[r_hdr:]):
        row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items()}
        d_code = row.get("System ID", "")
        sch_raw = row.get("School ID", "")
        gender = row.get("Gender", "")
        if not d_code or "-" not in sch_raw or gender not in ("Female", "Male", "Total"):
            continue
        instn_part = sch_raw.split("-", 1)[0].strip()
        if not instn_part.isdigit():
            continue
        instn = instn_part.zfill(4)
        rg_rows.setdefault((d_code, instn), {})[gender] = row

    race_cols = (
        "Ethnic Hispanic",
        "Race AmericanIndian",
        "Race Asian",
        "Race Black",
        "Race Pacific Islander",
        "Race White",
        "Two or more Races",
    )

    demographics = {}
    for key, gmap in rg_rows.items():
        tot_info = totals.get(key)
        total_enr = tot_info["totalEnrollment"] if tot_info else None
        t_row = gmap.get("Total", {})

        def pct_for(col_name):
            if not total_enr or total_enr <= 0:
                return None
            val = parse_num(t_row.get(col_name))
            if val is None:
                return None
            return round(val / total_enr * 100, 1)

        # Asian: combine Asian + Pacific Islander only when Asian is unsuppressed; never back-compute '*'
        pct_asian = pct_for("Race Asian")
        if pct_asian is not None and total_enr and total_enr > 0:
            pi_val = parse_num(t_row.get("Race Pacific Islander"))
            a_val = parse_num(t_row.get("Race Asian"))
            if pi_val is not None and a_val is not None:
                pct_asian = round((a_val + pi_val) / total_enr * 100, 1)

        # Gender percentages: exact when neither Female nor Male row has any masked '*' cell;
        # otherwise use unmasked Attendance gender counts when available (2025-26), or None if heavily masked.
        pct_male, pct_female = None, None
        f_row = gmap.get("Female")
        m_row = gmap.get("Male")
        if f_row and m_row and total_enr and total_enr > 0:
            f_vals = [parse_num(f_row.get(c)) for c in race_cols]
            m_vals = [parse_num(m_row.get(c)) for c in race_cols]
            if None not in f_vals and None not in m_vals:
                f_sum = sum(f_vals)
                m_sum = sum(m_vals)
                if (f_sum + m_sum) > 0:
                    pct_male = round(m_sum / (f_sum + m_sum) * 100, 1)
                    pct_female = round(f_sum / (f_sum + m_sum) * 100, 1)
            elif key in att_gender:
                pct_male, pct_female = att_gender[key]
            else:
                # If unmasked known gender counts account for >= 95% of total enrollment,
                # report rounded share of known counts; otherwise keep suppressed (None).
                f_known = sum(v for v in f_vals if v is not None)
                m_known = sum(v for v in m_vals if v is not None)
                if (f_known + m_known) >= 0.95 * total_enr and (f_known + m_known) > 0:
                    pct_male = round(m_known / (f_known + m_known) * 100, 1)
                    pct_female = round(f_known / (f_known + m_known) * 100, 1)

        demographics[key] = {
            "pctAsian": pct_asian,
            "pctNative": pct_for("Race AmericanIndian"),
            "pctBlack": pct_for("Race Black"),
            "pctHispanic": pct_for("Ethnic Hispanic"),
            "pctMultiracial": pct_for("Two or more Races"),
            "pctWhite": pct_for("Race White"),
            "pctMale": pct_male,
            "pctFemale": pct_female,
        }

    return totals, demographics


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(CLIENT_OUT_DIR, exist_ok=True)

    out = {}

    for year, pats in sorted(GOEWS_YEARS.items()):
        grade_path = resolve_latest_file(ENROLLMENT_DIR, pats["grade_pattern"])
        sub_path = resolve_latest_file(ENROLLMENT_DIR, pats["subgroup_pattern"])
        print(f"Parsing real GOEWS enrollment data for {year}...")
        print(f"  Grade-level file: {os.path.basename(grade_path)}")
        totals = load_goews_total_enrollment(grade_path)
        print(
            f"  {len(totals):,} schools with total enrollment "
            f"({sum(1 for v in totals.values() if v['enrollmentPartial']):,} partial)"
        )
        print(f"  Subgroup-metrics file: {os.path.basename(sub_path)}")
        demographics = load_goews_demographics(sub_path)
        print(f"  {len(demographics):,} schools with ethnicity/gender percentages")

        for key in set(totals.keys()) | set(demographics.keys()):
            dist_cd, instn = key
            rec = {}
            rec.update(totals.get(key, {"totalEnrollment": None, "enrollmentPartial": False}))
            rec.update(
                demographics.get(
                    key,
                    {
                        "pctAsian": None, "pctNative": None, "pctBlack": None, "pctHispanic": None,
                        "pctMultiracial": None, "pctWhite": None, "pctMale": None, "pctFemale": None,
                    },
                )
            )
            out.setdefault(f"{dist_cd}-{instn}", {})[year] = rec

    for year, cfg in sorted(GADOE_FTE_YEARS.items()):
        grade_path = os.path.join(ENROLLMENT_DIR, cfg["grade"])
        if not os.path.exists(grade_path):
            print(f"Note: GaDOE FTE file missing for {year} ({grade_path}), skipping.")
            continue
        print(f"Parsing real GaDOE October FTE enrollment data for {year}...")
        totals, demographics = load_gadoe_fte_year(cfg["grade"], cfg["race_gender"], cfg["attendance_xlsx"])
        print(
            f"  {len(totals):,} schools with Fall FTE total enrollment; "
            f"{len(demographics):,} with race/gender records"
        )
        for key in set(totals.keys()) | set(demographics.keys()):
            dist_cd, instn = key
            rec = {}
            rec.update(totals.get(key, {"totalEnrollment": None, "enrollmentPartial": False}))
            rec.update(
                demographics.get(
                    key,
                    {
                        "pctAsian": None, "pctNative": None, "pctBlack": None, "pctHispanic": None,
                        "pctMultiracial": None, "pctWhite": None, "pctMale": None, "pctFemale": None,
                    },
                )
            )
            out.setdefault(f"{dist_cd}-{instn}", {})[year] = rec

    total_years = len(GOEWS_YEARS) + len(GADOE_FTE_YEARS)
    for out_dir in (OUT_DIR, CLIENT_OUT_DIR):
        out_path = os.path.join(out_dir, "enrollment_profile.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(out, f, separators=(",", ":"), sort_keys=True)
        size_kb = os.path.getsize(out_path) / 1024
        print(f"Wrote {len(out):,} school records (up to {total_years} years each) to {out_path} ({size_kb:.0f} KB)")


if __name__ == "__main__":
    main()
