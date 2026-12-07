#!/usr/bin/env python3
"""
Builds the Georgia Insights Data Downloads & Data Elements catalog JSONs for
client/catalog.html (and exports per-school/per-district Whole Child survey
links for build_school_profile_accountability.py).

Sources (100% official, Python stdlib only):
1. GaDOE Georgia Insights Data Downloads (all 3 tabs: State/System/School Files,
   Individual System Files, and Individual School Files):
   https://georgiainsights.gadoe.org/data-downloads/
2. GOEWS (formerly GOSA) Downloadable Data Repository tracked in manifest.json:
   https://download.gosa.ga.gov/
3. GaDOE Georgia Insights Data Elements Dictionary (Definitions, Data Collection,
   Valid Values, and Tags):
   https://georgiainsights.gadoe.org/data-elements/

Outputs:
- client/data/catalog/data_downloads.json
- client/data/catalog/data_elements.json
- server/data/gosa/catalog/whole_child_survey_links.json (intermediate lookup)
"""

import base64
import json
import os
import re
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

import check_gosa_updates as gosa_Sync

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_DATA_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "data", "gosa"))
SERVER_CATALOG_DIR = os.path.join(SERVER_DATA_DIR, "catalog")
CLIENT_CATALOG_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "..", "client", "data", "catalog"))
MANIFEST_FILE = os.path.join(SERVER_DATA_DIR, "manifest.json")

GADOE_ELEMENTS_URL = "https://georgiainsights.gadoe.org/data-elements/"
GADOE_FALLBACK_ELEMENTS_RESOURCE_KEY = "85159e90-4915-433b-9ba5-5f312ef6eaa9"
GADOE_FALLBACK_ELEMENTS_APIM = "https://wabi-us-north-central-h-primary-api.analysis.windows.net"

GADOE_BLOB_BASE = "https://stgadoegidatadownloads.blob.core.windows.net/datadownloads/"
GOEWS_REPO_BASE = "https://download.gosa.ga.gov/"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def redact_emails(text):
    if not text or not isinstance(text, str):
        return ""
    return EMAIL_RE.sub("[redacted-email]", text).strip()


def clean_str(val):
    if val is None:
        return ""
    s = redact_emails(str(val))
    # Replace em/en dashes in free-text descriptions with standard punctuation
    return s.replace("\u2014", " - ").replace("\u2013", "-")


def resolve_pbi_from_page(page_url, fallback_key, fallback_apim):
    resource_key = fallback_key
    apim_base = fallback_apim
    token = None
    try:
        req = urllib.request.Request(page_url, headers=gosa_Sync.HEADERS)
        html = gosa_Sync.read_url_bytes(req, timeout=30).decode("utf-8", errors="ignore")
        match = re.search(r"https://app\.powerbi\.com/view\?r=([A-Za-z0-9+/=%_-]+)", html)
        if match:
            token = urllib.parse.unquote(match.group(1))
            padded = token + "=" * (-len(token) % 4)
            decoded = json.loads(base64.b64decode(padded).decode("utf-8"))
            if decoded.get("k"):
                resource_key = decoded["k"]
    except Exception as e:
        print(f"  Note: Using fallback resource key for {page_url} ({e})")

    if token:
        try:
            view_req = urllib.request.Request(
                f"https://app.powerbi.com/view?r={token}", headers=gosa_Sync.HEADERS
            )
            view_html = gosa_Sync.read_url_bytes(view_req, timeout=30).decode("utf-8", errors="ignore")
            c_match = re.search(r"resolvedClusterUri\s*=\s*['\"](https://[^'\"]+)['\"]", view_html)
            if c_match:
                cluster_uri = c_match.group(1).rstrip("/")
                apim_base = cluster_uri.replace(
                    "-redirect.analysis.windows.net", "-api.analysis.windows.net"
                )
        except Exception as e:
            print(f"  Note: Using fallback APIM cluster for {page_url} ({e})")

    return resource_key, apim_base


def get_pbi_model_id(apim_base, resource_key):
    headers = dict(gosa_Sync.HEADERS)
    headers["X-PowerBI-ResourceKey"] = resource_key
    headers["Accept"] = "application/json"
    headers["ActivityId"] = str(uuid.uuid4())
    headers["RequestId"] = str(uuid.uuid4())
    req = urllib.request.Request(
        f"{apim_base}/public/reports/{resource_key}/modelsAndExploration?preferReadOnlySession=true",
        headers=headers,
    )
    data = json.loads(gosa_Sync.read_url_bytes(req, timeout=30).decode("utf-8"))
    return data["models"][0]["id"]


