"""End-to-end food safety data integration, PDF re-parsing, cleaning, deduplication, and validation.

Usage:
    python src/integrate.py
    python src/integrate.py --ntpc-csv output/B20261216095859/final/food_safety_cases_final.csv --crawl-taipei
    python src/integrate.py --legacy-csv path/to/food_safety_cases.csv --no-crawl-taipei
"""

import argparse
import csv
import hashlib
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from pdf_parser import parse_pdf_bytes
from schema import (
    ANNOUNCEMENT_TYPE_PRIORITY,
    END_DATE,
    STANDARD_COLUMNS,
    START_DATE,
    canonical_url_key,
    is_pass_or_advisory_announcement,
    map_tfda_violation_type,
    normalize_case_id,
    normalize_collected_at,
    normalize_date,
    normalize_record,
    normalize_text,
)
from taipei_crawler import crawl_taipei
from validator import save_validation_outputs, validate_records

csv.field_size_limit(20_000_000)
TZ = timezone(timedelta(hours=8))


def _make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": "FoodSafetyResearchCrawler/2.0"})
    s.mount(
        "https://",
        HTTPAdapter(
            max_retries=Retry(
                total=3,
                backoff_factor=1,
                status_forcelist=[429, 500, 502, 503, 504],
                allowed_methods=["GET"],
            )
        ),
    )
    return s


def _extract_date_from_url(url: str) -> str:
    """Extract YYYY-MM-DD from URL timestamp suffix like '...2026062916'."""
    m = re.search(r"(202[4-6])(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:\d{2})?$", url or "")
    if m:
        return normalize_date(f"{m.group(1)}-{m.group(2)}-{m.group(3)}")
    return ""


def _extract_fallback_date_from_title(title: str) -> str:
    """Fallback: convert ROC '115年10月' in title to '2026-10-01' only if no exact date exists."""
    m = re.search(r"(\d{3})年\s*(\d{1,2})月", title or "")
    if m:
        y = int(m.group(1)) + 1911
        mo = int(m.group(2))
        if 2024 <= y <= 2026 and 1 <= mo <= 12:
            return f"{y:04d}-{mo:02d}-01"
    return ""


def _fetch_pdf_cached(session: requests.Session, url: str, cache_dir: Path) -> Optional[bytes]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()
    p = cache_dir / f"{h}.pdf"
    if p.exists() and p.stat().st_size > 0:
        return p.read_bytes()
    try:
        time.sleep(0.25)
        r = session.get(url, timeout=25)
        r.raise_for_status()
        if r.content.startswith(b"%PDF"):
            p.write_bytes(r.content)
            return r.content
    except Exception as exc:
        print(f"  [WARN] Failed to download PDF {url}: {exc}", flush=True)
    return None


def load_and_repair_ntpc(
    csv_path: Path,
    cache_dir: Path,
    batch_id: str,
    reparse_pdf: bool = True,
) -> List[Dict[str, str]]:
    """Load NTPC CSV, re-parse PDF attachments with fixed parser, and normalize schema."""
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        raw_rows = list(csv.DictReader(f))

    session = _make_session() if reparse_pdf else None
    repaired: List[Dict[str, str]] = []
    pdf_fixed_count = 0
    date_filled_count = 0

    for raw in raw_rows:
        rec = normalize_record(raw, default_batch=batch_id)

        # If this record has a PDF attachment and is a table-based inspection report, re-parse it!
        aurl = rec["attachment_url"]
        if (
            reparse_pdf
            and session is not None
            and aurl
            and aurl.lower().endswith(".pdf")
            and "/article/" in rec["source_url"]
        ):
            pdf_bytes = _fetch_pdf_cached(session, aurl, cache_dir)
            if pdf_bytes:
                content, _details, meta_date, ok = parse_pdf_bytes(pdf_bytes, aurl)
                if ok and content.strip():
                    rec["content"] = content
                    pdf_fixed_count += 1
                if not rec["announcement_date"]:
                    inferred = (
                        _extract_date_from_url(rec["source_url"])
                        or meta_date
                        or _extract_fallback_date_from_title(rec["title"])
                    )
                    if inferred:
                        rec["announcement_date"] = inferred
                        date_filled_count += 1

        if not rec["announcement_date"]:
            inferred = (
                _extract_date_from_url(rec["source_url"])
                or _extract_fallback_date_from_title(rec["title"])
            )
            if inferred:
                rec["announcement_date"] = inferred
                date_filled_count += 1

        repaired.append(rec)

    print(
        f"NTPC loaded={len(repaired)}, pdf_reparsed={pdf_fixed_count}, dates_filled={date_filled_count}",
        flush=True,
    )
    return repaired


