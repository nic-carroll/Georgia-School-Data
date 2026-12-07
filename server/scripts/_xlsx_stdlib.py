#!/usr/bin/env python3
"""
Minimal OpenXML (.xlsx) worksheet reader using only the Python standard library.
Handles sharedStrings, inlineStr, numeric values, and sparse column coordinates
(e.g. omitted blank cells via cell reference attributes like 'C14').
"""

import re
import xml.etree.ElementTree as ET
import zipfile

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"x": NS_MAIN}
CELL_REF_RE = re.compile(r"^([A-Z]+)")


def _col_index(cell_ref):
    match = CELL_REF_RE.match(cell_ref or "")
    if not match:
        return None
    idx = 0
    for ch in match.group(1):
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def list_xlsx_sheets(filepath):
    with zipfile.ZipFile(filepath, "r") as zf:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rid_to_target = {}
        for rel in rels:
            rid = rel.attrib.get("Id")
            target = rel.attrib.get("Target", "")
            if rid and target:
                if not target.startswith("xl/"):
                    target = "xl/" + target.lstrip("/")
                rid_to_target[rid] = target

        sheets = []
        for sheet_el in wb.findall(".//x:sheet", NS):
            name = sheet_el.attrib.get("name", "")
            rid = sheet_el.attrib.get(f"{{{NS_REL}}}id", "")
            target = rid_to_target.get(rid)
            if target:
                sheets.append((name, target))
        return sheets


def iter_xlsx_rows(filepath, sheet_name):
    """Yields each row in `sheet_name` as a list of string values aligned by column."""
    with zipfile.ZipFile(filepath, "r") as zf:
        shared_strings = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall(".//x:si", NS):
                shared_strings.append("".join(t.text or "" for t in si.findall(".//x:t", NS)))

        target_path = None
        for name, target in list_xlsx_sheets(filepath):
            if name == sheet_name:
                target_path = target
                break
        if not target_path or target_path not in zf.namelist():
            raise KeyError(f"Worksheet '{sheet_name}' not found in {filepath}")

        ws_root = ET.fromstring(zf.read(target_path))
        for row_el in ws_root.findall(".//x:sheetData/x:row", NS):
            cells = {}
            max_col = -1
            seq_col = 0
            for c_el in row_el.findall("x:c", NS):
                col = _col_index(c_el.attrib.get("r"))
                if col is None:
                    col = seq_col
                seq_col = col + 1
                if col > max_col:
                    max_col = col

                c_type = c_el.attrib.get("t", "")
                v_el = c_el.find("x:v", NS)
                if c_type == "s" and v_el is not None and v_el.text is not None:
                    val = shared_strings[int(v_el.text)]
                elif c_type == "inlineStr":
                    is_el = c_el.find("x:is", NS)
                    val = "".join(t.text or "" for t in is_el.findall(".//x:t", NS)) if is_el is not None else ""
                elif v_el is not None and v_el.text is not None:
                    val = v_el.text
                else:
                    val = ""
                cells[col] = val.strip()

            if max_col >= 0:
                yield [cells.get(i, "") for i in range(max_col + 1)]


def iter_xlsx_dicts(filepath, sheet_name, header_row_index=0):
    """Yields dicts keyed by normalized single-line column headers."""
    rows_iter = iter_xlsx_rows(filepath, sheet_name)
    headers = None
    for idx, row in enumerate(rows_iter):
        if idx < header_row_index:
            continue
        if idx == header_row_index:
            headers = [" ".join(h.split()) for h in row]
            continue
        if not headers:
            continue
        rec = {}
        for col_idx, key in enumerate(headers):
            if not key:
                continue
            rec[key] = row[col_idx] if col_idx < len(row) else ""
        yield rec
