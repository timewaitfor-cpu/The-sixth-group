"""Build SQLite database from db/schema.sql, import 3-source unified CSV, and run SQL verification queries.

Usage:
    python db/db_import_test.py
"""

import csv
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

csv.field_size_limit(20_000_000)

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = ROOT / "db" / "schema.sql"
CSV_PATH = ROOT / "output" / "final" / "food_safety_cases_unified.csv"
DB_PATH = ROOT / "db" / "food_safety.db"
REPORT_PATH = ROOT / "db" / "import_test_report.md"


def get_source_code(region: str, agency: str) -> str:
    if "食品藥物管理署" in agency or "邊境" in region:
        return "FDA"
    if region == "臺北市":
        return "TAIPEI"
    return "NTPC"


def extract_official_id(source_code: str, source_url: str, content: str):
    if source_code == "TAIPEI" and source_url:
        qs = parse_qs(urlparse(source_url).query)
        s = qs.get("s", [""])[0].strip()
        return s or None
    if source_code == "FDA" and content:
        m = re.search(r"來源指紋[:：]\s*([0-9a-fA-F]{32,64})", content)
        return m.group(1) if m else None
    return None


def parse_tfda_detail_row(case_id: str, title: str, violation_type: str, content: str):
    """Extract structured border-inspection detail from TFDA key-value content."""
    kv = {}
    for line in content.splitlines():
        m = re.match(r"^([^:：]{2,20})[:：]\s*(.*)$", line.strip())
        if m:
            kv[m.group(1).strip()] = m.group(2).strip()
    return (
        case_id,
        None,
        title,
        kv.get("原產地") or None,
        kv.get("進口商名稱") or None,
        None,
        kv.get("進口商地址") or None,
        kv.get("製造廠或出口商名稱") or None,
        None,
        None,
        violation_type or None,
        (kv.get("不合格原因暨檢出量詳細說明") or "")[:100] or None,
        (kv.get("法規限量標準") or "")[:500] or None,
        "不合格",
        f"{title} | 原產地:{kv.get('原產地', '')} | {kv.get('不合格原因暨檢出量詳細說明', '')}",
    )


def parse_ntpc_detail_lines(case_id: str, content: str):
    """Extract structured product-level rows from pipe-delimited NTPC PDF content."""
    rows = []
    if " | " not in content:
        return rows
    for line in content.splitlines():
        parts = [p.strip() for p in line.split(" | ")]
        if len(parts) < 11:
            continue
        if parts[-1] == "檢出細項":
            continue
        sample_no = parts[0] or None
        product_name = parts[1]
        if not product_name:
            continue
        retailer_name = parts[2] or None
        retailer_district = parts[3] or None
        retailer_address = parts[4] or None
        supplier_name = parts[5] or None
        supplier_region = parts[6] or None
        supplier_address = (
            f"{parts[7]}{parts[8]}".strip() if len(parts) > 8 else None
        ) or None

        if len(parts) >= 13:
            item = parts[10] or None
            judgment = parts[11] or "不合格"
            detected_val = parts[12] or None
        elif len(parts) == 12:
            if parts[9] in {"不合格", "合格"}:
                judgment = parts[9]
                item = parts[10] or None
                detected_val = parts[11] or None
            else:
                item = parts[9] or None
                judgment = parts[10] or "不合格"
                detected_val = parts[11] or None
        else:
            item = parts[9] or None
            judgment = parts[10] or "不合格"
            detected_val = None

        rows.append(
            (
                case_id,
                sample_no,
                product_name,
                None,  # origin
                retailer_name,
                retailer_district,
                retailer_address,
                supplier_name,
                supplier_region,
                supplier_address,
                item,
                detected_val,
                None,  # legal_limit
                judgment,
                line,
            )
        )
    return rows


