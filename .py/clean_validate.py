"""
V13 第二階段：離線資料清洗與來源證據比對

執行方式：
python clean_validate.py output/批次編號

例如：
python clean_validate.py output/B20261216091711
"""

import argparse
import json
import unicodedata
import re
import hashlib

from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse, unquote
from io import BytesIO
from functools import lru_cache
from collections import defaultdict, Counter

import pandas as pd
import pdfplumber

from bs4 import BeautifulSoup


# ==========================================
# 1. 基本設定
# ==========================================

VERSION = "V13"

START_DATE = "2024-01-01"
END_DATE = "2026-12-31"

COLUMNS = [
    "case_id",
    "batch_id",
    "agency",
    "region",
    "announcement_date",
    "announcement_type",
    "title",
    "violation_type",
    "content",
    "source_url",
    "attachment_url",
    "collected_at",
    "report_year",
    "report_month",
    "date_status",
    "verification"
]

LIMITS = {
    "batch_id": 50,
    "agency": 100,
    "region": 50,
    "announcement_type": 100,
    "title": 500,
    "violation_type": 200
}

REQUIRED = [
    "case_id",
    "batch_id",
    "agency",
    "region",
    "announcement_type",
    "title",
    "content",
    "collected_at"
]

KINDS = {
    "食品抽驗不合格",
    "違規公告",
    "產品回收"
}


# ==========================================
# 2. 日期標準化
# ==========================================

def normalize_date(s):

    try:
        return datetime.strptime(
            s,
            "%Y-%m-%d"
        ).date().isoformat()

    except ValueError:
        return None


def in_period(d):

    return bool(
        d and START_DATE <= d <= END_DATE
    )


# ==========================================
# 3. 資料清洗
# ==========================================

def tidy(v):

    if v is None or pd.isna(v):
        return None

    t = unicodedata.normalize(
        "NFC",
        str(v)
    )

    t = t.replace("\u3000", " ").strip()

    return t if t else None


# ==========================================
# 4. 網址格式驗證
# ==========================================

def valid_url(v):

    try:

        u = urlparse(v or "")

        return (
            u.scheme in {"https", "http"}
            and bool(u.hostname)
        )

    except ValueError:
        return False


# ==========================================
# 5. 案件清洗與欄位驗證
# ==========================================

