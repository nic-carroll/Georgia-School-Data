#!/usr/bin/env python3
"""
Georgia School Data Update Checker and Multi-Source Ingestion Tool

Checks both official Georgia state education data portals using only Python stdlib:
1. GOEWS (formerly GOSA) Downloadable Data Repository:
   - https://download.gosa.ga.gov/
   - https://goews.georgia.gov/dashboards-data-report-card/downloadable-data
2. GaDOE Georgia Insights Data Downloads Catalog:
   - https://georgiainsights.gadoe.org/data-downloads/
   Queries the public Data Download List model backing Georgia Insights to discover
   all statewide and school-level CSV/XLSX releases hosted on
   https://stgadoegidatadownloads.blob.core.windows.net/datadownloads/

Tracks manifest in server/data/gosa/manifest.json and writes summary reports to
server/data/gosa/latest_update_report.json.
"""

import argparse
import base64
import gzip
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from html.parser import HTMLParser

GOEWS_REPO_URL = "https://download.gosa.ga.gov/"
GOEWS_PORTAL_URL = "https://goews.georgia.gov/dashboards-data-report-card/downloadable-data"
GADOE_INSIGHTS_DOWNLOADS_URL = "https://georgiainsights.gadoe.org/data-downloads/"
# Fallback public Publish-to-Web resource key embedded on georgiainsights.gadoe.org/data-downloads/
GADOE_FALLBACK_PBI_RESOURCE_KEY = "7980ab4d-81b7-4e48-931c-09f17b5c1392"
GADOE_FALLBACK_PBI_APIM = "https://wabi-us-north-central-h-primary-api.analysis.windows.net"

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "gosa"))
MANIFEST_FILE = os.path.join(DATA_DIR, "manifest.json")
REPORT_FILE = os.path.join(DATA_DIR, "latest_update_report.json")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}

RETRY_COOLDOWN_DAYS = 30
DOWNLOADABLE_EXTS = (".csv", ".xls", ".xlsx", ".zip")

# GaDOE Georgia Insights subcategories that produce hundreds of per-district survey workbooks
# rather than statewide/school-level tabular datasets.
GADOE_EXCLUDED_SUBCATEGORIES = {
    "Georgia School Climate Survey",
    "Georgia Student Health Survey",
}


class AnchorLinkParser(HTMLParser):
    def __init__(self, base_url):
        super().__init__()
        self.base_url = base_url
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        for attr, val in attrs:
            if attr == "href" and val:
                full = urllib.parse.urljoin(self.base_url, val.strip())
                path_lower = urllib.parse.urlsplit(full).path.lower()
                if path_lower.endswith(DOWNLOADABLE_EXTS):
                    self.links.append(full)


def ensure_dirs():
    os.makedirs(DATA_DIR, exist_ok=True)


def load_manifest():
    if os.path.exists(MANIFEST_FILE):
        try:
            with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
                manifest = json.load(f)
                manifest.setdefault("files", {})
                manifest.setdefault("blocked", {})
                manifest.setdefault("sources", {})
                return manifest
        except Exception as e:
            print(f"Warning: Failed to load manifest: {e}")
    return {"last_checked": None, "sources": {}, "files": {}, "blocked": {}}


def save_manifest(manifest):
    with open(MANIFEST_FILE, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)


def read_url_bytes(req, timeout=30):
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return raw


def fetch_html_links(page_url, label):
    print(f"Fetching {label}: {page_url}")
    req = urllib.request.Request(page_url, headers=HEADERS)
    try:
        html = read_url_bytes(req, timeout=30).decode("utf-8", errors="ignore")
        parser = AnchorLinkParser(page_url)
        parser.feed(html)
        links = list(dict.fromkeys(parser.links))
        print(f"  Found {len(links)} downloadable file link(s) on {label}.")
        return links
    except Exception as e:
        print(f"  Error fetching {label} ({page_url}): {e}")
        return []


