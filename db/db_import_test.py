"""Build SQLite database from db/schema.sql, import unified CSV, and run SQL verification queries.

Usage:
    python db/db_import_test.py
"""

import csv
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


def extract_official_id(region: str, source_url: str):
    if region == "臺北市" and source_url:
        qs = parse_qs(urlparse(source_url).query)
        s = qs.get("s", [""])[0].strip()
        return s or None
    return None


def parse_ntpc_detail_lines(case_id: str, content: str):
    """Extract structured product-level rows from pipe-delimited NTPC PDF content."""
    rows = []
    if " | " not in content:
        return rows
    for line in content.splitlines():
        parts = [p.strip() for p in line.split(" | ")]
        if len(parts) < 11:
            continue
        # Skip group summary lines like '農藥多重殘留分析(五)(410項) | 不合格 | 檢出細項'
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

        # Handle 12-col (Layout A / C) and 13-col (Layout B)
        if len(parts) >= 13:
            # col 9: overall, col 10: item, col 11: judge, col 12: value
            item = parts[10] or None
            judgment = parts[11] or "不合格"
            detected_val = parts[12] or None
        elif len(parts) == 12:
            if parts[9] in {"不合格", "合格"}:
                # Layout A: col 9 overall, col 10 item, col 11 value
                judgment = parts[9]
                item = parts[10] or None
                detected_val = parts[11] or None
            else:
                # Layout C: col 9 item, col 10 judge, col 11 value
                item = parts[9] or None
                judgment = parts[10] or "不合格"
                detected_val = parts[11] or None
        else:
            # 11 cols (e.g., 殼蛋: col 9 item, col 10 judge)
            item = parts[9] or None
            judgment = parts[10] or "不合格"
            detected_val = None

        rows.append(
            (
                case_id,
                sample_no,
                product_name,
                retailer_name,
                retailer_district,
                retailer_address,
                supplier_name,
                supplier_region,
                supplier_address,
                item,
                detected_val,
                None,  # legal_limit not provided as a separate column in source PDF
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

    # 1. Seed data_sources
    sources = [
        (
            "FDA",
            "食藥署官方 API",
            "衛生福利部食品藥物管理署",
            "全國",
            "https://data.fda.gov.tw/",
            "API JSON",
            "待確認",
            "Tom（建議分配，待Discord確認）",
            "pending",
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
            "Jenny（建議分配，待Discord確認）",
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

    # 2. Load unified CSV
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as f:
        records = list(csv.DictReader(f))

    # 3. Insert crawl_batches
    batches = {}
    for r in records:
        bid = r["batch_id"]
        scode = "TAIPEI" if r["region"] == "臺北市" else "NTPC"
        if bid not in batches:
            batches[bid] = [scode, r["collected_at"], 0]
        batches[bid][2] += 1

    for bid, (scode, ts, cnt) in batches.items():
        conn.execute(
            """
            INSERT INTO crawl_batches (batch_id, source_code, collected_at, record_count, notes)
            VALUES (?, ?, ?, ?, ?)
            """,
            (bid, scode, ts, cnt, "由 food_safety_cases_unified.csv 匯入並通過 14 項驗證"),
        )

    # 4. Insert food_safety_cases + inspection_details
    detail_count = 0
    for r in records:
        scode = "TAIPEI" if r["region"] == "臺北市" else "NTPC"
        official_id = extract_official_id(r["region"], r["source_url"])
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
                        case_id, sample_no, product_name, retailer_name,
                        retailer_district, retailer_address, supplier_name,
                        supplier_region, supplier_address, inspection_item,
                        detected_value, legal_limit, judgment, raw_line
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    details,
                )
                detail_count += len(details)

    conn.commit()

    # 5. Run real SQL verification queries and capture raw output
    queries = [
        (
            "Q1. 各資料表實際匯入筆數",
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
            "Q2. 各縣市 × 年度公告筆數統計（2024–2026）",
            """
            SELECT region, substr(announcement_date, 1, 4) AS year, COUNT(*) AS cases
            FROM food_safety_cases
            GROUP BY region, year
            ORDER BY region, year;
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
            "Q6. 主表與抽驗明細子表 JOIN 查詢範例（前 5 筆不合格產品細項）",
            """
            SELECT c.announcement_date, c.region, d.product_name, d.retailer_name, d.inspection_item, d.detected_value
            FROM food_safety_cases c
            JOIN inspection_details d ON c.case_id = d.case_id
            ORDER BY c.announcement_date DESC, d.detail_id ASC
            LIMIT 5;
            """,
        ),
    ]

    output_lines = []
    header_line = f"[DB Import Test] Executed at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | DB: {DB_PATH.name}"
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

    # Save markdown report containing exact raw SQL output for 12/21 progress report evidence
    md = (
        "# 資料庫建表與匯入實測紀錄（Import Test Report）\n\n"
        f"- **測試時間**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        "- **建表腳本**：`db/schema.sql`\n"
        "- **測試資料來源**：`output/final/food_safety_cases_unified.csv`（雙北 189 筆）\n"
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