def clean_validate(rows):

    valid = []
    invalid = []
    checks = []

    seen = set()

    for original in rows:

        r = {
            c: tidy(original.get(c))
            for c in COLUMNS
        }

        problems = []
        warnings = []

        # ----------------------------------
        # 5-1. 案件編號驗證
        # V13 採用 C 開頭的文字編號
        # ----------------------------------

        if not re.fullmatch(
            r"C[0-9]+",
            r["case_id"] or ""
        ):
            problems.append(
                "V13 案件編號格式錯誤"
            )

        # ----------------------------------
        # 5-2. 批次編號驗證
        # ----------------------------------

        if not re.fullmatch(
            r"B[0-9]{14}",
            r["batch_id"] or ""
        ):
            problems.append(
                "批次編號格式錯誤"
            )

        # ----------------------------------
        # 5-3. 報告年份驗證
        # ----------------------------------

        if r["report_year"] not in (
            "2024",
            "2025",
            "2026"
        ):
            problems.append(
                "報告年份不符"
            )

        # ----------------------------------
        # 5-4. 報告月份驗證
        # ----------------------------------

        if r["report_month"] and not re.fullmatch(
            r"202[456]-(0[1-9]|1[012])",
            r["report_month"]
        ):
            warnings.append(
                "報告年月待查"
            )

        # ----------------------------------
        # 5-5. 第一階段判定狀態
        # ----------------------------------

        if r["verification"] != "表格判定":
            warnings.append(
                "第一階段待複核"
            )

        # ----------------------------------
        # 5-6. 非食品及混合公告檢查
        # ----------------------------------

        combined_text = (
            (r["title"] or "")
            + (r["content"] or "")
        )

        if re.search(
            r"藥品|化[妝粧]品|醫療器材|食藥[粧妝]",
            combined_text
        ):
            warnings.append(
                "核對產品類別，排除非食品"
            )

        # ----------------------------------
        # 5-7. 機關名稱標準化
        # ----------------------------------

        if r["agency"] == "新北市衛生局":

            r["agency"] = "新北市政府衛生局"

        # ----------------------------------
        # 5-8. 公告類型標準化
        # ----------------------------------

        if r["announcement_type"] == "抽驗不合格":

            r["announcement_type"] = "食品抽驗不合格"

        # ----------------------------------
        # 5-9. 公告日期驗證
        # ----------------------------------

        if r["announcement_date"]:

            d = normalize_date(
                r["announcement_date"]
            )

            if not in_period(d):

                problems.append(
                    "公告日期無效或超出期間"
                )

            else:

                r["announcement_date"] = d

        else:

            warnings.append(
                "公告日期未確認"
            )

        # ----------------------------------
        # 5-10. OCR 證據檢查
        # ----------------------------------

        if "OCR待複核" in (r["content"] or ""):

            warnings.append(
                "OCR推定違規列，須人工核對"
            )

        # ----------------------------------
        # 5-11. 來源網址檢查
        # ----------------------------------

        if not r["source_url"]:

            warnings.append(
                "個別公告網址未確認"
            )

        if not r["violation_type"]:

            warnings.append(
                "違規細分類未確認"
            )

        if not (
            r["source_url"]
            or r["attachment_url"]
        ):

            problems.append(
                "缺少來源網址"
            )

        # ----------------------------------
        # 5-12. 必填欄位檢查
        # ----------------------------------

        for c in REQUIRED:

            if r[c] is None:

                problems.append(
                    c + " 缺漏"
                )

        # ----------------------------------
        # 5-13. 欄位長度檢查
        # ----------------------------------

        for c, n in LIMITS.items():

            if r[c] and len(r[c]) > n:

                problems.append(
                    c + " 超過欄位長度"
                )

        # ----------------------------------
        # 5-14. 機關及行政區域檢查
        # ----------------------------------

        if (
            r["agency"] != "新北市政府衛生局"
            or r["region"] != "新北市"
        ):

            problems.append(
                "機關或地區不符"
            )

        # ----------------------------------
        # 5-15. 公告分類檢查
        # ----------------------------------

        if r["announcement_type"] not in KINDS:

            problems.append(
                "公告類型不符"
            )

        # ----------------------------------
        # 5-16. URL 格式檢查
        # ----------------------------------

        for c in [
            "source_url",
            "attachment_url"
        ]:

            if r[c] and not valid_url(r[c]):

                problems.append(
                    c + " 網址格式錯誤"
                )

        # ----------------------------------
        # 5-17. 資料蒐集時間檢查
        # ----------------------------------

        try:

            datetime.strptime(
                r["collected_at"] or "",
                "%Y-%m-%d %H:%M:%S"
            )

        except ValueError:

            problems.append(
                "蒐集時間格式錯誤"
            )

        # ----------------------------------
        # 5-18. 主鍵重複檢查
        # ----------------------------------

        if r["case_id"] in seen:

            problems.append(
                "主鍵重複"
            )

        if not problems:

            seen.add(r["case_id"])

        # ----------------------------------
        # 5-19. 判定資料狀態
        # ----------------------------------

        if problems:

            status = "invalid"

        elif warnings:

            status = "review"

        else:

            status = "pass"

        checks.append({

            "case_id": r["case_id"],

            "status": status,

            "errors": "；".join(problems),

            "warnings": "；".join(warnings)

        })

        if problems:

            invalid.append(r)

        else:

            valid.append(r)

    return valid, invalid, checks


# ==========================================
# 6. 讀取原始附件資料
# 支援 PDF、Excel、CSV、HTML
# ==========================================

