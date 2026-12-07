#!/usr/bin/env python3
"""
Build Georgia Milestones (EOC/EOG) drilldown data for the front-end dashboard.

Parses the 5 most recent school years (KEEP_YEARS: 2021-22 through 2025-26) from:
  - GOEWS (formerly GOSA) EOC/EOG CSVs in server/data/gosa/{milestones_eoc,milestones_eog}/
    for 2021-22 through 2024-25.
  - GaDOE Georgia Insights Milestones Dashboard CSVs for 2025-26:
    * Milestones Dashboard Data - EOC - Winter 2025 and Spring 2026.csv
    * Milestones Dashboard Data - EOG - Spring 2026.csv

Produces:
  1. server/data/gosa/milestones_dashboard/<district_code>__<test_type>_<year>.json
     Keyed by "CONTENT_AREA|GRADE|SUBGROUP|ENTITY" (with STATE benchmark rows merged).
     Copied to client/data/milestones/ for on-demand static browser fetch.
  2. server/data/gosa/milestones_dashboard/_meta.json (and client/data/milestones/_meta.json)
     Real years, grades, subgroups, content areas per year, and comparability notes
     (including GaDOE's 2025-26 revised K-12 ELA standards baseline notice).

Suppression honesty rules:
  - GOEWS suppresses small-n counts as "TFS" (sometimes total NUM_TESTED_CNT, sometimes
    an individual level count while publishing its percent). Masked counts stay null and
    are never back-computed.
  - GaDOE Georgia Insights publishes NUMBER OF TESTS (n) and level percentages (no raw
    per-level count columns), masking all 4 percentages as "--" whenever n < 15. Records
    from GaDOE carry "noCounts": true so the UI distinguishes "percentages-only source
    (n >= 15)" from a TFS-suppressed cell while keeping n < 15 percentages strictly null.
"""

import csv
import json
import os
from collections import defaultdict
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "data", "gosa"))
EOC_DIR = os.path.join(DATA_DIR, "milestones_eoc")
EOG_DIR = os.path.join(DATA_DIR, "milestones_eog")
OUT_DIR = os.path.join(DATA_DIR, "milestones_dashboard")
CLIENT_OUT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "..", "client", "data", "milestones"))

SUPPRESSED_CODES = {"TFS", "--", "*", "N/A"}

# 5 most recent school years (2021-22 through 2025-26), sized for GitHub Pages' 1 GB limit.
KEEP_YEARS = {"2021-22", "2022-23", "2023-24", "2024-25", "2025-26"}

GADOE_2026_FILES = {
    "EOC": "Milestones Dashboard Data - EOC - Winter 2025 and Spring 2026.csv",
    "EOG": "Milestones Dashboard Data - EOG - Spring 2026.csv",
}

GADOE_CONTENT_AREA_MAP = {
    "United States History": "US History",
    "HS Physical Science": "Physical Science",
}

GADOE_SUBGROUP_MAP = {
    "All Students": "All Students",
    "Female": "Female",
    "Male": "Male",
    "Hispanic": "Hispanic",
    "Migrant": "Migrant",
    "Not Migrant": "Non-Migrant",
    "English Learner": "Limited English Proficient",
    "Not English Learner": "Not Limited English Proficient",
    "Student with Disabilities": "Students with Disabilities",
    "Student without Disabilities": "Students without Disabilities",
    "Black, Non-Hispanic": "Black or African American",
    "White, Non-Hispanic": "White",
    "Multi-racial": "Two or More Races",
    "Native American/Alaskan Native": "American Indian or Alaskan Native",
    "Asian/Pacific Islander": "Asian/Pacific Islander",
}

COMPARABILITY_NOTES = {
    "2025-26": {
        "English Language Arts": (
            "2025-26 marks the first administration of Georgia Milestones English Language Arts "
            "aligned to Georgia's revised K-12 ELA standards, with a new reporting scale and cut scores. "
            "2025-26 ELA proficiency establishes a new baseline and is not directly comparable to prior years."
        ),
        "Literature and Composition II": (
            "Literature and Composition II is a new Grade 10 End of Course assessment introduced in 2025-26 "
            "under Georgia's revised K-12 ELA standards (replacing American Literature and Composition). "
            "Results establish a new baseline."
        ),
    }
}


