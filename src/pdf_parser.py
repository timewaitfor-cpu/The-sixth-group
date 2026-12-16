"""Fixed PDF table parser for Taiwan food safety inspection reports.

Solves three high-priority parsing defects:
1. Cell internal newlines (\\n) breaking company names and addresses.
2. Merged-cell orphan rows (leading '|  |  |  | ...') via product-level forward-fill.
3. Multi-item test mismatch ('不合格 | 二硫代胺基甲酸鹽類 | 未檢出') by propagating
   merged overall-judgment cells across all sub-rows of a sample and excluding
   pass / '未檢出' sub-rows when actual failed items exist.
"""

import re
import unicodedata
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

import pdfplumber

from schema import clean_cell_text, normalize_date

BAD_RE = re.compile(
    r"(?:不合格|不符合(?:規定|標準)?|超標|違規)(?:[。.]|[（(].*[）)])?"
)
PASS_VALUES = {"合格", "符合規定", "符合標準"}
NOT_DETECTED_VALUES = {"未檢出", "陰性", "N.D.", "ND", "-"}

HEADER_PATTERNS = {
    "food": r"抽驗產品(?:名稱)?|抽驗品名|食品名稱|產品名稱|品名|檢體名稱|樣品名稱|抽驗食品|樣品品名|檢體品名",
    "item": r"檢驗項目(?:分類)?|檢測項目(?:分類)?|抽驗項目(?:分類)?",
    "result": r"檢驗結果|檢測結果|抽驗結果|檢出值|檢驗值|檢測值|檢出量|結果值|說明",
    "judge": r"判定|判定結果|結果判定|合格與否|符合規定|是否符合規定|總判定|整體判定|檢驗判定|結果|檢驗結果",
    "serial": r"序號|編號",
}


def _norm_header(v: Any) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v or "")))


def _is_sub_header_row(cells_norm: List[str]) -> bool:
    """Detect second-tier column header rows like ['','','廠商名稱','行政區','地址',...]."""
    joined = "".join(cells_norm)
    return bool(
        re.search(r"廠商名稱.*行政區.*地址", joined)
        or (cells_norm.count("廠商名稱") >= 1 and cells_norm.count("地址") >= 1)
    )


def _is_title_banner_row(cells_norm: List[str]) -> bool:
    """Detect top banner row like ['115年10月【後市場-農藥】', '', '', ...]."""
    non_empty = [c for c in cells_norm if c]
    return len(non_empty) == 1 and bool(re.search(r"\d{3,4}年", non_empty[0]))


GLUED_HEADER_PREFIXES = (
    "序號",
    "編號",
    "抽驗產品",
    "抽驗品名",
    "食品名稱",
    "產品名稱",
    "品名",
    "廠商名稱",
    "縣市別",
    "行政區",
    "地址",
    "檢驗項目分類",
    "檢驗項目",
    "小類",
    "檢驗結果",
    "說明",
)


def _split_glued_cell(raw_val: Any) -> Tuple[str, str]:
    """Split a cell where a repeated page header is glued above a data value via newline."""
    if raw_val is None:
        return "", ""
    s = unicodedata.normalize("NFKC", str(raw_val)).strip()
    if not s or "\n" not in s:
        return s, ""
    first, rest = s.split("\n", 1)
    first_clean = re.sub(r"\s+", "", first)
    if first_clean in GLUED_HEADER_PREFIXES:
        return first_clean, rest.strip()
    return s, ""


def _unmerge_glued_header_rows(table: List[List[Any]]) -> List[List[Any]]:
    """Repair cross-page PDF tables where page header rows merged with the first data row.

    Example:
      r0: ['序號\\n8', '抽驗產品\\n敏豆', '抽驗業者', None, ..., '檢驗項目分類\\n二硫代...', '檢驗結果\\n合格', '說明\\n1.6']
      r1: [None, None, '廠商名稱\\n溢安蔬菜行', '行政區\\n板橋區', '地址\\n...', ...]
    Becomes:
      header_row, sub_header_row, reconstructed_data_row
    """
    if len(table) < 2:
        return table
    r0, r1 = table[0], table[1]
    if not r0 or not r1:
        return table

    # Detect glued r0: first cell starts with '序號\n<digits>' or '編號\n<digits>'
    h0, d0 = _split_glued_cell(r0[0])
    if h0 not in {"序號", "編號"} or not d0:
        return table

    width = max(len(r0), len(r1))
    header_row = [""] * width
    sub_header_row = [""] * width
    data_row = [""] * width

    for i in range(width):
        v0 = r0[i] if i < len(r0) else None
        v1 = r1[i] if i < len(r1) else None
        h_a, d_a = _split_glued_cell(v0)
        h_b, d_b = _split_glued_cell(v1)

        header_row[i] = h_a if h_a else ""
        sub_header_row[i] = h_b if h_b else ""
        # Combine data fragments from r0 and r1 (preferring non-empty; r1 holds vendor/address cols)
        if d_a and d_b:
            data_row[i] = d_b if h_b == "小類" else f"{d_a} {d_b}"
        elif d_a:
            data_row[i] = d_a
        elif d_b:
            data_row[i] = d_b

    return [header_row, sub_header_row, data_row] + list(table[2:])