def raw_rows(path):

    data = path.read_bytes()

    # --------------------------------------
    # PDF
    # --------------------------------------

    if data.startswith(b"%PDF"):

        with pdfplumber.open(
            BytesIO(data)
        ) as pdf:

            for page in pdf.pages:

                tables = page.extract_tables() or []

                for table in tables:

                    for row in table:

                        yield " | ".join(
                            str(c or "")
                            for c in row
                        )

                text = page.extract_text() or ""

                yield from text.splitlines()

    # --------------------------------------
    # Excel XLSX / XLS
    # --------------------------------------

    elif data.startswith(
        (b"PK", b"\xd0\xcf\x11\xe0")
    ):

        sheets = pd.read_excel(
            BytesIO(data),
            sheet_name=None,
            header=None
        )

        for df in sheets.values():

            rows = df.fillna("").values.tolist()

            for row in rows:

                yield " | ".join(
                    str(c or "")
                    for c in row
                )

    # --------------------------------------
    # CSV
    # --------------------------------------

    elif path.suffix == ".csv":

        df = pd.read_csv(

            BytesIO(data),

            header=None,

            dtype=str

        ).fillna("")

        for row in df.values.tolist():

            yield " | ".join(row)

    # --------------------------------------
    # HTML
    # --------------------------------------

    else:

        soup = BeautifulSoup(
            data,
            "html.parser"
        )

        for tr in soup.select("tr"):

            yield " | ".join(

                c.get_text(" ", strip=True)

                for c in tr.select("th,td")

            )

        yield from soup.get_text(
            "\n",
            strip=True
        ).splitlines()


# ==========================================
# 7. 來源證據文字標準化
# ==========================================

def compact(s):

    return re.sub(
        r"\s+",
        "",
        str(s or "")
    )


@lru_cache(maxsize=4)
def evidence_text(path):

    return "\n".join(

        compact(tidy(line))

        for line in raw_rows(path)

    )


# ==========================================
# 8. 主程式
# ==========================================