def resolve_gadoe_pbi_endpoint():
    """Dynamically discovers the PowerBI Publish-to-Web resourceKey and API cluster
    from https://georgiainsights.gadoe.org/data-downloads/ so token or cluster
    updates on GaDOE's WordPress page are picked up automatically."""
    resource_key = GADOE_FALLBACK_PBI_RESOURCE_KEY
    apim_base = GADOE_FALLBACK_PBI_APIM
    token = None

    try:
        req = urllib.request.Request(GADOE_INSIGHTS_DOWNLOADS_URL, headers=HEADERS)
        html = read_url_bytes(req, timeout=30).decode("utf-8", errors="ignore")
        match = re.search(r"https://app\.powerbi\.com/view\?r=([A-Za-z0-9+/=%_-]+)", html)
        if match:
            token = urllib.parse.unquote(match.group(1))
            padded = token + "=" * (-len(token) % 4)
            decoded = json.loads(base64.b64decode(padded).decode("utf-8"))
            if decoded.get("k"):
                resource_key = decoded["k"]
    except Exception as e:
        print(f"  Note: Using fallback Georgia Insights resource key ({e})")

    if token:
        try:
            view_req = urllib.request.Request(f"https://app.powerbi.com/view?r={token}", headers=HEADERS)
            view_html = read_url_bytes(view_req, timeout=30).decode("utf-8", errors="ignore")
            c_match = re.search(r"resolvedClusterUri\s*=\s*['\"](https://[^'\"]+)['\"]", view_html)
            if c_match:
                cluster_uri = c_match.group(1).rstrip("/")
                apim_base = cluster_uri.replace("-redirect.analysis.windows.net", "-api.analysis.windows.net")
        except Exception as e:
            print(f"  Note: Using fallback Georgia Insights APIM cluster ({e})")

    return resource_key, apim_base


def decode_pbi_dsr_rows(ds):
    """Decodes PowerBI SemanticQueryDataShape DSR compressed rows (R repeat bitmask,
    null bitmask, and ValueDicts lookup tables) into plain Python tuples."""
    dicts = ds.get("ValueDicts", {})
    ph_list = ds.get("PH", [])
    if not ph_list or not ph_list[0].get("DM0"):
        return []
    dm = ph_list[0]["DM0"]
    schema = dm[0].get("S", [])
    col_dicts = {idx: dicts[col_meta["DN"]] for idx, col_meta in enumerate(schema) if "DN" in col_meta}
    num_cols = len(schema)
    prev = [None] * num_cols
    rows = []

    for item in dm:
        if "S" in item and len(item["S"]) == num_cols:
            col_dicts = {idx: dicts[col_meta["DN"]] for idx, col_meta in enumerate(item["S"]) if "DN" in col_meta}
        c_vals = item.get("C", [])
        r_mask = item.get("R", 0)
        null_mask = item.get("\u00d8", 0)
        cur = []
        c_idx = 0
        for col in range(num_cols):
            if (r_mask >> col) & 1:
                val = prev[col]
            elif (null_mask >> col) & 1:
                val = None
            else:
                raw_v = c_vals[c_idx] if c_idx < len(c_vals) else None
                c_idx += 1
                if col in col_dicts and isinstance(raw_v, int) and 0 <= raw_v < len(col_dicts[col]):
                    val = col_dicts[col][raw_v]
                else:
                    val = raw_v
            cur.append(val)
        prev = cur
        rows.append(cur)
    return rows