def parse_tables_fixed(
    tables: List[List[List[Any]]], url: str
) -> Tuple[List[Tuple[str, str]], List[Dict[str, Any]], bool]:
    """Parse extracted PDF/Excel tables with forward-fill and multi-item failure handling.

    Returns:
        (evidence_lines, detail_records, recognized)
        where evidence_lines is a list of (url, formatted_line) tuples.
    """
    out: List[Tuple[str, str]] = []
    detail_records: List[Dict[str, Any]] = []
    recognized = False

    # Persist header labels across pages of the same PDF if a continuation page lacks headers
    labels: Dict[str, List[int]] = {}
    last_product_cells: List[str] = []
    last_overall_bad: bool = False

    for raw_table in tables:
        table = _unmerge_glued_header_rows(raw_table)
        # Group rows by sample block within each table so we can filter '未檢出' cleanly
        sample_blocks: List[List[Dict[str, Any]]] = []
        current_block: List[Dict[str, Any]] = []

        def flush_block():
            nonlocal current_block
            if not current_block:
                return
            # Check if any row in this sample block is failed
            has_explicit_test_bad = any(r["test_bad"] for r in current_block)
            has_overall_bad = any(r["overall_bad"] for r in current_block)

            if has_explicit_test_bad:
                # Layout B / C: keep ONLY rows where test_bad is True
                selected = [r for r in current_block if r["test_bad"]]
            elif has_overall_bad:
                # Layout A: overall sample is 不合格, no per-item pass/fail column.
                # Exclude sub-rows whose result/note is '未檢出' if other detected rows exist!
                detected = [
                    r
                    for r in current_block
                    if not r["explicit_pass"] and not r["is_not_detected"]
                ]
                selected = detected if detected else current_block
            else:
                selected = []

            for r in selected:
                out.append((url, r["line"]))
                detail_records.append(
                    {
                        "attachment_url": url,
                        "food_name": r["food"],
                        "inspection_item": r["item"],
                        "inspection_result": r["result"],
                        "violation_result": (
                            "不合格"
                            if (r["test_bad"] or not r["is_not_detected"])
                            else "食品整體不合格（個別項目未確認）"
                        ),
                        "evidence": r["line"],
                    }
                )
            current_block = []

        for raw_row in table:
            if not raw_row:
                continue
            cleaned_cells = [clean_cell_text(c) for c in raw_row]
            cells_norm = [_norm_header(c) for c in cleaned_cells]

            if not any(cells_norm):
                continue
            if _is_title_banner_row(cells_norm):
                continue
            if _is_sub_header_row(cells_norm):
                # Sub-header rows occasionally carry column labels like '檢驗項目分類'
                if labels:
                    sub_items = [
                        i for i, v in enumerate(cells_norm)
                        if re.fullmatch(HEADER_PATTERNS["item"], v)
                    ]
                    if sub_items and not labels.get("item"):
                        labels["item"] = sub_items
                continue

            def indices(pattern: str) -> List[int]:
                return [i for i, v in enumerate(cells_norm) if re.fullmatch(pattern, v)]

            names = indices(HEADER_PATTERNS["food"])
            items = indices(HEADER_PATTERNS["item"])
            results = indices(HEADER_PATTERNS["result"])
            judgments = indices(HEADER_PATTERNS["judge"])

            if names or (items and (results or judgments)):
                flush_block()
                new_labels = {
                    "food": names,
                    "item": items,
                    "result": results,
                    "judge": judgments,
                    "serial": indices(HEADER_PATTERNS["serial"]),
                }
                if names:
                    labels = new_labels
                else:
                    for k, v in new_labels.items():
                        if v:
                            labels[k] = v
                for k in new_labels:
                    labels.setdefault(k, [])
                last_product_cells = []
                last_overall_bad = False
                recognized |= bool(
                    labels["food"] and (labels["result"] or labels["judge"])
                )
                continue

            if not labels:
                continue

            item_col = labels["item"][0] if labels["item"] else None
            # Product-level columns are all columns strictly to the left of item_col
            # (excluding any overall judgment column right before item_col)
            test_cols = [
                i for i in labels["judge"] if item_col is not None and i > item_col
            ]
            overall_cols = [
                i
                for i in labels["judge"]
                if item_col is not None and i < item_col
            ]
            # Product metadata boundary: before the first overall_col or item_col
            meta_end = (
                min(overall_cols)
                if overall_cols
                else (item_col if item_col is not None else len(cleaned_cells))
            )

            # Determine if this row starts a NEW sample
            serial_val = next(
                (cleaned_cells[i] for i in labels["serial"] if i < len(cleaned_cells) and cleaned_cells[i]),
                "",
            )
            food_val = next(
                (cleaned_cells[i] for i in labels["food"] if i < len(cleaned_cells) and cleaned_cells[i]),
                "",
            )
            is_new_sample = bool(serial_val or food_val)

            if is_new_sample:
                flush_block()
                last_product_cells = cleaned_cells[:meta_end]
                last_overall_bad = False
            else:
                # Forward-fill product-level metadata columns from the sample's first row!
                if last_product_cells:
                    for i in range(min(meta_end, len(cleaned_cells), len(last_product_cells))):
                        if not cleaned_cells[i] and last_product_cells[i]:
                            cleaned_cells[i] = last_product_cells[i]
                            cells_norm[i] = _norm_header(cleaned_cells[i])

            # Evaluate overall judgment (propagate across merged rows of the same sample)
            row_overall_bad = any(
                i < len(cells_norm) and BAD_RE.fullmatch(cells_norm[i])
                for i in overall_cols
            )
            row_overall_pass = any(
                i < len(cells_norm) and cells_norm[i] in PASS_VALUES
                for i in overall_cols
            )
            if row_overall_bad:
                last_overall_bad = True
            elif row_overall_pass and is_new_sample:
                last_overall_bad = False

            # Also forward-fill the overall judgment cell text for Layout A readability
            if last_overall_bad and overall_cols:
                oc = overall_cols[0]
                if oc < len(cleaned_cells) and not cleaned_cells[oc]:
                    cleaned_cells[oc] = "不合格"
                    cells_norm[oc] = "不合格"

            # Evaluate per-item test judgment (columns strictly after item_col)
            explicit_pass = False
            test_bad = False
            if item_col is not None:
                trailing = cells_norm[item_col + 1 :]
                if any(v in PASS_VALUES for v in trailing):
                    explicit_pass = True
                if any(BAD_RE.fullmatch(v) for v in trailing) and not explicit_pass:
                    test_bad = True
            else:
                # No item_col: check judgment/result columns directly
                if any(i < len(cells_norm) and BAD_RE.fullmatch(cells_norm[i]) for i in labels["judge"]):
                    test_bad = True

            # Extract structured fields for this row
            food = next(
                (cleaned_cells[i] for i in labels["food"] if i < len(cleaned_cells) and cleaned_cells[i]),
                None,
            )
            item = next(
                (cleaned_cells[i] for i in labels["item"] if i < len(cleaned_cells) and cleaned_cells[i]),
                None,
            )
            # Measured value / note: prefer the last non-empty column after item_col that isn't a pass/fail label
            result = None
            if item_col is not None:
                for j in range(len(cleaned_cells) - 1, item_col, -1):
                    v = cleaned_cells[j]
                    if v and _norm_header(v) not in PASS_VALUES and not BAD_RE.fullmatch(_norm_header(v)):
                        result = v
                        break
            if not result:
                result = next(
                    (cleaned_cells[i] for i in labels["result"] if i < len(cleaned_cells) and cleaned_cells[i]),
                    None,
                )

            is_not_detected = bool(
                result and _norm_header(result) in NOT_DETECTED_VALUES
            ) or (
                item_col is not None
                and any(v in NOT_DETECTED_VALUES for v in cells_norm[item_col + 1 :])
            )

            line = " | ".join(cleaned_cells)
            current_block.append(
                {
                    "food": food,
                    "item": item,
                    "result": result,
                    "test_bad": test_bad,
                    "overall_bad": last_overall_bad,
                    "explicit_pass": explicit_pass,
                    "is_not_detected": is_not_detected,
                    "line": line,
                }
            )

        flush_block()

    # Deduplicate while preserving order
    unique_out = list(dict.fromkeys(out))
    return unique_out, detail_records, recognized


def parse_pdf_bytes(
    data: bytes, url: str
) -> Tuple[str, List[Dict[str, Any]], str, bool]:
    """Parse PDF bytes and return (cleaned_content, details, metadata_date, recognized)."""
    tables: List[List[List[Any]]] = []
    meta_date = ""
    with pdfplumber.open(BytesIO(data)) as pdf:
        meta = pdf.metadata or {}
        for k in ("ModDate", "CreationDate"):
            if meta.get(k):
                d = normalize_date(meta[k])
                if d:
                    meta_date = d
                    break
        for page in pdf.pages:
            ts = page.extract_tables() or []
            tables.extend(ts)
            page.close()

    evidence_lines, detail_records, recognized = parse_tables_fixed(tables, url)
    content = "\n".join(line for _, line in evidence_lines)
    return content, detail_records, meta_date, recognized