def run_pbi_query(apim_base, resource_key, model_id, entity, properties, where_clauses=None, limit=15000):
    select_items = [
        {
            "Column": {"Expression": {"SourceRef": {"Source": "t"}}, "Property": prop},
            "Name": f"c{idx}",
        }
        for idx, prop in enumerate(properties)
    ]
    query_obj = {
        "Version": 2,
        "From": [{"Name": "t", "Entity": entity, "Type": 0}],
        "Select": select_items,
    }
    if where_clauses:
        query_obj["Where"] = where_clauses

    payload = {
        "version": "1.0.0",
        "queries": [
            {
                "Query": {
                    "Commands": [
                        {
                            "SemanticQueryDataShapeCommand": {
                                "Query": query_obj,
                                "Binding": {
                                    "Primary": {
                                        "Groupings": [{"Projections": list(range(len(properties)))}]
                                    },
                                    "DataReduction": {
                                        "DataVolume": 4,
                                        "Primary": {"Window": {"Count": limit}},
                                    },
                                    "Version": 1,
                                },
                            }
                        }
                    ]
                },
                "QueryId": "",
                "ApplicationContext": {"DatasetId": "", "Sources": [{"ReportId": ""}]},
            }
        ],
        "cancelQueries": [],
        "modelId": model_id,
    }
    headers = dict(gosa_Sync.HEADERS)
    headers["X-PowerBI-ResourceKey"] = resource_key
    headers["Accept"] = "application/json"
    headers["Content-Type"] = "application/json;charset=UTF-8"
    headers["ActivityId"] = str(uuid.uuid4())
    headers["RequestId"] = str(uuid.uuid4())

    req = urllib.request.Request(
        f"{apim_base}/public/reports/querydata?synchronous=true",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    res = json.loads(gosa_Sync.read_url_bytes(req, timeout=60).decode("utf-8"))
    ds = res["results"][0]["result"]["data"]["dsr"]["DS"][0]
    rows = gosa_Sync.decode_pbi_dsr_rows(ds)
    is_complete = ds.get("IC", True)
    return rows, is_complete


def eq_clause(prop, literal_val):
    return {
        "Condition": {
            "Comparison": {
                "ComparisonKind": 0,
                "Left": {"Column": {"Expression": {"SourceRef": {"Source": "t"}}, "Property": prop}},
                "Right": {"Literal": {"Value": f"'{literal_val}'"}},
            }
        }
    }


def normalize_system_code(raw):
    if raw is None:
        return ""
    s = str(raw).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def normalize_school_code(sys_code, raw_sch_id, raw_sys_sch_id="", url=""):
    sys_c = normalize_system_code(sys_code)
    sch_s = normalize_system_code(raw_sch_id)
    if sys_c and sch_s and sch_s.isdigit():
        return f"{sys_c}-{sch_s.zfill(4)}"
    # Fallback: parse '601-1050' from System School ID or filename in URL
    for candidate in (str(raw_sys_sch_id or ""), urllib.parse.unquote(url or "")):
        m = re.search(r"\b(\d{3,7})-(\d{3,4})\b", candidate)
        if m:
            return f"{m.group(1)}-{m.group(2).zfill(4)}"
    return ""


def detect_ext(url, filetype_col=""):
    path_lower = urllib.parse.urlsplit(url).path.lower()
    for ext in (".xlsx", ".csv", ".pdf", ".zip", ".xls", ".docx", ".txt"):
        if path_lower.endswith(ext):
            return ext.lstrip(".").upper()
    ft = clean_str(filetype_col).lstrip(".").upper()
    return ft or "FILE"


def build_downloads_catalog():
    print("Querying GaDOE Georgia Insights Data Downloads (all 3 tabs)...")
    rk, apim = gosa_Sync.resolve_gadoe_pbi_endpoint()
    model_id = get_pbi_model_id(apim, rk)

    # First discover distinct (File_Type, Subcategory 1, School Year) slices so no
    # single PowerBI query exceeds its DSR row window.
    slice_rows, _ = run_pbi_query(
        apim,
        rk,
        model_id,
        "Data Download List",
        ["File_Type", "Subcategory 1", "School Year"],
        limit=1000,
    )

    cols = [
        "File_Type",
        "Data Category",
        "Subcategory 1",
        "Subcategory 2",
        "Level",
        "Grade Band",
        "School Year",
        "File Name",
        "Description",
        "System_ID",
        "System Name",
        "School_ID",
        "System School ID",
        "School Name",
        "filetype",
        "URL",
    ]

    all_gadoe_rows = []
    # Query 'General' and 'Individual System' directly, and slice 'Individual School' by (Subcategory 1, School Year)
    file_types = sorted({r[0] for r in slice_rows if r[0]})
    for ft in file_types:
        if ft != "Individual School":
            rows, complete = run_pbi_query(
                apim, rk, model_id, "Data Download List", cols, [eq_clause("File_Type", ft)], limit=15000
            )
            print(f"  GaDOE tab {ft!r}: {len(rows)} row(s) (complete={complete})")
            all_gadoe_rows.extend(rows)
        else:
            sub_slices = sorted({(r[1], r[2]) for r in slice_rows if r[0] == ft and r[1] and r[2]})
            ft_total = 0
            for sub1, yr in sub_slices:
                where = [
                    eq_clause("File_Type", ft),
                    eq_clause("Subcategory 1", sub1),
                    eq_clause("School Year", str(yr)),
                ]
                rows, complete = run_pbi_query(
                    apim, rk, model_id, "Data Download List", cols, where, limit=15000
                )
                ft_total += len(rows)
                if not complete:
                    print(f"  WARNING: slice ({ft}, {sub1}, {yr}) truncated at {len(rows)} rows")
                all_gadoe_rows.extend(rows)
            print(f"  GaDOE tab {ft!r}: {ft_total} row(s) across {len(sub_slices)} slice(s)")

    # Lookup tables for compact JSON encoding
    base_urls = [GADOE_BLOB_BASE, GOEWS_REPO_BASE, ""]
    categories = []
    cat_idx = {}
    subcats1 = []
    sub1_idx = {}
    subcats2 = []
    sub2_idx = {}
    levels = []
    lvl_idx = {}
    systems = {}  # sys_code -> sys_name

    def intern(val, table, index_map):
        v = clean_str(val)
        if not v:
            return -1
        if v not in index_map:
            index_map[v] = len(table)
            table.append(v)
        return index_map[v]

    def encode_url(raw_url):
        norm = gosa_Sync.normalize_url(raw_url.strip())
        if norm.startswith(GADOE_BLOB_BASE):
            return 0, urllib.parse.unquote(norm[len(GADOE_BLOB_BASE):])
        if norm.startswith(GOEWS_REPO_BASE):
            return 1, urllib.parse.unquote(norm[len(GOEWS_REPO_BASE):])
        return 2, norm

    records = []
    seen_keys = set()
    survey_links = {"bySchool": {}, "byDistrict": {}, "statewide": []}

    for row in all_gadoe_rows:
        (
            ft_tab,
            cat,
            sub1,
            sub2,
            level,
            grade_band,
            yr,
            file_name,
            desc,
            sys_id,
            sys_name,
            sch_id,
            sys_sch_id,
            sch_name,
            filetype_col,
            raw_url,
        ) = row
        if not raw_url or not isinstance(raw_url, str):
            continue
        raw_url = raw_url.strip()
        if ft_tab == "Individual School":
            tab_code = "school"
        elif ft_tab == "Individual System":
            tab_code = "system"
        else:
            tab_code = "general"

        sys_code = normalize_system_code(sys_id)
        sys_label = clean_str(sys_name)
        sch_label = clean_str(sch_name)
        sch_code = normalize_school_code(sys_code, sch_id, sys_sch_id, raw_url)
        if not sys_code and sch_code and "-" in sch_code:
            sys_code = sch_code.split("-")[0]
        if not sys_code and tab_code == "system":
            # Parse leading system code from filename e.g. '2026 - 636 - Columbia County-ES.xlsx'
            m_sys = re.search(r"\b20\d{2}\s*-\s*(\d{3,7})\s*-", urllib.parse.unquote(raw_url))
            if m_sys:
                sys_code = m_sys.group(1)

        if sys_code and sys_label and sys_code not in systems:
            systems[sys_code] = sys_label

        dedup_key = (tab_code, raw_url, sys_code, sch_code)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        b_idx, rel_u = encode_url(raw_url)
        ext = detect_ext(raw_url, filetype_col)
        disp_name = clean_str(file_name) or os.path.basename(urllib.parse.unquote(urllib.parse.urlsplit(raw_url).path))
        yr_str = clean_str(yr)

        rec = {
            "t": tab_code,
            "c": intern(cat or "Uncategorized", categories, cat_idx),
            "s1": intern(sub1, subcats1, sub1_idx),
            "s2": intern(sub2, subcats2, sub2_idx),
            "lv": intern(level or ft_tab, levels, lvl_idx),
            "y": yr_str,
            "fn": disp_name,
            "ft": ext,
            "b": b_idx,
            "u": rel_u,
        }
        gb_clean = clean_str(grade_band)
        if gb_clean and gb_clean.lower() != "all":
            rec["gb"] = gb_clean
        desc_clean = clean_str(desc)
        if desc_clean:
            rec["d"] = desc_clean
        if sys_code:
            rec["sy"] = sys_code
        elif sys_label:
            rec["sn"] = sys_label
        if sch_code:
            rec["sc"] = sch_code
        if sch_label:
            rec["sh"] = sch_label

        records.append(rec)

        # Collect Whole Child Survey links for School Profile
        if sub1 in ("Georgia School Climate Survey", "Georgia Student Health Survey"):
            norm_full_url = gosa_Sync.normalize_url(raw_url)
            # Extract band suffix (-ES, -MS, -HS) if present in filename
            fn_base = os.path.basename(urllib.parse.unquote(urllib.parse.urlsplit(raw_url).path))
            band_match = re.search(r"-(ES|MS|HS)\.[A-Za-z0-9]+$", fn_base, re.IGNORECASE)
            band = band_match.group(1).upper() if band_match else ""
            entry = {
                "survey": clean_str(sub1),
                "year": yr_str,
                "band": band,
                "filename": fn_base,
                "url": norm_full_url,
            }
            if tab_code == "school" and sch_code:
                survey_links["bySchool"].setdefault(sch_code, []).append(entry)
            elif tab_code == "system" and sys_code:
                survey_links["byDistrict"].setdefault(sys_code, []).append(entry)
            elif tab_code == "general":
                survey_links["statewide"].append(entry)

    # Also index GOEWS archive files from manifest.json so the catalog covers both portals
    goews_added = 0
    if os.path.exists(MANIFEST_FILE):
        with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        for url, info in manifest.get("files", {}).items():
            src = info.get("source") or gosa_Sync.detect_source(url)
            if src != "goews_repository":
                continue
            fn = info.get("filename") or gosa_Sync.clean_local_filename(url)
            rel_cat = (info.get("relative_path") or "general/").split("/")[0]
            pretty_cat = rel_cat.replace("_", " ").title()
            yr_int = gosa_Sync.extract_year(fn)
            b_idx, rel_u = encode_url(url)
            records.append(
                {
                    "t": "goews",
                    "c": intern("GOEWS Archive", categories, cat_idx),
                    "s1": intern(pretty_cat, subcats1, sub1_idx),
                    "s2": -1,
                    "lv": intern("State/System/School Level", levels, lvl_idx),
                    "y": str(yr_int) if yr_int else "",
                    "fn": clean_str(fn),
                    "ft": detect_ext(url),
                    "b": b_idx,
                    "u": rel_u,
                }
            )
            goews_added += 1

    # Sort records newest year first, then category, then filename
    records.sort(key=lambda r: (r.get("y", ""), r.get("fn", "")), reverse=True)

    # Sort survey links deterministically (newest year first, then survey name, then band)
    for k in survey_links["bySchool"]:
        survey_links["bySchool"][k].sort(key=lambda x: (x["year"], x["survey"], x["band"]), reverse=True)
    for k in survey_links["byDistrict"]:
        survey_links["byDistrict"][k].sort(key=lambda x: (x["year"], x["survey"], x["band"]), reverse=True)
    survey_links["statewide"].sort(key=lambda x: (x["year"], x["survey"], x["band"]), reverse=True)

    tab_counts = {}
    for r in records:
        tab_counts[r["t"]] = tab_counts.get(r["t"], 0) + 1

    catalog_payload = {
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": {
            "gadoeDownloads": gosa_Sync.GADOE_INSIGHTS_DOWNLOADS_URL,
            "goewsArchive": gosa_Sync.GOEWS_REPO_URL,
        },
        "tabCounts": tab_counts,
        "baseUrls": base_urls,
        "categories": categories,
        "subcategories1": subcats1,
        "subcategories2": subcats2,
        "levels": levels,
        "systems": systems,
        "files": records,
    }
    print(f"  Built downloads catalog: {len(records)} total files ({tab_counts}, GOEWS={goews_added})")
    print(
        f"  Indexed Whole Child survey links for {len(survey_links['bySchool'])} schools "
        f"and {len(survey_links['byDistrict'])} districts."
    )
    return catalog_payload, survey_links