def fetch_gadoe_insights_links():
    """Queries GaDOE Georgia Insights Data Downloads catalog for all statewide,
    district-level, and school-level downloadable CSV/XLS/XLSX files."""
    print(f"Fetching GaDOE Georgia Insights catalog: {GADOE_INSIGHTS_DOWNLOADS_URL}")
    resource_key, apim_base = resolve_gadoe_pbi_endpoint()

    base_headers = dict(HEADERS)
    base_headers["X-PowerBI-ResourceKey"] = resource_key
    base_headers["Accept"] = "application/json"

    try:
        models_req = urllib.request.Request(
            f"{apim_base}/public/reports/{resource_key}/modelsAndExploration?preferReadOnlySession=true",
            headers=dict(base_headers, ActivityId=str(uuid.uuid4()), RequestId=str(uuid.uuid4())),
        )
        models_data = json.loads(read_url_bytes(models_req, timeout=30).decode("utf-8"))
        model_id = models_data["models"][0]["id"]

        # Query Data Download List excluding per-district Climate/Health survey files
        payload = {
            "version": "1.0.0",
            "queries": [
                {
                    "Query": {
                        "Commands": [
                            {
                                "SemanticQueryDataShapeCommand": {
                                    "Query": {
                                        "Version": 2,
                                        "From": [{"Name": "d", "Entity": "Data Download List", "Type": 0}],
                                        "Select": [
                                            {
                                                "Column": {
                                                    "Expression": {"SourceRef": {"Source": "d"}},
                                                    "Property": "Data Category",
                                                },
                                                "Name": "cat",
                                            },
                                            {
                                                "Column": {
                                                    "Expression": {"SourceRef": {"Source": "d"}},
                                                    "Property": "Subcategory 1",
                                                },
                                                "Name": "sub1",
                                            },
                                            {
                                                "Column": {
                                                    "Expression": {"SourceRef": {"Source": "d"}},
                                                    "Property": "School Year",
                                                },
                                                "Name": "yr",
                                            },
                                            {
                                                "Column": {
                                                    "Expression": {"SourceRef": {"Source": "d"}},
                                                    "Property": "URL",
                                                },
                                                "Name": "url",
                                            },
                                        ],
                                        "Where": [
                                            {
                                                "Condition": {
                                                    "Not": {
                                                        "Expression": {
                                                            "In": {
                                                                "Expressions": [
                                                                    {
                                                                        "Column": {
                                                                            "Expression": {"SourceRef": {"Source": "d"}},
                                                                            "Property": "Subcategory 1",
                                                                        }
                                                                    }
                                                                ],
                                                                "Values": [
                                                                    [{"Literal": {"Value": f"'{s}'"}}]
                                                                    for s in sorted(GADOE_EXCLUDED_SUBCATEGORIES)
                                                                ],
                                                            }
                                                        }
                                                    }
                                                }
                                            },
                                            {
                                                "Condition": {
                                                    "Comparison": {
                                                        "ComparisonKind": 0,
                                                        "Left": {
                                                            "Column": {
                                                                "Expression": {"SourceRef": {"Source": "d"}},
                                                                "Property": "School_ID",
                                                            }
                                                        },
                                                        "Right": {"Literal": {"Value": "null"}},
                                                    }
                                                }
                                            },
                                            {
                                                "Condition": {
                                                    "Comparison": {
                                                        "ComparisonKind": 0,
                                                        "Left": {
                                                            "Column": {
                                                                "Expression": {"SourceRef": {"Source": "d"}},
                                                                "Property": "System_ID",
                                                            }
                                                        },
                                                        "Right": {"Literal": {"Value": "null"}},
                                                    }
                                                }
                                            },
                                        ],
                                    },
                                    "Binding": {
                                        "Primary": {"Groupings": [{"Projections": [0, 1, 2, 3]}]},
                                        "DataReduction": {
                                            "DataVolume": 4,
                                            "Primary": {"Window": {"Count": 5000}},
                                        },
                                        "Version": 1,
                                    },
                                }
                            }
                        ]
                    },
                    "QueryId": "",
                }
            ],
            "cancelQueries": [],
            "modelId": model_id,
        }

        q_headers = dict(
            base_headers,
            ActivityId=str(uuid.uuid4()),
            RequestId=str(uuid.uuid4()),
            **{"Content-Type": "application/json;charset=UTF-8"},
        )
        q_req = urllib.request.Request(
            f"{apim_base}/public/reports/querydata?synchronous=true",
            data=json.dumps(payload).encode("utf-8"),
            headers=q_headers,
            method="POST",
        )
        q_res = json.loads(read_url_bytes(q_req, timeout=45).decode("utf-8"))
        ds = q_res["results"][0]["result"]["data"]["dsr"]["DS"][0]
        rows = decode_pbi_dsr_rows(ds)

        links = []
        for cat, sub1, yr, url in rows:
            if not url or not isinstance(url, str):
                continue
            url_clean = url.strip()
            path_lower = urllib.parse.urlsplit(url_clean).path.lower()
            if path_lower.endswith(DOWNLOADABLE_EXTS):
                links.append(url_clean)

        deduped = list(dict.fromkeys(links))
        print(f"  Found {len(deduped)} statewide/school-level dataset file(s) in GaDOE Georgia Insights.")
        return deduped
    except Exception as e:
        print(f"  Error querying GaDOE Georgia Insights catalog: {e}")
        return []


