"""Automated 14-condition validation suite for the unified 12-column food safety schema."""

import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd

from schema import (
    AGENCY_MAP,
    ATTACHMENT_PLACEHOLDERS,
    DATE_PLACEHOLDERS,
    END_DATE,
    FIELD_LIMITS,
    STANDARD_COLUMNS,
    START_DATE,
    VALID_ANNOUNCEMENT_TYPES,
    canonical_url_key,
    is_valid_url,
)

REQUIRED_NON_EMPTY = [
    "case_id",
    "batch_id",
    "agency",
    "region",
    "announcement_type",
    "title",
    "violation_type",
    "content",
    "source_url",
    "collected_at",
]

VALID_AGENCY_REGION_PAIRS = {
    ("新北市政府衛生局", "新北市"),
    ("臺北市政府衛生局", "臺北市"),
    ("衛生福利部食品藥物管理署", "全國(邊境查驗)"),
}

NON_FOOD_ONLY_RE = re.compile(r"藥品|化[妝粧]品|醫療器材|食藥[粧妝]")

RULE_DESCRIPTIONS = {
    "R01_case_id_format": "case_id 符合 ^C[0-9]+$",
    "R02_batch_id_format": "batch_id 符合 ^B[0-9]{14}$",
    "R03_required_fields": "必填 10 欄位不可為空",
    "R04_field_lengths": "欄位長度未超出規範上限",
    "R05_agency_region_match": "agency 為標準全稱且與 region 一致",
    "R06_announcement_date_valid": "announcement_date 為有效 YYYY-MM-DD（2024-01-01 ~ 2026-12-31）",
    "R07_announcement_type_enum": "announcement_type 屬於標準三分類（食品抽驗不合格/違規公告/產品回收）",
    "R08_violation_type_clean": "violation_type 非空且無「待查/待確認」佔位字樣",
    "R09_source_url_valid": "source_url 為合法公告文章網址（非 OpenData 總頁）",
    "R10_attachment_url_valid": "attachment_url 為空或合法網址（無文字佔位符）",
    "R11_collected_at_format": "collected_at 符合 YYYY-MM-DD HH:MM:SS",
    "R12_no_duplicate_key": "case_id 與 (source_url, title) 皆無重複",
    "R13_content_table_integrity": "content 無孤兒空白管線列且無「不合格 | 二硫代胺基甲酸鹽類 | 未檢出」錯位",
    "R14_non_food_exclusion": "非純藥品/化粧品/醫療器材等非食品公告",
}


