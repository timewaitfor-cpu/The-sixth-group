# 三來源資料庫建表與匯入實測紀錄（Import Test Report）

- **測試時間**：2026-12-16 19:43:50
- **建表腳本**：`db/schema.sql`
- **測試資料來源**：`output/final/food_safety_cases_unified.csv`（食藥署 TFDA + 臺北市 + 新北市 三來源完整整合）
- **產出資料庫檔**：`db/food_safety.db`（SQLite 3，已啟用 `PRAGMA foreign_keys = ON`）
- **執行指令**：`python db/db_import_test.py`

## 真實終端機與 SQL 查詢輸出（可直接作為進度回報原始證據）

```text
[DB Import Test - 3 Sources] Executed at 2026-12-16 19:43:50 | DB: food_safety.db

--- Q1. 各資料表實際匯入筆數（三來源整合） ---
table_name | row_count
------------------------------------------------------------
data_sources | 3
crawl_batches | 3
food_safety_cases | 2022
inspection_details | 2102

--- Q2. 各來源 × 年度案件筆數統計（2024–2026） ---
source_code | region | year | cases
------------------------------------------------------------
FDA | 全國(邊境查驗) | 2024 | 755
FDA | 全國(邊境查驗) | 2025 | 597
FDA | 全國(邊境查驗) | 2026 | 481
NTPC | 新北市 | 2024 | 25
NTPC | 新北市 | 2025 | 19
NTPC | 新北市 | 2026 | 29
TAIPEI | 臺北市 | 2024 | 37
TAIPEI | 臺北市 | 2025 | 34
TAIPEI | 臺北市 | 2026 | 45

--- Q3. 公告類型統計 ---
announcement_type | cases
------------------------------------------------------------
食品抽驗不合格 | 1944
產品回收 | 48
違規公告 | 30

--- Q4. 關鍵欄位 NULL 與主鍵唯一性檢查 ---
total_rows | unique_case_ids | null_dates | null_violations | null_attachments
------------------------------------------------------------
2022 | 2022 | 0 | 0 | 79

--- Q5. 外鍵完整性檢查（PRAGMA foreign_key_check，無輸出代表 0 筆違規） ---
table | rowid | parent | fkid
------------------------------------------------------------
(0 rows)

--- Q6. 食藥署邊境查驗原產地前 5 名（驗證 origin 獨立於 region） ---
origin | failed_items
------------------------------------------------------------
中國大陸 | 346
日本 | 306
越南 | 238
印尼 | 175
美國 | 112

--- Q7. 主表與明細子表 JOIN 查詢範例（跨來源前 5 筆） ---
announcement_date | source_code | product_name | origin_or_region | inspection_item
------------------------------------------------------------
2026-12-15 | FDA | 鮮草莓 | 日本 | 農藥殘留
2026-12-15 | FDA | 鮮榴槤 | 越南 | 農藥殘留
2026-12-15 | FDA | 鮮榴槤 | 越南 | 農藥殘留
2026-12-15 | FDA | 青花菜 | 越南 | 農藥殘留
2026-12-15 | FDA | 蜜柑 | 日本 | 農藥殘留
```