def build_data_elements_dictionary():
    print(f"Querying GaDOE Georgia Insights Data Elements: {GADOE_ELEMENTS_URL}")
    rk, apim = resolve_pbi_from_page(
        GADOE_ELEMENTS_URL, GADOE_FALLBACK_ELEMENTS_RESOURCE_KEY, GADOE_FALLBACK_ELEMENTS_APIM
    )
    model_id = get_pbi_model_id(apim, rk)

    defs_rows, _ = run_pbi_query(
        apim, rk, model_id, "Definitions", ["Data Element", "Definition", "Data Collection(s)", "URL"]
    )
    coll_rows, _ = run_pbi_query(
        apim, rk, model_id, "Data Collection", ["Data Element", "Data Collection Abbr.", "Data Collection"]
    )
    val_rows, _ = run_pbi_query(
        apim, rk, model_id, "Valid Values", ["Data Element", "Valid Values", "Valid Values Order"]
    )
    tag_rows, _ = run_pbi_query(apim, rk, model_id, "Tags", ["Data Element", "Data Tags"])

    elements = {}
    for name, definition, colls_str, url in defs_rows:
        el_name = clean_str(name)
        if not el_name:
            continue
        elements[el_name] = {
            "name": el_name,
            "definition": clean_str(definition),
            "collectionsSummary": clean_str(colls_str),
            "collections": [],
            "validValues": [],
            "tags": [],
            "url": clean_str(url),
        }

    all_collections = {}
    for name, abbr, full_coll in coll_rows:
        el_name = clean_str(name)
        abbr_c = clean_str(abbr)
        full_c = clean_str(full_coll) or abbr_c
        if not el_name or not abbr_c:
            continue
        all_collections[abbr_c] = full_c
        el = elements.setdefault(
            el_name,
            {
                "name": el_name,
                "definition": "",
                "collectionsSummary": abbr_c,
                "collections": [],
                "validValues": [],
                "tags": [],
                "url": "",
            },
        )
        if not any(c["abbr"] == abbr_c for c in el["collections"]):
            el["collections"].append({"abbr": abbr_c, "name": full_c})

    val_grouped = {}
    for name, val_str, val_order in val_rows:
        el_name = clean_str(name)
        v_clean = clean_str(val_str)
        if not el_name or not v_clean:
            continue
        val_grouped.setdefault(el_name, []).append((clean_str(val_order), v_clean))

    for el_name, pairs in val_grouped.items():
        if el_name in elements:
            seen_v = set()
            ordered_v = []
            for _, v_clean in sorted(pairs, key=lambda x: x[0]):
                if v_clean not in seen_v:
                    seen_v.add(v_clean)
                    ordered_v.append(v_clean)
            elements[el_name]["validValues"] = ordered_v

    all_tags = set()
    for name, tag_str in tag_rows:
        el_name = clean_str(name)
        t_clean = clean_str(tag_str)
        if el_name in elements and t_clean:
            all_tags.add(t_clean)
            if t_clean not in elements[el_name]["tags"]:
                elements[el_name]["tags"].append(t_clean)

    sorted_elements = sorted(elements.values(), key=lambda e: e["name"].upper())
    for el in sorted_elements:
        el["collections"].sort(key=lambda c: c["abbr"])
        el["tags"].sort()

    payload = {
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": GADOE_ELEMENTS_URL,
        "totalElements": len(sorted_elements),
        "collections": [
            {"abbr": k, "name": v} for k, v in sorted(all_collections.items(), key=lambda x: x[0])
        ],
        "tags": sorted(all_tags),
        "elements": sorted_elements,
    }
    print(
        f"  Built data elements dictionary: {len(sorted_elements)} elements, "
        f"{len(all_collections)} collections, {len(all_tags)} tags."
    )
    return payload