def validate_records(
    records: List[Dict[str, str]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Run all 14 validation conditions on records and return (per_row_report, summary)."""
    seen_ids = set()
    seen_url_title = set()
    rule_fail_counts: Counter = Counter()
    per_row: List[Dict[str, Any]] = []

    for rec in records:
        failed_rules: List[str] = []
        warnings: List[str] = []

        cid = str(rec.get("case_id") or "").strip()
        bid = str(rec.get("batch_id") or "").strip()
        agency = str(rec.get("agency") or "").strip()
        region = str(rec.get("region") or "").strip()
        ann_date = str(rec.get("announcement_date") or "").strip()
        ann_type = str(rec.get("announcement_type") or "").strip()
        title = str(rec.get("title") or "").strip()
        vtype = str(rec.get("violation_type") or "").strip()
        content = str(rec.get("content") or "").strip()
        surl = str(rec.get("source_url") or "").strip()
        aurl = str(rec.get("attachment_url") or "").strip()
        collected = str(rec.get("collected_at") or "").strip()

        # R01
        if not re.fullmatch(r"C[0-9]+", cid):
            failed_rules.append("R01_case_id_format")

        # R02
        if not re.fullmatch(r"B[0-9]{14}", bid):
            failed_rules.append("R02_batch_id_format")

        # R03
        missing_req = [c for c in REQUIRED_NON_EMPTY if not str(rec.get(c) or "").strip()]
        if missing_req:
            failed_rules.append("R03_required_fields")

        # R04
        over_len = [
            c for c, lim in FIELD_LIMITS.items() if len(str(rec.get(c) or "")) > lim
        ]
        if over_len:
            failed_rules.append("R04_field_lengths")

        # R05
        if (agency, region) not in VALID_AGENCY_REGION_PAIRS:
            failed_rules.append("R05_agency_region_match")

        # R06
        date_ok = False
        if ann_date and ann_date not in DATE_PLACEHOLDERS:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", ann_date):
                try:
                    datetime.strptime(ann_date, "%Y-%m-%d")
                    if START_DATE <= ann_date <= END_DATE:
                        date_ok = True
                except ValueError:
                    pass
        if not date_ok:
            failed_rules.append("R06_announcement_date_valid")

        # R07
        if ann_type not in VALID_ANNOUNCEMENT_TYPES:
            failed_rules.append("R07_announcement_type_enum")

        # R08
        if not vtype or re.search(r"待查|待確認|原因不明", vtype):
            failed_rules.append("R08_violation_type_clean")

        # R09
        if not is_valid_url(surl) or "data.ntpc.gov.tw/datasets/" in surl:
            failed_rules.append("R09_source_url_valid")

        # R10
        if aurl:
            if aurl in ATTACHMENT_PLACEHOLDERS or not is_valid_url(aurl):
                failed_rules.append("R10_attachment_url_valid")

        # R11
        try:
            datetime.strptime(collected, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            failed_rules.append("R11_collected_at_format")

        # R12: case_id must be globally unique; for article-based agencies (Taipei/NTPC), (source_url, title) must also be unique
        is_api_source = "data.fda.gov.tw" in surl
        ut_key = (canonical_url_key(surl), title)
        if cid in seen_ids or (not is_api_source and ut_key in seen_url_title):
            failed_rules.append("R12_no_duplicate_key")
        else:
            seen_ids.add(cid)
            if not is_api_source:
                seen_url_title.add(ut_key)

        # R13
        has_orphan_pipes = bool(re.search(r"(?:^|\n)\s*\|\s*\|", content))
        has_false_not_detected = bool(
            re.search(r"不合格\s*\|\s*二[硫硫]代胺基甲酸鹽[類類]\s*\|\s*未檢出", content)
        )
        has_glued_header = bool(re.search(r"(?:^|\n)\s*序號\d+\s*\|", content))
        if has_orphan_pipes or has_false_not_detected or has_glued_header:
            failed_rules.append("R13_content_table_integrity")

        # R14
        if NON_FOOD_ONLY_RE.search(title) and not re.search(r"食品|食安|蔬果|農藥|油品", title):
            failed_rules.append("R14_non_food_exclusion")

        for r in failed_rules:
            rule_fail_counts[r] += 1

        status = "PASS" if not failed_rules else "FAIL"
        per_row.append(
            {
                "case_id": cid,
                "region": region,
                "title": title,
                "status": status,
                "failed_count": len(failed_rules),
                "failed_rules": "; ".join(failed_rules),
                "warnings": "; ".join(warnings),
            }
        )

    total = len(records)
    passed = sum(1 for x in per_row if x["status"] == "PASS")
    failed = total - passed

    null_stats = {}
    for col in STANDARD_COLUMNS:
        empty_cnt = sum(1 for r in records if not str(r.get(col) or "").strip())
        null_stats[col] = {
            "empty_count": empty_cnt,
            "empty_rate": round(empty_cnt / total, 4) if total else 0.0,
        }

    rule_summary = {
        rule_id: {
            "description": desc,
            "failed": rule_fail_counts.get(rule_id, 0),
            "passed": total - rule_fail_counts.get(rule_id, 0),
        }
        for rule_id, desc in RULE_DESCRIPTIONS.items()
    }

    summary = {
        "total_records": total,
        "passed_records": passed,
        "failed_records": failed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "by_region": dict(Counter(r.get("region", "") for r in records)),
        "by_announcement_type": dict(Counter(r.get("announcement_type", "") for r in records)),
        "by_violation_type": dict(Counter(r.get("violation_type", "") for r in records)),
        "null_statistics": null_stats,
        "rules": rule_summary,
    }
    return per_row, summary


def save_validation_outputs(
    per_row: List[Dict[str, Any]],
    summary: Dict[str, Any],
    out_dir: Path,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(per_row).to_csv(
        out_dir / "validation_report.csv", index=False, encoding="utf-8-sig"
    )
    (out_dir / "validation_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
