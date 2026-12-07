# CLAUDE.md: Institutional Memory for Georgia School Data Analytics Workspace

## Essential Commands
```bash
# Frontend dashboard (static HTML served via Python; no Vite build needed for current index.html)
python3 -m http.server 5173 --directory client       # -> http://localhost:5173

# Backend Express API (districts/schools/multiyear/regression endpoints)
cd server && node src/index.js                        # -> http://localhost:5000

# Check both official Georgia portals for new or updated dataset files:
#   1. GOEWS Downloadable Data Repository (https://download.gosa.ga.gov/ + goews.georgia.gov)
#   2. GaDOE Georgia Insights Data Downloads (https://georgiainsights.gadoe.org/data-downloads/
#      via its public PowerBI catalog + stgadoegidatadownloads.blob.core.windows.net)
python3 server/scripts/check_gosa_updates.py          # Updates manifest.json & latest_update_report.json

# Re-parse GOEWS + GaDOE source files into 100% real JSON directory databases
python3 server/scripts/build_comprehensive_gosa_db.py # -> server/data/gosa/georgia_comprehensive_db.json
python3 server/scripts/extract_georgia_schools.py     # -> server/data/gosa/georgia_schools_master.json
python3 server/scripts/parse_gosa_multiyear.py        # -> server/data/gosa/gosa_multiyear_database.json

# Re-bundle all Georgia districts & schools into client-side JS (100% real fields only)
python3 server/scripts/bundle_client_data.py          # -> client/georgia_master_data.js

# Regression analysis (OLS: real % Econ. Disadvantaged from GOEWS/GaDOE Attendance ->
# real Milestones % Met+Exceeded), per Test Type x Content Area x school year x
# Grade (EOG only; EOC is "ALL" only), across every real GA school with both
# figures on record across the 5 most recent school years (2021-22 through 2025-26).
python3 server/scripts/regression_analysis.py
# -> server/data/gosa/regression/<TestType>_<content-area-slug>_<year>_<grade>.json (gitignored)
# -> client/data/regression/ (same files, copied for the browser to fetch on demand, ~16MB)

# Build the Milestones (EOC/EOG) drilldown data behind index.html and slides.html.
# Merges GOEWS Milestones CSVs (through 2024-25) with GaDOE Georgia Insights
# 2025-26 EOC & EOG Milestones CSVs (including the Dec 4, 2026 2025-26 ELA release
# and new Grade 10 Literature and Composition II EOC).
python3 server/scripts/build_milestones_dashboard_data.py
# -> server/data/gosa/milestones_dashboard/<district>__<TestType>_<year>.json (~448MB, gitignored, scoped to 2021-22..2025-26)
# -> client/data/milestones/ (same files, copied for the browser to fetch on demand)
# -> both dirs also get _meta.json (years, contentAreasByYear, grades, subgroups, comparabilityNotes)

# Real per-school enrollment totals + ethnicity/gender % for schoolprofile.html and slides.html:
# 4-year Fall series (2023-24 & 2024-25 from GOEWS Enrollment CSVs; 2025-26 FTE 2026-1 &
# Fall 2026-27 FTE 2027-1 from GaDOE Georgia Insights October FTE .xlsx workbooks via _xlsx_stdlib.py).
python3 server/scripts/build_school_profile_enrollment.py
# -> server/data/gosa/enrollment_profile/enrollment_profile.json (gitignored)
# -> client/data/enrollment/enrollment_profile.json (same file, copied for the browser to fetch on demand)

# Georgia Insights Data Downloads (all 3 tabs: State/System/School, Individual System,
# Individual School, plus GOEWS Archive) & Data Elements Dictionary (Definitions, Collections,
# Valid Values, Tags) for catalog.html + Whole Child survey links for schoolprofile.html:
python3 server/scripts/build_georgia_insights_catalog.py
# -> client/data/catalog/data_downloads.json & client/data/catalog/data_elements.json
# -> server/data/gosa/catalog/whole_child_survey_links.json (gitignored intermediate)

# 3-year CCRPI Scoring by Component, School Climate Star Ratings, 4-Year Cohort & On-Time
# Graduation Rates (2022-23..2024-25), and Whole Child Survey workbook links for schoolprofile.html & slides.html:
python3 server/scripts/build_school_profile_accountability.py
# -> server/data/gosa/accountability_profile/accountability_profile.json (gitignored)
# -> client/data/accountability/accountability_profile.json (fetched on demand)
```