def main():
    os.makedirs(SERVER_CATALOG_DIR, exist_ok=True)
    os.makedirs(CLIENT_CATALOG_DIR, exist_ok=True)

    downloads_payload, survey_links = build_downloads_catalog()
    elements_payload = build_data_elements_dictionary()

    downloads_out = os.path.join(CLIENT_CATALOG_DIR, "data_downloads.json")
    elements_out = os.path.join(CLIENT_CATALOG_DIR, "data_elements.json")
    surveys_out = os.path.join(SERVER_CATALOG_DIR, "whole_child_survey_links.json")

    with open(downloads_out, "w", encoding="utf-8") as f:
        json.dump(downloads_payload, f, separators=(",", ":"))
    with open(elements_out, "w", encoding="utf-8") as f:
        json.dump(elements_payload, f, separators=(",", ":"))
    with open(surveys_out, "w", encoding="utf-8") as f:
        json.dump(survey_links, f, separators=(",", ":"))

    print(
        f"Wrote {downloads_out} ({os.path.getsize(downloads_out) / (1024 * 1024):.2f} MB), "
        f"{elements_out} ({os.path.getsize(elements_out) / 1024:.1f} KB), "
        f"and {surveys_out} ({os.path.getsize(surveys_out) / 1024:.1f} KB)."
    )


if __name__ == "__main__":
    main()
