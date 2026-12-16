# 資料庫建表與匯入實測紀錄（Import Test Report）

- **測試時間**：2026-12-16 15:15:54
- **建表腳本**：`db/schema.sql`
- **測試資料來源**：`output/final/food_safety_cases_unified.csv`（雙北 189 筆）
- **產出資料庫檔**：`db/food_safety.db`（SQLite 3，已啟用 `PRAGMA foreign_keys = ON`）
- **執行指令**：`python db/db_import_test.py`

## 真實終端機與 SQL 查詢輸出（可直接作為進度回報原始證據）

```text
[DB Import Test] Executed at 2026-12-16 15:15:54 | DB: food_safety.db

--- Q1. 各資料表實際匯入筆數 ---
table_name | row_count
------------------------------------------------------------
data_sources | 3
crawl_batches | 2
food_safety_cases | 189
inspection_details | 269

--- Q2. 各縣市 × 年度公告筆數統計（2024–2026） ---
region | year | cases
------------------------------------------------------------
新北市 | 2024 | 25
新北市 | 2025 | 19
新北市 | 2026 | 29
臺北市 | 2024 | 37
臺北市 | 2025 | 34
臺北市 | 2026 | 45

--- Q3. 公告類型統計 ---
announcement_type | cases
------------------------------------------------------------
食品抽驗不合格 | 111
產品回收 | 48
違規公告 | 30

--- Q4. 關鍵欄位 NULL 與主鍵唯一性檢查 ---
total_rows | unique_case_ids | null_dates | null_violations | null_attachments
------------------------------------------------------------
189 | 189 | 0 | 0 | 79

--- Q5. 外鍵完整性檢查（PRAGMA foreign_key_check，無輸出代表 0 筆違規） ---
table | rowid | parent | fkid
------------------------------------------------------------
(0 rows)

--- Q6. 主表與抽驗明細子表 JOIN 查詢範例（前 5 筆不合格產品細項） ---
announcement_date | region | product_name | retailer_name | inspection_item | detected_value
------------------------------------------------------------
2026-12-01 | 新北市 | 空心菜 | 真珠小碧潭店 | 剋安勃(Chlorantraniliprole) | 0.49
2026-12-01 | 新北市 | 空心菜 | 真珠小碧潭店 | 賽座滅(Cyazofamid) | 0.18
2026-12-01 | 新北市 | 空心菜 | 真珠小碧潭店 | 納乃得(Methomyl) | 0.03
2026-12-01 | 新北市 | 空心菜 | 真珠小碧潭店 | 普拔克(Propamocarb hydrochloride) | 1.43
2026-12-01 | 新北市 | 空心菜 | 真珠小碧潭店 | 座賽胺(Zoxamide) | 0.04
```