def categorize_filename(filename):
    fn = urllib.parse.unquote(filename).upper()
    # Prefix-anchored so e.g. "...Enrolled_in_College..._Redacted.xlsx" does not
    # false-match 'ACT' inside 'REDACTED' and get filed under act_scores.
    if fn.startswith("ACT"):
        return "act_scores"
    elif fn.startswith("SAT"):
        return "sat_scores"
    elif fn.startswith("C11") or fn.startswith("C12") or "POSTSECONDARY" in fn:
        return "postsecondary_outcomes"
    elif "CCRPI" in fn or "CLIMATE STAR" in fn:
        return "ccrpi"
    elif "SCHOOLGRADES" in fn:
        return "school_grades"
    elif "AP_" in fn or "ADVANCED" in fn:
        return "ap_scores"
    elif "ATTENDANCE" in fn:
        return "attendance"
    elif "CERTIFIED_PERSONNEL" in fn:
        return "certified_personnel"
    elif "FREE REDUCED LUNCH" in fn or "(FRL)" in fn or "DIRECT" in fn or "CERTIFICATION" in fn:
        return "direct_cert"
    elif "DROPOUT" in fn:
        return "dropout_rates"
    elif "EDUCATOR" in fn or "INEXPERIENCED" in fn or "OUT_OF_FIELD" in fn:
        return "educator_qualifications"
    elif "FESR" in fn or "PPE" in fn:
        return "financial_efficiency"
    elif "EOC" in fn:
        return "milestones_eoc"
    elif "EOG" in fn:
        return "milestones_eog"
    elif "CRCT" in fn:
        return "crct"
    elif "LEXILE" in fn:
        return "lexile_scores"
    elif "MOBILITY" in fn or "CHURN" in fn:
        return "mobility"
    elif "GRADUATION" in fn:
        return "graduation_rate"
    elif "EGWA" in fn:
        return "egwa"
    elif "ELL" in fn or "EL_EXIT" in fn or "WIDA" in fn:
        return "ell"
    elif "ENROLLMENT" in fn:
        return "enrollment"
    elif "GAA" in fn:
        return "gaa"
    elif "GHSWT" in fn:
        return "ghswt"
    elif "GHSGT" in fn:
        return "ghsgt"
    elif "HOPE" in fn:
        return "hope_scholarship"
    elif "HS_COMPLETER" in fn or "HIGHSCHOOL_COMPLETERS" in fn:
        return "hs_completers"
    elif "RETAINED" in fn:
        return "retention"
    elif "REVENUES" in fn and "EXPENDITURES" in fn:
        return "revenue_expenditures"
    elif "SALARIES" in fn:
        return "salaries_benefits"
    else:
        return "general"


def normalize_url(url):
    """Percent-encode raw spaces/unsafe characters in the path while leaving
    already-escaped sequences (%20, etc.) untouched."""
    parsed = urllib.parse.urlsplit(url)
    unquoted_path = urllib.parse.unquote(parsed.path)
    safe_path = urllib.parse.quote(unquoted_path, safe="/:@")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, safe_path, parsed.query, parsed.fragment))