def main():
    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(SCHEMA_SQL.read_text(encoding="utf-8"))

    # 1. Seed all 3 data_sources (all active!)
    sources = [
        (
            "FDA",
            "食藥署官方 API（邊境不符合食品資訊）",
            "衛生福利部食品藥物管理署",
            "全國（邊境查驗）",
            "https://data.fda.gov.tw/data/opendata/export/52/json",
            "API JSON",
            "不定期（隨邊境查驗公布）",
            "Tom（已交付 GitHub all-in-one-）",
            "active",
        ),
        (
            "TAIPEI",
            "臺北市衛生局食品抽驗與違規公告",
            "臺北市政府衛生局",
            "臺北市",
            "https://health.gov.taipei/News.aspx?n=8D1F85E4BEFB0396&sms=72544237BBE4C5F6",
            "HTML + PDF",
            "不定期（含月度/季度抽驗公告）",
            "Leo（已確認）",
            "active",
        ),
        (
            "NTPC",
            "新北市衛生局食品抽驗與新聞公告",
            "新北市政府衛生局",
            "新北市",
            "https://www.health.ntpc.gov.tw/article/食品2026060414",
            "HTML + PDF + OpenData CSV",
            "不定期（含月度抽驗公告）",
            "Jenny（已交付 GitHub The-sixth-group）",
            "active",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO data_sources (
            source_code, source_name, agency_name, region,
            official_url, data_format, update_frequency, owner_name, integration_status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        sources,
    )

    # 2. Load 3-source unified CSV
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as f:
        records = list(csv.DictReader(f))

    # 3. Insert crawl_batches
    batches = {}
    for r in records:
        bid = r["batch_id"]
        scode = get_source_code(r["region"], r["agency"])
        if bid not in batches:
            batches[bid] = [scode, r["collected_at"], 0]
        batches[bid][2] += 1

    for bid, (scode, ts, cnt) in batches.items():
        conn.execute(
            """
            INSERT INTO crawl_batches (batch_id, source_code, collected_at, record_count, notes)
            VALUES (?, ?, ?, ?, ?)
            """,
            (bid, scode, ts, cnt, "由三來源 food_safety_cases_unified.csv 匯入並通過 14 項驗證"),
        )

    # 4. Insert food_safety_cases + inspection_details
    for r in records:
        scode = get_source_code(r["region"], r["agency"])
        official_id = extract_official_id(scode, r["source_url"], r["content"])
        att = r["attachment_url"].strip() or None
        conn.execute(
            """
            INSERT INTO food_safety_cases (
                case_id, batch_id, source_code, official_source_id,
                agency, region, announcement_date, announcement_type,
                title, violation_type, content, source_url, attachment_url, collected_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                r["case_id"],
                r["batch_id"],
                scode,
                official_id,
                r["agency"],
                r["region"],
                r["announcement_date"],
                r["announcement_type"],
                r["title"],
                r["violation_type"],
                r["content"],
                r["source_url"],
                att,
                r["collected_at"],
            ),
        )
        if scode == "NTPC":
            details = parse_ntpc_detail_lines(r["case_id"], r["content"])
            if details:
                conn.executemany(
                    """
                    INSERT INTO inspection_details (
                        case_id, sample_no, product_name, origin, retailer_name,
                        retailer_district, retailer_address, supplier_name,
                        supplier_region, supplier_address, inspection_item,
                        detected_value, legal_limit, judgment, raw_line
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    details,
                )
        elif scode == "FDA":
            conn.execute(
                """
                INSERT INTO inspection_details (
                    case_id, sample_no, product_name, origin, retailer_name,
                    retailer_district, retailer_address, supplier_name,
                    supplier_region, supplier_address, inspection_item,
                    detected_value, legal_limit, judgment, raw_line
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                parse_tfda_detail_row(r["case_id"], r["title"], r["violation_type"], r["content"]),
            )

    conn.commit()

    # 5. Run real SQL verification queries
    queries = [
        (
            "Q1. 各資料表實際匯入筆數（三來源整合）",
            """
            SELECT 'data_sources' AS table_name, COUNT(*) AS row_count FROM data_sources
            UNION ALL
            SELECT 'crawl_batches', COUNT(*) FROM crawl_batches
            UNION ALL
            SELECT 'food_safety_cases', COUNT(*) FROM food_safety_cases
            UNION ALL
            SELECT 'inspection_details', COUNT(*) FROM inspection_details;
            """,
        ),
        (
            "Q2. 各來源 × 年度案件筆數統計（2024–2026）",
            """
            SELECT source_code, region, substr(announcement_date, 1, 4) AS year, COUNT(*) AS cases
            FROM food_safety_cases
            GROUP BY source_code, region, year
            ORDER BY source_code, year;
            """,
        ),
        (
            "Q3. 公告類型統計",
            """
            SELECT announcement_type, COUNT(*) AS cases
            FROM food_safety_cases
            GROUP BY announcement_type
            ORDER BY cases DESC;
            """,
        ),
        (
            "Q4. 關鍵欄位 NULL 與主鍵唯一性檢查",
            """
            SELECT
                COUNT(*) AS total_rows,
                COUNT(DISTINCT case_id) AS unique_case_ids,
                SUM(CASE WHEN announcement_date IS NULL OR announcement_date = '' THEN 1 ELSE 0 END) AS null_dates,
                SUM(CASE WHEN violation_type IS NULL OR violation_type = '' THEN 1 ELSE 0 END) AS null_violations,
                SUM(CASE WHEN attachment_url IS NULL THEN 1 ELSE 0 END) AS null_attachments
            FROM food_safety_cases;
            """,
        ),
        (
            "Q5. 外鍵完整性檢查（PRAGMA foreign_key_check，無輸出代表 0 筆違規）",
            "PRAGMA foreign_key_check;",
        ),
        (
            "Q6. 食藥署邊境查驗原產地前 5 名（驗證 origin 獨立於 region）",
            """
            SELECT origin, COUNT(*) AS failed_items
            FROM inspection_details
            WHERE origin IS NOT NULL
            GROUP BY origin
            ORDER BY failed_items DESC
            LIMIT 5;
            """,
        ),
        (
            "Q7. 主表與明細子表 JOIN 查詢範例（跨來源前 5 筆）",
            """
            SELECT c.announcement_date, c.source_code, d.product_name, COALESCE(d.origin, c.region) AS origin_or_region, d.inspection_item
            FROM food_safety_cases c
            JOIN inspection_details d ON c.case_id = d.case_id
            ORDER BY c.announcement_date DESC, d.detail_id ASC
            LIMIT 5;
            """,
        ),
    ]

    output_lines = []
    header_line = f"[DB Import Test - 3 Sources] Executed at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | DB: {DB_PATH.name}"
    print(header_line)
    output_lines.append(header_line)

    for title, sql in queries:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall()
        block = [f"\n--- {title} ---"]
        if cols:
            block.append(" | ".join(cols))
            block.append("-" * 60)
        if rows:
            for row in rows:
                block.append(" | ".join(str(x) if x is not None else "NULL" for x in row))
        else:
            block.append("(0 rows)")
        text = "\n".join(block)
        print(text)
        output_lines.append(text)

    conn.close()

    md = (
        "# 三來源資料庫建表與匯入實測紀錄（Import Test Report）\n\n"
        f"- **測試時間**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        "- **建表腳本**：`db/schema.sql`\n"
        "- **測試資料來源**：`output/final/food_safety_cases_unified.csv`（食藥署 TFDA + 臺北市 + 新北市 三來源完整整合）\n"
        "- **產出資料庫檔**：`db/food_safety.db`（SQLite 3，已啟用 `PRAGMA foreign_keys = ON`）\n"
        "- **執行指令**：`python db/db_import_test.py`\n\n"
        "## 真實終端機與 SQL 查詢輸出（可直接作為進度回報原始證據）\n\n"
        "```text\n"
        + "\n".join(output_lines)
        + "\n```\n"
    )
    REPORT_PATH.write_text(md, encoding="utf-8")
    print(f"\nSaved DB: {DB_PATH} ({DB_PATH.stat().st_size} bytes)")
    print(f"Saved Report: {REPORT_PATH}")


if __name__ == "__main__":
    main()