def load_legacy_csv(csv_path: Path, batch_id: str) -> List[Dict[str, str]]:
    """Load legacy 12-column CSV, filter out pass/advisory notices, and recompute clean schema."""
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        raw_rows = list(csv.DictReader(f))
    out = []
    excluded = 0
    for r in raw_rows:
        if is_pass_or_advisory_announcement(r.get("title", ""), r.get("content", "")):
            excluded += 1
            continue
        # Clear legacy multi-label violation_type so schema.py reclassifies from focused findings
        r_copy = dict(r)
        if r_copy.get("region") in {"臺北市", "台北市"}:
            r_copy["violation_type"] = ""
        out.append(normalize_record(r_copy, default_batch=batch_id))
    print(
        f"Legacy CSV loaded={len(out)} (excluded pass/advisory={excluded}) from {csv_path}",
        flush=True,
    )
    return out


def load_tfda_csv(
    csv_path: Path, batch_id: str, exclude_utensils: bool = True
) -> List[Dict[str, str]]:
    """Load Tom's TFDA CSV, standardize to 12-column schema, and optionally exclude non-food utensils."""
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        raw_rows = list(csv.DictReader(f))

    out: List[Dict[str, str]] = []
    excluded_utensils = 0

    for r in raw_rows:
        raw_reason = normalize_text(r.get("violation_type"))
        if exclude_utensils and "容器具" in raw_reason:
            excluded_utensils += 1
            continue

        origin = normalize_text(r.get("region"))
        collected_std = normalize_collected_at(r.get("collected_at"))
        # Derive TFDA batch_id from its collected_at timestamp if empty
        tfda_batch = "B" + re.sub(r"[^0-9]", "", collected_std)[:14]
        if not re.fullmatch(r"B[0-9]{14}", tfda_batch):
            tfda_batch = batch_id

        orig_hash = normalize_text(r.get("case_id"))
        raw_content = normalize_text(r.get("content"))
        # Preserve original country of origin inside content so no data is lost when region is standardized
        content_lines = []
        if origin and not raw_content.startswith("原產地："):
            content_lines.append(f"原產地：{origin}")
        if raw_content:
            content_lines.append(raw_content)
        if orig_hash:
            content_lines.append(f"來源指紋：{orig_hash}")

        std_rec = normalize_record(
            {
                "case_id": normalize_case_id("", fallback_seed=orig_hash or raw_content),
                "batch_id": tfda_batch,
                "agency": "衛生福利部食品藥物管理署",
                "region": "全國（邊境查驗）",
                "announcement_date": r.get("announcement_date"),
                "announcement_type": "食品抽驗不合格",
                "title": r.get("title"),
                "violation_type": map_tfda_violation_type(raw_reason),
                "content": "\n".join(content_lines),
                "source_url": r.get("source_url"),
                "attachment_url": r.get("attachment_url"),
                "collected_at": collected_std,
            },
            default_batch=tfda_batch,
        )
        out.append(std_rec)

    print(
        f"TFDA loaded={len(out)} (excluded utensils={excluded_utensils}) from {csv_path}",
        flush=True,
    )
    return out