## Architecture Quirks: Read This First
- **Dual official Georgia data portals (updated 2026-12-07)**: Georgia split its downloadable K-12 datasets across two official sites:
  1. **GOEWS (Governor's Office of Education and Workforce Strategy, formerly GOSA)**: Direct static file index at `https://download.gosa.ga.gov/` (primary) and `https://goews.georgia.gov/dashboards-data-report-card/downloadable-data` (supplemental). Hosts historical through `2024-25` CSVs (plus `2025-26` Direct Certification).
  2. **GaDOE Georgia Insights (`https://georgiainsights.gadoe.org/data-downloads/` and `https://georgiainsights.gadoe.org/data-elements/`)**: Backed by public PowerBI Publish-to-Web models (`Data Download List` across 3 tabs: `State/System/School Files`, `Individual System Files`, and `Individual School Files`; plus `Definitions`, `Data Collection`, `Valid Values`, and `Tags` for Data Elements) pointing to public Azure Blob Storage (`https://stgadoegidatadownloads.blob.core.windows.net/datadownloads/`). Hosts `2025-26` Georgia Milestones EOC & EOG CSVs, `2025-26` Attendance Dashboard CSVs, `2025-26` + Fall `2026-27` October FTE Enrollment `.xlsx` files, `2023..2025` CCRPI / Climate Star / Graduation Rate workbooks, and `2024..2026` Individual System & Individual School Whole Child survey workbooks.
- **The site is five static, single-file HTML pages, not an SPA**: `client/index.html` (the drilldown dashboard), `client/regression.html` (demographic/achievement regression modeling), `client/schoolprofile.html` (single-school profile: 4-year Fall enrollment, 3-year CCRPI components, Climate Star Ratings, cohort & on-time graduation rates, direct Whole Child survey workbooks, 3-year Milestones trend, peer comparison), `client/slides.html` (Slide Deck Builder), and `client/catalog.html` (searchable directory of all 3 Georgia Insights Data Downloads tabs, GOEWS archive, and the official GaDOE Data Elements Dictionary), linked by a shared `.page-nav` tab bar in each file's `<header>`. None is a Vite/React SPA despite the React dependencies in `client/package.json`; all five are served as plain static HTML via `python3 -m http.server`. `.page-nav`'s link list is duplicated across all 5 files (same pattern as `switchTheme()`); adding, removing, or reordering a tab means editing all 5.
- **`client/slides.html` (Slide Deck Builder) lets a user assemble a branded presentation deck out of frozen snapshots of the other pages' real data** (including `Demographics`, `Accountability & Climate`, `Score Trend`, and `Peer Comparison`), present it full-screen in the browser (`Element.requestFullscreen()`), or export a real, editable `.pptx`. It duplicates each of the other pages' selection funnels internally (`dd*`/`reg*`/`prof*`-prefixed ids and globals) rather than importing shared code, per this repo's no-shared-JS-module convention, so a UX or bug fix in `index.html` must also be applied manually to `slides.html`. Each slide is a **frozen snapshot** (`{id, type, data}`, deep-cloned at "Add to Deck" time) so a saved deck keeps rendering identically even after pipeline scripts regenerate the underlying JSONs (for example, `resolveProfileDemoYears(byYear)` preserves 3-year frozen keys on older saved slides while rendering the new 4-year series on fresh slides). Decks persist in `localStorage` (`slideDeckBuilder.decks.v1`), with JSON export/import for portability.
- **`client/vendor/pptxgen.bundle.js` is a manually-downloaded, vendored copy of pptxgenjs 3.12.0's browser UMD bundle** (from `unpkg.com/pptxgenjs@3.12.0/dist/pptxgen.bundle.js`, ~478KB), loaded via a plain `<script>` tag in `slides.html`, exposing the global `PptxGenJS`. This is the **only** third-party JS dependency anywhere in `client/`. Most slide types export as native, editable PowerPoint text/table shapes; the regression scatter chart and grouped-bar score trend chart are rasterized client-side (SVG -> `<canvas>` -> PNG) from the same SVG builders the live preview uses, and embedded via `slide.addImage()`.
- **The Third-Party Application Registry moved out of this repo (2026-08-30)** to its own Georgia Southern work repository (`gs-thirdparty-registry/`). The `[2026-08-26]` email-leak ledger entry below is kept because its lesson (validate on the value, not the column) applies to any source this repo ever ingests.
- **`georgia_comprehensive_db.json`, `georgia_schools_master.json`, `gosa_multiyear_database.json`, and `client/georgia_master_data.js` now contain 100% real data only (fixed 2026-12-07).** All legacy `random.uniform()` synthetic fields were completely removed from `build_comprehensive_gosa_db.py`, `extract_georgia_schools.py`, `parse_gosa_multiyear.py`, `bundle_client_data.py`, and `server/src/services/*.js`, and the obsolete fake `server/data/gosa/regression_results.json` was deleted. Every school record in `georgia_master_data.js` carries only real official fields (`code`, `name`, `districtCode`, `districtName`, `grades`, `studentCount`, `ecoDisadvPct`, `attendanceRate`) merged across GOEWS 2024-25 Attendance, GaDOE 2025-26 Attendance, and GaDOE 2025-26 & Fall 2026-27 October FTE Enrollment.
- **School dropdown values MUST use `school.code` (never `school.name`)**: Multiple Georgia districts share identical school names (for example, `Lakeside High School` in Columbia County vs. DeKalb County, `Central High School`, `Westside High School`). Both `index.html` and `slides.html` use `s.code` (`<districtCode>-<instnNumber>`) as `<option value>` and scope lookup to the selected district's schools first.
- **`schoolprofile.html`'s enrollment/ethnicity/gender and accountability/climate/graduation data are 100% real**:
  - Enrollment (`client/data/enrollment/enrollment_profile.json`, built by `build_school_profile_enrollment.py`) covers 4 Fall snapshots (`2023-24`, `2024-25`, `2025-26`, and Fall `2026-27`).
  - Accountability (`client/data/accountability/accountability_profile.json`, built by `build_school_profile_accountability.py`) covers 3 school years (`2022-23`, `2023-24`, `2024-25`) of CCRPI Component Scores (preserving separate `E`/`M`/`H` Grade Clusters on multi-band schools rather than fabricating combined averages), School Climate Star Ratings, 4-Year Adjusted Cohort Graduation Rates, Senate Bill 431 On-Time Graduation Rates, and direct download links to each school's and district's `2024..2026` Georgia School Climate Survey and Georgia Student Health Survey workbooks from Tabs 2 & 3 of Georgia Insights.
- **`schoolprofile.html`'s 3-year test-score chart and peer comparison reuse `client/data/regression/<TestType>_<content-area-slug>_<year>_<grade>.json` directly.** Course names that changed assessments (e.g., `Algebra I` -> `Algebra: Concepts and Connections` in `2023-24`, or the new Grade 10 `Literature and Composition II` EOC in `2025-26`) remain distinct series, while identical courses with slightly different GaDOE vs. GOEWS labels (`United States History` -> `US History`, `HS Physical Science` -> `Physical Science`) are normalized in `build_milestones_dashboard_data.py` and `regression_analysis.py`. In `2025-26`, GaDOE aligned Grades 3-8 `English Language Arts` and `American Literature and Composition` to Georgia's new K-12 ELA standards and launched `Literature and Composition II`; `_meta.json` includes `comparabilityNotes` surfaced by `index.html`, `regression.html`, and `schoolprofile.html`.
- **Suppression rules differ between GOEWS (`TFS`) and GaDOE Georgia Insights (`--`, `noCounts: true`)**:
  - GOEWS Milestones CSVs publish both student counts (`l1..l4`) and percentages (`l1p..l4p`), masking small cells individually as `"TFS"`.
  - GaDOE Georgia Insights `2025-26` Milestones CSVs publish `NUMBER OF TESTS` (`n`) and `% BEGINNING/DEVELOPING/PROFICIENT/DISTINGUISHED` (`l1p..l4p`) without per-level count columns, masking all four percentages as `'--'` whenever `n <= 14` and reporting all four when `n >= 15`. Those records carry `noCounts: true` in `client/data/milestones/*.json` so `index.html` and `slides.html` render `~estimated students` (`Math.round((pct / 100) * n)`) when `n >= 15` and `Suppressed` / `too few to report` when `n < 15`, without falsely labeling reported rows as suppressed.
- **No dropdown on `index.html` or `schoolprofile.html` offers a combination the current selection has zero real data for**: derived at runtime from `data/milestones/` chunk keys (`ensureChunkLoaded()` / `parseChunkCoverage()` in `index.html`; `loadSchoolCoverage()` in `schoolprofile.html`).
- **`regression.html`'s "Highlight My District" control (7) is additive/visual-only, distinct from the "County/District" hard-filter dropdown (6).**
- **`georgia_master_data.js`** is loaded via `<script>` and sets `window.GEORGIA_GOSA_MASTER`. The frontend works completely offline/statically without the Express server.
- **Python scripts are the real data pipeline**, using Python stdlib only (including `_xlsx_stdlib.py` for `.xlsx` files).
- **Brand theming uses `data-brand` attribute on `<html>`**, with tokens `--brand-primary/secondary/accent/bg/surface/text-primary/text-secondary/border/font` defined under `:root[data-brand="columbia-county"]` and `:root[data-brand="georgia-southern"]`.
- **Milestones & Regression data are scoped to the 5 most recent school years (`2021-22` -> `2025-26`)** (`KEEP_YEARS` in `build_milestones_dashboard_data.py` and `regression_analysis.py`) so `client/data/milestones/` (~448 MB) stays comfortably within GitHub Pages' 1 GB published-site limit.
- **Live demo**: Served via GitHub Pages at `https://nic-carroll.github.io/Georgia-School-Data/client/`. After pushing to `main`, trigger a Pages rebuild via `POST /repos/nic-carroll/Georgia-School-Data/pages/builds` and poll `GET .../pages/builds/latest` until `status: "built"`.

## Do Not Refactor
- `client/*.html`: Do not split into React components. Keep single-file, zero-build static HTML pages.
- `server/scripts/*.py`: Use Python stdlib only. Do not add pip dependencies (`pandas`, `requests`, `openpyxl`, etc.).
- `client/georgia_master_data.js`: Auto-generated by `bundle_client_data.py`. Never hand-edit.
- `server/data/gosa/*.json`, `client/data/milestones/*.json`, `client/data/regression/*.json`, `client/data/enrollment/*.json`: Auto-generated outputs. Never hand-edit.
- `client/vendor/pptxgen.bundle.js`: Manually vendored UMD bundle; do not move into npm/Vite.

## Security & Compliance Constraints
- **K-12 student data**: All GOEWS and GaDOE datasets are publicly available aggregate data (no PII). Never back-compute suppressed small-n cells.
- **No hardcoded secrets**: Any future API keys must go in `.env` files, never in source.
- **Scraper ethics**: `check_gosa_updates.py` uses a standard User-Agent and respectful timeouts. Do not parallelize scraping.

## Recurring Mistakes Ledger
<!-- Add entries here as errors recur. Format: [DATE] WHAT WENT WRONG -> FIX -->
- **Overwriting large HTML files entirely** instead of making targeted edits. Use `replace_file_content` with exact line ranges, never `write_to_file` with `Overwrite: true` on `client/*.html`.
- **Assuming Vite/React is active.** `client/package.json` has React deps, but the live app is static HTML served via `python3 -m http.server`.
- **Generating fake school data** when real data exists. Never use `random.uniform()` or synthetic fallback formulas anywhere in scripts or services.
- **Using `school.name` as `<option value>` or global lookup key.** Multiple Georgia districts have schools with identical names (`Lakeside High School`, `Central High School`, etc.). Always key school `<option value>` and lookups on `school.code` (`<districtCode>-<instnNumber>`).
- **[2026-07-28] Bare substring matching in `categorize_filename()`** miscategorized postsecondary-outcomes files into `act_scores/` because `'ACT' in filename.upper()` matched inside `"...Redacted.xlsx"`. Anchor short tokens (`ACT`, `SAT`) with `startswith` or word boundaries.
- **[2026-07-29 -> RESOLVED 2026-12-07] `build_comprehensive_gosa_db.py` previously fabricated per-school demographic/outcome data with `random.uniform()`.** Fixed on 2026-12-07: `build_comprehensive_gosa_db.py`, `extract_georgia_schools.py`, `parse_gosa_multiyear.py`, and `bundle_client_data.py` now emit 100% real GOEWS/GaDOE fields only, and `regression_results.json` was deleted.
- **[2026-08-26] Validate sensitive data on output values, not input column names.** Any privacy guard (emails, phone numbers, names) should scan serialized output rather than trusting source sheet column headers.
- **[2026-08-26] Never track `.claude/settings.json` in git**, as machine-local command allowlists can accumulate credentials from unrelated projects.
- **[2026-12-07] Querying PowerBI `wabi-*-redirect.analysis.windows.net` directly returns HTTP 403.** Transform `-redirect.analysis.windows.net` to `-api.analysis.windows.net` (matching PowerBI's `getAPIMUrl()`), include `X-PowerBI-ResourceKey`, `ActivityId`, and `RequestId` headers, and check for gzip magic bytes (`\x1f\x8b`) before UTF-8 decoding.

## Engineering Principles
1. **Readability over cleverness.** This tool is for school district leaders. Clear comments explaining "why" beat clever abstractions.
2. **Audit trail for data.** Every Python script prints what it parsed, how many records, and where it wrote output.
3. **Offline-first client.** All four pages must work via static file serving without a running Express server.
4. **One feature at a time.** Keep UI focused and free of filler copy.
5. **Match existing patterns.** Reuse `--brand-*` tokens and existing component classes. Never use em dashes or en dashes in UI copy or documentation.

## Choosing Chart Types for Georgia School Data
- **Two continuous variables** (% Econ. Disadvantaged vs. % Met+Exceeded) -> scatter plot + regression line (`regression.html`).
- **A metric across school years with comparison scopes** (`schoolprofile.html`'s 3-year Milestones trend) -> grouped bar chart (school vs. district same-level average vs. statewide same-level average).
- **Categorical enrollment & demographic breakdowns across years** (`schoolprofile.html`'s 4-year enrollment card) -> structured comparison table with exact totals and `~estimated count (official %)`.
- **Many entities compared at once** (districts, peer schools, drilldown levels) -> accessible comparison/data tables (`tabindex="0" role="region"` scroll containers).
- School-level color coding (Elementary/Middle/High) always uses `--level-elementary`, `--level-middle`, and `--level-high` regardless of brand theme.

## Data Pipeline Topology
```
GOEWS Repository (download.gosa.ga.gov + goews.georgia.gov)
  + GaDOE Georgia Insights (georgiainsights.gadoe.org PowerBI catalog -> Azure Blob CSV/XLSX)
    │ check_gosa_updates.py (stdlib scraper + PowerBI querydata -> tracks manifest.json + latest_update_report.json)
    ▼
server/data/gosa/<category>/*.{csv,xlsx}  (531+ tracked official files, gitignored/local-only)
    │
    ├─ extract_georgia_schools.py ─┐
    ├─ build_comprehensive_gosa_db.py (100% real Attendance + FTE Enrollment directory)
    ├─ parse_gosa_multiyear.py ────┘
    │       ▼
    │  server/data/gosa/*.json (compiled directory databases, git-tracked)
    │       │ bundle_client_data.py
    │       ▼
    │  client/georgia_master_data.js (window.GEORGIA_GOSA_MASTER)
    │       ▼
    │  client/index.html, regression.html, schoolprofile.html, slides.html
    │
    ├─ build_milestones_dashboard_data.py (GOEWS 2021-22..2024-25 + GaDOE 2025-26 EOC/EOG)
    │       ▼
    │  client/data/milestones/*.json + _meta.json (2,175 chunks, fetched on demand)
    │
    ├─ regression_analysis.py (OLS: real Attendance ED% -> real Milestones % Met+Exceeded, 2021-22..2025-26)
    │       ▼
    │  client/data/regression/*.json + _meta.json (129 models, fetched on demand)
    │
    └─ build_school_profile_enrollment.py (GOEWS 2023-24..2024-25 CSVs + GaDOE 2025-26..Fall 2026-27 FTE XLSX)
            ▼
       client/data/enrollment/enrollment_profile.json (4-year Fall series, fetched on demand)
```
Run `python3 server/scripts/check_gosa_updates.py` and review `server/data/gosa/latest_update_report.json` to inspect coverage across both GOEWS and GaDOE Georgia Insights.