def goews_source_files(test_type):
    """GOEWS Milestones-era files only (EOC_*.csv / EOG_*.csv), excluding Lexile,
    pre-2015 EOCT, Alternate Assessment GAA2, and GaDOE 'Milestones Dashboard Data' files."""
    d = EOC_DIR if test_type == "EOC" else EOG_DIR
    if not os.path.exists(d):
        return []
    files = []
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".csv"):
            continue
        up = fn.upper()
        if "LEXILE" in up or up.startswith("EOCT") or up.startswith("GAA2") or "MILESTONES DASHBOARD DATA" in up:
            continue
        if not up.startswith(test_type):
            continue
        files.append(os.path.join(d, fn))
    return files


def parse_num(v):
    if v is None:
        return None
    v = str(v).strip()
    if v == "" or v in SUPPRESSED_CODES:
        return None
    try:
        f = float(v)
        return int(f) if f.is_integer() else round(f, 1)
    except ValueError:
        return None


def record_meta_and_chunk(chunks, meta, test_type, year, dist_cd, entity, content_area, grade, subgroup, record):
    ty_meta = meta[test_type]
    ty_meta["years"].add(year)
    ty_meta.setdefault("contentAreasByYear", {}).setdefault(year, set()).add(content_area)
    if grade != "ALL":
        ty_meta["grades"].add(grade)
    ty_meta["subgroups"].add(subgroup)

    record_key = f"{content_area}|{grade}|{subgroup}"
    if dist_cd == "ALL":
        chunks[(test_type, year, "STATE")][f"{record_key}|STATE"] = record
    else:
        chunks[(test_type, year, dist_cd)][f"{record_key}|{entity}"] = record


def process_goews_test_type(test_type, chunks, meta):
    files = goews_source_files(test_type)
    row_count = 0
    fully_available = 0
    partially_suppressed = 0
    fully_suppressed = 0
    skipped_bad_row = 0

    for path in files:
        fname = os.path.basename(path)
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.DictReader(f)
            for row in reader:
                row_count += 1
                year = (row.get("LONG_SCHOOL_YEAR") or "").strip()
                if year not in KEEP_YEARS:
                    continue
                dist_cd = (row.get("SCHOOL_DISTRCT_CD") or "").strip()
                instn = (row.get("INSTN_NUMBER") or "").strip()
                subgroup = (row.get("SUBGROUP_NAME") or "").strip()
                content_area = (row.get("TEST_CMPNT_TYP_NM") or "").strip()
                grade = (row.get("ACDMC_LVL") or "").strip() or "ALL GRADES"
                grade = "ALL" if grade == "ALL GRADES" else grade

                if not (year and dist_cd and instn and subgroup and content_area):
                    skipped_bad_row += 1
                    continue

                n = parse_num(row.get("NUM_TESTED_CNT"))
                l1 = parse_num(row.get("BEGIN_CNT"))
                l2 = parse_num(row.get("DEVELOPING_CNT"))
                l3 = parse_num(row.get("PROFICIENT_CNT"))
                l4 = parse_num(row.get("DISTINGUISHED_CNT"))
                l1p = parse_num(row.get("BEGIN_PCT"))
                l2p = parse_num(row.get("DEVELOPING_PCT"))
                l3p = parse_num(row.get("PROFICIENT_PCT"))
                l4p = parse_num(row.get("DISTINGUISHED_PCT"))

                record = {
                    "n": n, "l1": l1, "l2": l2, "l3": l3, "l4": l4,
                    "l1p": l1p, "l2p": l2p, "l3p": l3p, "l4p": l4p,
                }
                if n is None:
                    fully_suppressed += 1
                elif None in (l1, l2, l3, l4):
                    partially_suppressed += 1
                else:
                    fully_available += 1

                entity = "STATE" if dist_cd == "ALL" else ("DISTRICT" if instn == "ALL" else instn.zfill(4))
                record_meta_and_chunk(chunks, meta, test_type, year, dist_cd, entity, content_area, grade, subgroup, record)

        print(
            f"  parsed GOEWS {fname}: running totals -> rows={row_count:,} "
            f"full={fully_available:,} partial={partially_suppressed:,} suppressed={fully_suppressed:,}"
        )

    return row_count, fully_available, partially_suppressed, fully_suppressed, skipped_bad_row