def main(batch):

    print("=" * 60)
    print("VERSION:", VERSION)
    print("開始執行第二階段資料清洗與驗證")
    print("批次位置：", batch)
    print("=" * 60)

    # --------------------------------------
    # 8-1. 讀取第一階段 JSON
    # --------------------------------------

    def load(name):

        path = batch / (name + ".json")

        return json.loads(

            path.read_text(
                encoding="utf-8-sig"
            )

        )

    rows = load("candidate_records")

    manifest = load("attachment_manifest")

    details = load("inspection_details_raw")

    index = load("index_status")

    # --------------------------------------
    # 8-2. 建立獨立清洗資料夾
    # --------------------------------------

    out = batch / "cleaned"

    out.mkdir(exist_ok=True)

    # --------------------------------------
    # 8-3. CSV 輸出函式
    # --------------------------------------

    def save(name, data, cols=None):

        frame = pd.DataFrame(

            data,

            columns=cols,

            dtype=object

        )

        if not len(frame.columns):

            frame = pd.DataFrame(
                columns=["case_id", "status"]
            )

        frame.to_csv(

            out / (name + ".csv"),

            index=False,

            encoding="utf-8-sig"

        )

    # --------------------------------------
    # 8-4. 開始清洗案件
    # --------------------------------------

    valid, invalid, checks = clean_validate(rows)

    ids = {

        r["case_id"]

        for r in valid

    }

    print("原始候選案件：", len(rows))
    print("通過基本格式檢查：", len(valid))
    print("無效案件：", len(invalid))

    # ======================================
    # 9. SHA256 原始檔案完整性驗證
    # ======================================

    files = {}

    print("開始驗證原始檔案 SHA256")

    for m in manifest:

        path = (
            batch / m["file"]
        ).resolve()

        m["hash_verified"] = (

            path.is_relative_to(
                batch.resolve()
            )

            and path.is_file()

            and hashlib.sha256(
                path.read_bytes()
            ).hexdigest() == m["sha256"]

        )

        if m["hash_verified"]:

            for k in (
                "url",
                "requested_url"
            ):

                if m.get(k):

                    files[unquote(m[k])] = path

    save(
        "attachment_manifest",
        manifest
    )

    save(
        "index_status",
        index
    )

    # ======================================
    # 10. 無效案件與重複案件
    # ======================================

    save(

        "invalid_records",

        invalid,

        COLUMNS

    )

    duplicate_records = [

        r

        for r, c in zip(rows, checks)

        if "主鍵重複" in c["errors"]

    ]

    save(

        "duplicate_records",

        duplicate_records,

        COLUMNS

    )

    # ======================================
    # 11. 檢驗明細與主檔關聯
    # ======================================

    by_id = defaultdict(list)

    rejected = []

    for d in details:

        item = {

            k: tidy(v)

            for k, v in d.items()

        }

        if item.get("case_id") in ids:

            by_id[item["case_id"]].append(item)

        else:

            rejected.append(

                dict(
                    item,
                    reason="無有效主檔"
                )

            )

    # ======================================
    # 12. 來源證據比對
    # ======================================

    results = []

    output = []

    audit = {

        c["case_id"]: c

        for c in checks

        if c["status"] != "invalid"

    }

    def match(key, field, url, value):

        path = files.get(
            unquote(url or "")
        )

        result = "待複核"

        reason = "原檔缺失或雜湊不符"

        if path:

            try:

                raw = evidence_text(path)

                token = compact(value)

                if field == "evidence":

                    ok = (
                        bool(token)
                        and token in raw.splitlines()
                    )

                else:

                    ok = (
                        bool(token)
                        and token in compact(raw)
                    )

                if ok:

                    result = "一致"

                    reason = "文字相符，未判斷語意"

                else:

                    reason = "未找到相同文字"

            except Exception as exc:

                reason = str(exc)

        results.append({

            "case_id": key,

            "field": field,

            "source_url": url,

            "cleaned_value": value,

            "result": result,

            "reason": reason

        })

        return result

    # ======================================
    # 13. 逐筆驗證案件與檢驗明細
    # ======================================

    print("開始逐筆比對原始來源證據")

    for r in valid:

        key = r["case_id"]

        begin = len(results)

        # 驗證公告標題

        match(

            key,

            "title",

            r["source_url"],

            r["title"]

        )

        # 驗證 PDF 或附件檢驗明細

        for d in by_id[key]:

            url = (

                d.get("attachment_url")

                or r["attachment_url"]

                or r["source_url"]

            )

            d["evidence_check"] = match(

                key,

                "evidence",

                url,

                d.get("evidence")

            )

            if (

                "OCR" in str(
                    d.get("violation_result")
                )

                or d.get("evidence_check") != "一致"

                or not d.get("food_name")

            ):

                rejected.append(

                    dict(
                        d,
                        reason="明細待複核"
                    )

                )

            output.append(d)

        # 新聞或無檢驗明細的公告

        if not by_id[key]:

            match(

                key,

                "content",

                r["attachment_url"]
                or r["source_url"],

                r["content"]

            )

        # 更新最終驗證狀態

        c = audit[key]

        evidence_failed = any(

            x["result"] != "一致"

            for x in results[begin:]

        )

        missing_food = any(

            not d.get("food_name")

            for d in by_id[key]

        )

        if evidence_failed or missing_food:

            c["status"] = "review"

            c["warnings"] = (

                c["warnings"] + "；來源或明細待查"

            ).strip("；")

        r["validation_status"] = c["status"]

        r["warnings"] = c["warnings"]

    # ======================================
    # 14. 輸出清洗後案件
    # ======================================

    fields = COLUMNS + [

        "validation_status",

        "warnings"

    ]

    save(

        "food_safety_cases_clean",

        valid,

        fields

    )

    # ======================================
    # 15. 輸出待人工複核案件
    # ======================================

    manual_review = [

        r

        for r in valid

        if r["validation_status"] == "review"

    ]

    save(

        "manual_review_clean",

        manual_review,

        fields

    )

    # ======================================
    # 16. 輸出清洗後檢驗明細
    # ======================================

    detail_columns = [

        "case_id",

        "level",

        "food_name",

        "inspection_item",

        "inspection_result",

        "violation_result",

        "attachment_url",

        "evidence",

        "evidence_check"

    ]

    save(

        "food_inspection_details_clean",

        output,

        detail_columns

    )

    save(

        "detail_review",

        rejected

    )

    # ======================================
    # 17. 欄位驗證報告
    # ======================================

    save(

        "validation_report",

        checks,

        [

            "case_id",

            "status",

            "errors",

            "warnings"

        ]

    )

    # ======================================
    # 18. 原始來源證據比對結果
    # ======================================

    save(

        "validation_results",

        results,

        [

            "case_id",

            "field",

            "source_url",

            "cleaned_value",

            "result",

            "reason"

        ]

    )

    # ======================================
    # 19. 來源中繼資料
    # ======================================

    save(

        "source_metadata",

        valid,

        [

            "case_id",

            "source_url",

            "attachment_url",

            "report_year",

            "report_month",

            "date_status",

            "verification"

        ]

    )

    # ======================================
    # 20. 缺失值統計
    # ======================================

    null_statistics = []

    for k in COLUMNS:

        null_count = sum(

            not r[k]

            for r in valid

        )

        null_rate = (

            null_count / len(valid)

            if valid else None

        )

        null_statistics.append({

            "field": k,

            "null_count": null_count,

            "null_rate": null_rate

        })

    save(

        "null_statistics",

        null_statistics

    )

    # ======================================
    # 21. 年度案件統計
    # ======================================

    yearly_statistics = []

    for y in range(2024, 2027):

        report_count = sum(

            r["report_year"] == str(y)

            for r in valid

        )

        dated_count = sum(

            (
                r["announcement_date"] or ""
            ).startswith(str(y))

            for r in valid

        )

        yearly_statistics.append({

            "year": y,

            "report_count": report_count,

            "dated_count": dated_count

        })

    save(

        "yearly_statistics",

        yearly_statistics

    )

    # ======================================
    # 22. 各年度爬取解析狀態統計
    # ======================================

    counts = Counter(

        (

            i.get("source"),

            i.get("year"),

            i.get("status")

        )

        for i in index

    )

    parse_statistics = [

        (s, y, k, n)

        for (s, y, k), n in counts.items()

    ]

    save(

        "yearly_parse_statistics",

        parse_statistics,

        [

            "source",

            "year",

            "status",

            "count"

        ]

    )

    # ======================================
    # 23. OCR 辨識紀錄
    # ======================================

    ocr = load("ocr_evidence")

    save(

        "ocr_review",

        ocr,

        [

            "url",

            "page",

            "text",

            "confidence",

            "box"

        ]

    )

    pages = {

        (x["url"], x["page"])

        for x in ocr

    }

    ocr_pages = [

        (

            j["url"],

            p + 1,

            (j["url"], p + 1) in pages

        )

        for j in load("ocr_jobs")

        for p in j["pages"]

    ]

    save(

        "ocr_pages",

        ocr_pages,

        [

            "url",

            "page",

            "has_ocr_text"

        ]

    )

    # ======================================
    # 24. 資料品質報告
    # ======================================

    report = {

        "version": VERSION,

        "candidate_count": len(rows),

        "clean_count": len(valid),

        "invalid_count": len(invalid),

        "status_counts": dict(

            Counter(

                c["status"]

                for c in checks

            )

        ),

        "details": len(output),

        "hash_failures": sum(

            not m["hash_verified"]

            for m in manifest

        ),

        "crawler_errors": len(

            load("crawler_errors")

        ),

        "ocr_stats": load("ocr_stats"),

        "note": (

            "clean_count 包含 review。"

            "僅確認格式與來源文字，"

            "請另查第一階段 manual_review.csv，"

            "未確認公告完整性。"

        )

    }

    report_path = (

        out / "data_quality_report.json"

    )

    report_path.write_text(

        json.dumps(

            report,

            ensure_ascii=False,

            indent=2

        ),

        encoding="utf-8"

    )

    # ======================================
    # 25. 顯示執行結果
    # ======================================

    print("=" * 60)

    print("V13 資料清洗完成")

    print("原始候選案件數：", len(rows))

    print("清洗後案件數：", len(valid))

    print("無效案件數：", len(invalid))

    print("重複案件數：", len(duplicate_records))

    print("待人工複核案件數：", len(manual_review))

    print("檢驗明細數：", len(output))

    print("來源比對次數：", len(results))

    print(
        "來源文字一致次數：",
        sum(
            x["result"] == "一致"
            for x in results
        )
    )

    print(
        "SHA256 驗證失敗數：",
        report["hash_failures"]
    )

    print("輸出資料夾：", out)

    print("=" * 60)


# ==========================================
# 26. 程式進入點
# ==========================================

if __name__ == "__main__":

    parser = argparse.ArgumentParser(

        description=(
            "V13 離線資料清洗與驗證"
        )

    )

    parser.add_argument(

        "batch",

        type=Path,

        help="第一階段爬蟲產生的批次資料夾"

    )

    args = parser.parse_args()

    main(args.batch)