def clean_local_filename(url):
    raw_name = os.path.basename(urllib.parse.unquote(urllib.parse.urlparse(url).path))
    if not raw_name:
        return f"dataset_{hashlib.md5(url.encode()).hexdigest()[:8]}.csv"
    return raw_name


def detect_source(url):
    host = urllib.parse.urlsplit(url).netloc.lower()
    if "gadoe" in host or "windows.net" in host:
        return "gadoe_georgia_insights"
    if "gosa.ga.gov" in host or "goews.georgia.gov" in host or "gosa.georgia.gov" in host:
        return "goews_repository"
    return "other"


def download_file(url, category):
    norm_url = normalize_url(url)
    cat_dir = os.path.join(DATA_DIR, category)
    os.makedirs(cat_dir, exist_ok=True)
    filename = clean_local_filename(norm_url)
    filepath = os.path.join(cat_dir, filename)
    req = urllib.request.Request(norm_url, headers=HEADERS)

    print(f"  Downloading: {norm_url} -> {category}/{filename}")
    try:
        with urllib.request.urlopen(req, timeout=90) as response, open(filepath, "wb") as out_file:
            content = response.read()
            out_file.write(content)
            md5_hash = hashlib.md5(content).hexdigest()
            return {
                "filename": filename,
                "filepath": filepath,
                "relative_path": f"{category}/{filename}",
                "size_bytes": len(content),
                "md5": md5_hash,
                "url": url,
                "source": detect_source(url),
                "downloaded_at": datetime.now().isoformat(),
            }
    except Exception as e:
        print(f"  Failed downloading {norm_url}: {e}")
        return None


YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
FY_YEAR_RE = re.compile(r"FY(\d{2})(?!\d)", re.IGNORECASE)
SPAN_YEAR_RE = re.compile(r"(20\d{2})\s*[-_]\s*(\d{2}|\d{4})")