def process_gadoe_2026(test_type, chunks, meta):
    """Ingests 2025-26 GaDOE Georgia Insights Milestones Dashboard CSV for EOC or EOG."""
    d = EOC_DIR if test_type == "EOC" else EOG_DIR
    path = os.path.join(d, GADOE_2026_FILES[test_type])
    if not os.path.exists(path):
        print(f"  Note: GaDOE 2025-26 file not found at {path}; skipping 2025-26 for {test_type}.")
        return 0, 0, 0, 0

    year = "2025-26"
    if year not in KEEP_YEARS:
        return 0, 0, 0, 0

    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        lines = f.read().splitlines()

    header_idx = None
    for idx, line in enumerate(lines[:10]):
        if "FISCAL YEAR" in line and "SYSTEM ID" in line and "CONTENT AREA" in line:
            header_idx = idx
            break
    if header_idx is None:
        print(f"  Warning: Unexpected header in {path}")
        return 0, 0, 0, 0

    row_count = 0
    reported = 0
    suppressed = 0
    skipped = 0

    # For EOG 2025-26, accumulate per-grade rows to build clean "ALL" grades rollups
    # where every tested grade for that (dist_cd, entity, content_area, subgroup) is unsuppressed.
    eog_rollups = defaultdict(list)

    reader = csv.DictReader(lines[header_idx:])
    for row in reader:
        row_count += 1
        fy = (row.get("FISCAL YEAR") or "").strip()
        if fy != "2026":
            continue

        dist_cd = (row.get("SYSTEM ID") or "").strip()
        sch_id = (row.get("SCHOOL ID") or "").strip()
        raw_area = (row.get("CONTENT AREA") or "").strip()
        raw_sg = (row.get("SUBGROUP") or "").strip()
        if not (dist_cd and sch_id and raw_area and raw_sg):
            skipped += 1
            continue

        content_area = GADOE_CONTENT_AREA_MAP.get(raw_area, raw_area)
        subgroup = GADOE_SUBGROUP_MAP.get(raw_sg, raw_sg)

        if test_type == "EOG":
            grade = (row.get("GRADE LEVEL") or "").strip()
            if not grade:
                skipped += 1
                continue
            grade = grade.zfill(2) if grade.isdigit() else grade
        else:
            grade = "ALL"

        entity = "STATE" if dist_cd == "ALL" else ("DISTRICT" if sch_id == "ALL" else (sch_id.zfill(4) if sch_id.isdigit() else sch_id))

        n = parse_num(row.get("NUMBER OF TESTS"))
        l1p = parse_num(row.get("% BEGINNING LEARNERS"))
        l2p = parse_num(row.get("% DEVELOPING LEARNERS"))
        l3p = parse_num(row.get("% PROFICIENT LEARNERS"))
        l4p = parse_num(row.get("% DISTINGUISHED LEARNERS"))

        record = {
            "n": n,
            "l1": None, "l2": None, "l3": None, "l4": None,
            "l1p": l1p, "l2p": l2p, "l3p": l3p, "l4p": l4p,
            "noCounts": True,
        }

        if None in (l1p, l2p, l3p, l4p):
            suppressed += 1
        else:
            reported += 1

        record_meta_and_chunk(chunks, meta, test_type, year, dist_cd, entity, content_area, grade, subgroup, record)

        if test_type == "EOG":
            eog_rollups[(dist_cd, entity, content_area, subgroup)].append((n, l1p, l2p, l3p, l4p))

    if test_type == "EOG":
        rollup_written = 0
        for (dist_cd, entity, content_area, subgroup), items in eog_rollups.items():
            if any(x[0] is None for x in items):
                total_n = None
            else:
                total_n = int(sum(x[0] for x in items))

            any_pct_suppressed = (not total_n) or any(None in (x[1], x[2], x[3], x[4]) for x in items)
            if any_pct_suppressed:
                rollup_rec = {
                    "n": total_n,
                    "l1": None, "l2": None, "l3": None, "l4": None,
                    "l1p": None, "l2p": None, "l3p": None, "l4p": None,
                    "noCounts": True,
                }
            else:
                w_l1 = round(sum(x[0] * x[1] for x in items) / total_n, 1)
                w_l2 = round(sum(x[0] * x[2] for x in items) / total_n, 1)
                w_l3 = round(sum(x[0] * x[3] for x in items) / total_n, 1)
                w_l4 = round(sum(x[0] * x[4] for x in items) / total_n, 1)
                rollup_rec = {
                    "n": total_n,
                    "l1": None, "l2": None, "l3": None, "l4": None,
                    "l1p": w_l1, "l2p": w_l2, "l3p": w_l3, "l4p": w_l4,
                    "noCounts": True,
                }
            record_meta_and_chunk(chunks, meta, "EOG", year, dist_cd, entity, content_area, "ALL", subgroup, rollup_rec)
            rollup_written += 1
        print(f"  computed {rollup_written:,} EOG 2025-26 ALL-grades rollups.")

    print(
        f"  parsed GaDOE 2025-26 {os.path.basename(path)}: rows={row_count:,} "
        f"reported={reported:,} suppressed(n<15)={suppressed:,} skipped={skipped:,}"
    )
    return row_count, reported, suppressed, skipped