def deduplicate_records(records: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Deduplicate article-based records by (canonical source_url, title) and API records by case_id."""
    merged: Dict[tuple, Dict[str, str]] = {}

    for rec in records:
        if "data.fda.gov.tw" in rec["source_url"]:
            key = ("TFDA", rec["case_id"])
        else:
            key = (canonical_url_key(rec["source_url"]), rec["title"])
        if key not in merged:
            merged[key] = dict(rec)
            continue

        cur = merged[key]
        # Prefer higher-priority announcement_type: 食品抽驗不合格 > 產品回收 > 違規公告
        p_cur = ANNOUNCEMENT_TYPE_PRIORITY.get(cur["announcement_type"], 99)
        p_new = ANNOUNCEMENT_TYPE_PRIORITY.get(rec["announcement_type"], 99)
        if p_new < p_cur:
            cur["announcement_type"] = rec["announcement_type"]

        # Prefer non-empty announcement_date
        if not cur["announcement_date"] and rec["announcement_date"]:
            cur["announcement_date"] = rec["announcement_date"]

        # Prefer valid attachment_url
        if not cur["attachment_url"] and rec["attachment_url"]:
            cur["attachment_url"] = rec["attachment_url"]

        # Prefer longer/cleaner content (without orphan pipes)
        cur_bad = bool(re.search(r"(?:^|\n)\s*\|\s*\|", cur["content"]))
        new_bad = bool(re.search(r"(?:^|\n)\s*\|\s*\|", rec["content"]))
        if (cur_bad and not new_bad) or (not new_bad and len(rec["content"]) > len(cur["content"])):
            cur["content"] = rec["content"]

        # Prefer more specific violation_type
        if cur["violation_type"] in {"", "其他違規"} and rec["violation_type"] not in {"", "其他違規"}:
            cur["violation_type"] = rec["violation_type"]

    # Ensure unique case_id across all deduplicated rows
    seen_ids = set()
    final_rows: List[Dict[str, str]] = []
    for rec in merged.values():
        cid = rec["case_id"]
        if cid in seen_ids:
            cid = normalize_case_id(
                "", fallback_seed=f"{canonical_url_key(rec['source_url'])}|{rec['title']}"
            )
            rec["case_id"] = cid
        seen_ids.add(cid)
        final_rows.append({col: rec.get(col, "") for col in STANDARD_COLUMNS})

    # Sort newest first, then region, then title
    final_rows.sort(
        key=lambda r: (r["announcement_date"] or "0000-00-00", r["region"], r["title"]),
        reverse=True,
    )
    return final_rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Food safety data integration & validation pipeline")
    parser.add_argument(
        "--ntpc-csv",
        type=Path,
        default=Path("output/B20261216095859/final/food_safety_cases_final.csv"),
        help="Path to NTPC CSV",
    )
    parser.add_argument(
        "--legacy-csv",
        type=Path,
        default=None,
        help="Optional path to legacy 12-column food_safety_cases.csv",
    )
    parser.add_argument(
        "--tfda-csv",
        type=Path,
        default=None,
        help="Optional path to Tom's TFDA 12-column CSV (tfda_2024_2026.csv)",
    )
    parser.add_argument(
        "--exclude-utensils",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Exclude non-food utensils (容器具) from TFDA to match Taipei/NTPC scope (default: True)",
    )
    parser.add_argument(
        "--crawl-taipei",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Crawl Taipei City Department of Health live (default: True)",
    )
    parser.add_argument(
        "--reparse-pdf",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Re-download and re-parse NTPC PDFs with fixed table parser (default: True)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("output/final"),
        help="Output directory for unified CSV and validation reports",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path("output/pdf_cache"),
        help="Cache directory for downloaded PDFs",
    )
    args = parser.parse_args()

    batch_id = "B" + datetime.now(TZ).strftime("%Y%m%d%H%M%S")
    all_records: List[Dict[str, str]] = []

    if args.ntpc_csv and args.ntpc_csv.exists():
        all_records.extend(
            load_and_repair_ntpc(
                args.ntpc_csv,
                cache_dir=args.cache_dir,
                batch_id=batch_id,
                reparse_pdf=args.reparse_pdf,
            )
        )

    if args.legacy_csv and args.legacy_csv.exists():
        all_records.extend(load_legacy_csv(args.legacy_csv, batch_id=batch_id))

    if args.tfda_csv and args.tfda_csv.exists():
        all_records.extend(
            load_tfda_csv(
                args.tfda_csv,
                batch_id=batch_id,
                exclude_utensils=args.exclude_utensils,
            )
        )

    if args.crawl_taipei:
        print("Crawling Taipei City Department of Health...", flush=True)
        taipei_rows = crawl_taipei(batch_id=batch_id, max_pages=30, fetch_attachments=False)
        print(f"Taipei crawled={len(taipei_rows)}", flush=True)
        all_records.extend(taipei_rows)

    print(f"Total raw records before deduplication: {len(all_records)}", flush=True)
    unified = deduplicate_records(all_records)
    print(f"Total unified records after deduplication: {len(unified)}", flush=True)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = args.out_dir / "food_safety_cases_unified.csv"
    pd.DataFrame(unified, columns=STANDARD_COLUMNS).to_csv(
        out_csv, index=False, encoding="utf-8-sig"
    )

    per_row, summary = validate_records(unified)
    save_validation_outputs(per_row, summary, args.out_dir)

    print("=" * 60)
    print(f"Unified CSV saved: {out_csv}")
    print(f"Total records : {summary['total_records']}")
    print(f"Passed (14/14): {summary['passed_records']} ({summary['pass_rate']*100:.1f}%)")
    print(f"Failed        : {summary['failed_records']}")
    print(f"By region     : {summary['by_region']}")
    print(f"By ann_type   : {summary['by_announcement_type']}")
    print("=" * 60)


if __name__ == "__main__":
    main()