def extract_year(filename):
    """Best-effort academic end year or data year token from a filename.
    For academic year spans like '2024-25' or '2025-2026', returns the spring/end
    fiscal year (2025, 2026) so GOEWS '2024-25' and GaDOE 'Fiscal Year2025' /
    'Spring 2025' align to the same year integer."""
    fn = urllib.parse.unquote(filename)
    span = SPAN_YEAR_RE.search(fn)
    if span:
        start_yr = int(span.group(1))
        end_part = span.group(2)
        end_yr = int(end_part) if len(end_part) == 4 else (start_yr // 100) * 100 + int(end_part)
        if 0 <= (end_yr - start_yr) <= 1:
            return end_yr
    years = [int(m.group(0)) for m in YEAR_RE.finditer(fn)]
    if years:
        return min(years)
    fy_years = [2000 + int(m.group(1)) for m in FY_YEAR_RE.finditer(fn)]
    return min(fy_years) if fy_years else None


def prune_superseded_legacy_blocks(manifest, active_urls):
    """Removes legacy Drupal paths (goews.georgia.gov/sites/... or gosa.georgia.gov/sites/...)
    from manifest['blocked'] when they are no longer linked on download.gosa.ga.gov
    or have been superseded by direct download.gosa.ga.gov files."""
    active_set = set(active_urls)
    tracked_names = {
        urllib.parse.unquote(info.get("filename", "")).lower()
        for info in manifest["files"].values()
    }
    to_remove = []
    for url, info in manifest.get("blocked", {}).items():
        host = urllib.parse.urlsplit(url).netloc.lower()
        fname = urllib.parse.unquote(info.get("filename", "")).lower()
        is_legacy_drupal = "/sites/" in url and host in ("goews.georgia.gov", "gosa.georgia.gov")
        if is_legacy_drupal and (url not in active_set or fname in tracked_names):
            to_remove.append(url)
    for url in to_remove:
        manifest["blocked"].pop(url, None)
    if to_remove:
        print(f"Pruned {len(to_remove)} superseded legacy Drupal URL(s) from blocked list.")


def build_coverage_report(manifest):
    by_category = {}
    sources_by_category = {}
    for url, file_info in manifest["files"].items():
        category = file_info["relative_path"].split("/")[0]
        year = extract_year(file_info["filename"])
        src = file_info.get("source") or detect_source(file_info.get("url", url))
        sources_by_category.setdefault(category, set()).add(src)
        if year:
            by_category.setdefault(category, set()).add(year)

    blocked_years_by_category = {}
    for info in manifest["blocked"].values():
        category = info.get("category")
        year = extract_year(info.get("filename", ""))
        if category and year:
            blocked_years_by_category.setdefault(category, set()).add(year)

    coverage = {}
    for category, years in sorted(by_category.items()):
        years_present = sorted(years)
        blocked_years = sorted(blocked_years_by_category.get(category, set()))
        full_range = range(years_present[0], years_present[-1] + 1)
        missing = [y for y in full_range if y not in years]
        coverage[category] = {
            "years_present": years_present,
            "missing_years_in_range": missing,
            "unreachable_years_blocked_by_source": blocked_years,
            "sources": sorted(sources_by_category.get(category, set())),
        }
    return coverage


def check_for_updates(only_new=False, filter_years=None, filter_categories=None):
    ensure_dirs()
    manifest = load_manifest()

    goews_repo_links = fetch_html_links(GOEWS_REPO_URL, "GOEWS Downloadable Data Repository")
    goews_portal_links = fetch_html_links(GOEWS_PORTAL_URL, "GOEWS Downloadable Data Page")
    gadoe_links = fetch_gadoe_insights_links()

    # Prefer direct download.gosa.ga.gov links over legacy goews.georgia.gov/sites/ links
    goews_repo_filenames = {clean_local_filename(u).lower() for u in goews_repo_links}
    supplemental_portal_links = [
        u for u in goews_portal_links
        if not ("/sites/" in u and clean_local_filename(u).lower() in goews_repo_filenames)
    ]

    all_links = list(dict.fromkeys(goews_repo_links + supplemental_portal_links + gadoe_links))
    prune_superseded_legacy_blocks(manifest, goews_repo_links + gadoe_links)

    print(
        f"Total deduplicated dataset links across GOEWS + GaDOE Georgia Insights: {len(all_links)} "
        f"(GOEWS repo: {len(goews_repo_links)}, GaDOE Insights: {len(gadoe_links)})"
    )

    new_files = []
    refetched_files = []
    updated_files = []
    unchanged_count = 0
    skipped_filtered = 0
    skipped_blocked = 0
    still_blocked = []

    now = datetime.now()

    for url in all_links:
        filename = clean_local_filename(url)
        category = categorize_filename(filename)
        year = extract_year(filename)

        if filter_categories and category not in filter_categories:
            if url in manifest["files"]:
                unchanged_count += 1
            else:
                skipped_filtered += 1
            continue

        if filter_years and (year not in filter_years):
            if url in manifest["files"]:
                unchanged_count += 1
            else:
                skipped_filtered += 1
            continue

        was_known_url = url in manifest["files"]
        file_info = manifest["files"].get(url)
        if file_info:
            file_info.setdefault("source", detect_source(url))
            filepath = os.path.join(DATA_DIR, file_info["relative_path"])
            if os.path.exists(filepath) or only_new:
                unchanged_count += 1
                continue

        blocked_info = manifest["blocked"].get(url)
        if blocked_info:
            last_attempt = datetime.fromisoformat(blocked_info["last_attempt"])
            if (now - last_attempt).days < RETRY_COOLDOWN_DAYS:
                skipped_blocked += 1
                still_blocked.append(blocked_info)
                continue

        result = download_file(url, category)
        if result:
            manifest["files"][url] = result
            manifest["blocked"].pop(url, None)
            if was_known_url:
                refetched_files.append(result)
            else:
                new_files.append(result)
        else:
            attempts = blocked_info["attempts"] + 1 if blocked_info else 1
            blocked_entry = {
                "url": url,
                "filename": filename,
                "category": category,
                "source": detect_source(url),
                "first_failed": blocked_info["first_failed"] if blocked_info else now.isoformat(),
                "last_attempt": now.isoformat(),
                "attempts": attempts,
            }
            manifest["blocked"][url] = blocked_entry
            still_blocked.append(blocked_entry)

    coverage = build_coverage_report(manifest)
    now_iso = now.isoformat()
    manifest["last_checked"] = now_iso
    manifest["sources"] = {
        "goews_repository": GOEWS_REPO_URL,
        "goews_portal": GOEWS_PORTAL_URL,
        "gadoe_georgia_insights": GADOE_INSIGHTS_DOWNLOADS_URL,
    }
    save_manifest(manifest)

    source_counts = {}
    for url, info in manifest["files"].items():
        src = info.get("source") or detect_source(url)
        source_counts[src] = source_counts.get(src, 0) + 1

    report = {
        "timestamp": now_iso,
        "sources": manifest["sources"],
        "tracked_by_source": source_counts,
        "total_tracked_files": len(manifest["files"]),
        "new_files_count": len(new_files),
        "refetched_files_count": len(refetched_files),
        "updated_files_count": len(updated_files),
        "unchanged_files_count": unchanged_count,
        "skipped_filtered_this_run": skipped_filtered,
        "blocked_files_count": len(manifest["blocked"]),
        "skipped_blocked_this_run": skipped_blocked,
        "new_files": new_files,
        "refetched_files": refetched_files,
        "updated_files": updated_files,
        "blocked_files": sorted(still_blocked, key=lambda b: (b["category"], b["filename"])),
        "coverage_by_category": coverage,
    }

    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print("\n=== Georgia School Data Update Summary ===")
    print(f"Last Checked: {now_iso}")
    print(f"Total Tracked Files: {len(manifest['files'])} ({source_counts})")
    print(f"New Files Ingested: {len(new_files)}")
    print(f"Re-fetched (known URL, missing local copy): {len(refetched_files)}")
    print(f"Blocked/Unreachable Files: {len(manifest['blocked'])} ({skipped_blocked} skipped under cooldown)")
    print("\nCoverage by category:")
    for category, info in sorted(coverage.items()):
        gap_note = f", missing {info['missing_years_in_range']}" if info["missing_years_in_range"] else ""
        blocked_note = (
            f", {len(info['unreachable_years_blocked_by_source'])} yr(s) blocked at source"
            if info["unreachable_years_blocked_by_source"]
            else ""
        )
        srcs = "+".join(info.get("sources", []))
        print(f"  {category} [{srcs}]: {info['years_present'][0]} to {info['years_present'][-1]}{gap_note}{blocked_note}")
    print(f"\nReport saved to: {REPORT_FILE}\n")
    return report


def parse_args():
    p = argparse.ArgumentParser(description="Check GOEWS and GaDOE Georgia Insights for new school datasets.")
    p.add_argument(
        "--only-new",
        action="store_true",
        help="Only download URLs not yet recorded in manifest.json (skip re-downloading gitignored historical files).",
    )
    p.add_argument(
        "--years",
        type=str,
        default="",
        help="Comma-separated end years to download/refetch (e.g. 2022,2023,2024,2025,2026,2027).",
    )
    p.add_argument(
        "--categories",
        type=str,
        default="",
        help="Comma-separated categories to download/refetch (e.g. milestones_eoc,milestones_eog,attendance,enrollment).",
    )
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    yr_set = {int(x.strip()) for x in args.years.split(",") if x.strip()} if args.years else None
    cat_set = {x.strip() for x in args.categories.split(",") if x.strip()} if args.categories else None
    check_for_updates(only_new=args.only_new, filter_years=yr_set, filter_categories=cat_set)