def clean_stale_chunks(directory, valid_filenames):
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

    chunks = defaultdict(dict)
    meta = {
        "EOC": {"years": set(), "grades": set(), "subgroups": set(), "contentAreasByYear": {}},
        "EOG": {"years": set(), "grades": set(), "subgroups": set(), "contentAreasByYear": {}},
    }

    goews_totals = {}
    gadoe_totals = {}
    for test_type in ("EOC", "EOG"):
        print(f"\n=== Processing {test_type} ===")
        goews_totals[test_type] = process_goews_test_type(test_type, chunks, meta)
        gadoe_totals[test_type] = process_gadoe_2026(test_type, chunks, meta)

    state_chunks = {(tt, yr): recs for (tt, yr, key), recs in chunks.items() if key == "STATE"}
    district_keys = [k for k in chunks if k[2] != "STATE"]

    print(f"\nWriting {len(district_keys)} district x year x test-type files to {OUT_DIR} and {CLIENT_OUT_DIR} ...")
    valid_filenames = set()
    for test_type, year, dist_cd in district_keys:
        records = dict(chunks[(test_type, year, dist_cd)])
        records.update(state_chunks.get((test_type, year), {}))
        fname = f"{dist_cd}__{test_type}_{year}.json"
        valid_filenames.add(fname)
        payload = json.dumps(records, separators=(",", ":"))
        with open(os.path.join(OUT_DIR, fname), "w", encoding="utf-8") as f:
            f.write(payload)
        with open(os.path.join(CLIENT_OUT_DIR, fname), "w", encoding="utf-8") as f:
            f.write(payload)

    removed_server = clean_stale_chunks(OUT_DIR, valid_filenames)
    removed_client = clean_stale_chunks(CLIENT_OUT_DIR, valid_filenames)
    if removed_server or removed_client:
        print(f"Removed out-of-window chunk files: server={removed_server}, client={removed_client}")

    meta_out = {}
    for test_type, m in meta.items():
        meta_out[test_type] = {
            "years": sorted(m["years"]),
            "grades": sorted(m["grades"]),
            "subgroups": sorted(m["subgroups"]),
            "contentAreasByYear": {yr: sorted(areas) for yr, areas in sorted(m["contentAreasByYear"].items())},
        }
    meta_out["comparabilityNotes"] = COMPARABILITY_NOTES
    meta_out["sources"] = {
        "2021-22_to_2024-25": "GOEWS Downloadable Data Repository (download.gosa.ga.gov)",
        "2025-26": "GaDOE Georgia Insights Data Downloads (georgiainsights.gadoe.org/data-downloads/)",
    }
    meta_out["generatedAt"] = datetime.now().isoformat()

    for out_dir in (OUT_DIR, CLIENT_OUT_DIR):
        with open(os.path.join(out_dir, "_meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta_out, f, indent=2, sort_keys=True)

    print("\n=== Milestones Build Summary ===")
    for test_type in ("EOC", "EOG"):
        rows, full, partial, suppressed, skipped = goews_totals[test_type]
        g_rows, g_rep, g_sup, g_skip = gadoe_totals[test_type]
        print(
            f"{test_type} GOEWS (2021-22..2024-25): {rows:,} rows | {full:,} full | "
            f"{partial:,} partial | {suppressed:,} suppressed | {skipped:,} skipped"
        )
        print(
            f"{test_type} GaDOE (2025-26): {g_rows:,} rows | {g_rep:,} reported (n>=15) | "
            f"{g_sup:,} suppressed (n<15) | {g_skip:,} skipped"
        )
    print(f"District x year x test-type files written: {len(valid_filenames):,}")
    all_out_files = [fn for fn in os.listdir(CLIENT_OUT_DIR) if fn.endswith(".json")]
    total_bytes = sum(os.path.getsize(os.path.join(CLIENT_OUT_DIR, fn)) for fn in all_out_files)
    sizes = sorted(
        (os.path.getsize(os.path.join(CLIENT_OUT_DIR, fn)) for fn in all_out_files if fn != "_meta.json"),
        reverse=True,
    )
    if sizes:
        print(f"Total client output size: {total_bytes / 1_000_000:.1f} MB across {len(all_out_files):,} files")
        print(f"Largest chunk: {sizes[0] / 1_000:.0f} KB | Median chunk: {sizes[len(sizes) // 2] / 1_000:.0f} KB")


if __name__ == "__main__":
    main()
