# 食安抽驗爬蟲與資料整合專案（第六組）

本專案整合新北市政府衛生局與臺北市政府衛生局之食品安全抽驗不合格、違規公告與產品回收資料，統一輸出為 **標準 12 欄位 Schema**，並修復 PDF 表格解析缺陷（合併儲存格孤兒列、儲存格斷行、多檢驗項目錯位）以及內建 **14 項自動化資料品質驗證規則**。

---

## 專案結構

```text
The-sixth-group/
├── .py/
│   ├── crawler.py          # V13 新北市衛生局爬蟲（已套用修復版 PDF 表格解析器）
│   └── clean_validate.py   # V13 離線清洗與來源證據比對腳本
├── src/
│   ├── schema.py           # 標準 12 欄位 Schema 定義與欄位格式正規化層
│   ├── pdf_parser.py       # 修復版 PDF 表格解析器（斷行還原、forward-fill、多檢驗項目過濾）
│   ├── taipei_crawler.py   # 臺北市政府衛生局 12 欄位標準爬蟲
│   ├── validator.py        # 14 項自動化驗證條件檢核與報表輸出
│   └── integrate.py        # 端對端整併管線（PDF 重解析 + 雙北合併 + 補值去重 + 驗證）
└── output/
    ├── B20261216095859/    # 新北市原始批次產出
    └── final/
        ├── food_safety_cases_unified.csv  # 最終清洗合併之標準 12 欄位 CSV
        ├── validation_report.csv          # 逐筆 14 條件檢核明細
        └── validation_summary.json        # 驗證摘要、規則統計與空值分析
```

---

## 標準 12 欄位 Schema

| # | 欄位名稱 | 統一格式規範 |
|---|---|---|
| 1 | `case_id` | `^C[0-9]+$`（唯一主鍵） |
| 2 | `batch_id` | `^B[0-9]{14}$`（`B` + `YYYYMMDDHHMMSS`） |
| 3 | `agency` | 標準機關全稱（`新北市政府衛生局`、`臺北市政府衛生局`） |
| 4 | `region` | 標準縣市別（`新北市`、`臺北市`） |
| 5 | `announcement_date` | `YYYY-MM-DD`（2024-01-01 ~ 2026-12-31；無公告日者依網址日期或 PDF Metadata 補齊） |
| 6 | `announcement_type` | 標準三分類：`食品抽驗不合格`、`產品回收`、`違規公告` |
| 7 | `title` | 原始公告標題（NFKC 正規化） |
| 8 | `violation_type` | 標準違規分類（不含空值與「待查」佔位字樣） |
| 9 | `content` | 清洗後抽驗明細或公告內容（修復斷行、合併儲存格孤兒列、未檢出錯位） |
| 10 | `source_url` | 原始公告文章頁 `https://` 連結（非 OpenData 總頁） |
| 11 | `attachment_url` | 實際附件（PDF/XLSX/ODS 等）連結，無附件則留空字串 |
| 12 | `collected_at` | `YYYY-MM-DD HH:MM:SS` |

---

## PDF 表格解析修復重點（`src/pdf_parser.py`）

1. **儲存格斷行還原**：CJK 字元間之內部換行自動拼接（例如 `饗賓餐旅事業股\n份有限公司` → `饗賓餐旅事業股份有限公司`），英數字間保留單一空白，並以 NFKC 轉換相容漢字（如 `二硫代胺基甲酸鹽類` → `二硫代胺基甲酸鹽類`）。
2. **合併儲存格向下補齊（Forward-fill）**：自動將序號、抽驗產品、抽驗業者、供應/製造商欄位向下補齊至同一個樣品之所有檢驗細項列，徹底消除 `|  |  |  | ...` 開頭之孤兒列。
3. **多檢驗項目錯位修正**：完整支援新北市三種 PDF 表格版型（僅有整體判定欄、整體+單項判定欄、僅有單項判定欄）；當整體判定為不合格時，過濾掉合格/`未檢出`之細項（如 `二硫代胺基甲酸鹽類 | 未檢出`），完整保留真正不合格之農藥或添加物檢出細項與數值。

---

## 14 項自動化驗證條件（`src/validator.py`）

1. `R01_case_id_format`：`case_id` 符合 `^C[0-9]+$`
2. `R02_batch_id_format`：`batch_id` 符合 `^B[0-9]{14}$`
3. `R03_required_fields`：10 個必填欄位皆不可為空
4. `R04_field_lengths`：欄位長度未超過規範上限
5. `R05_agency_region_match`：`agency` 為標準全稱且與 `region` 一致
6. `R06_announcement_date_valid`：`announcement_date` 為有效 `YYYY-MM-DD`（2024~2026）
7. `R07_announcement_type_enum`：`announcement_type` 屬於標準三分類
8. `R08_violation_type_clean`：`violation_type` 非空且無「待查/待確認」字樣
9. `R09_source_url_valid`：`source_url` 為合法公告文章網址（非 OpenData 總頁）
10. `R10_attachment_url_valid`：`attachment_url` 為空或合法網址（無文字佔位符）
11. `R11_collected_at_format`：`collected_at` 符合 `YYYY-MM-DD HH:MM:SS`
12. `R12_no_duplicate_key`：`case_id` 與 `(source_url, title)` 皆無重複
13. `R13_content_table_integrity`：`content` 無孤兒空白管線列且無 `不合格 | 二硫代胺基甲酸鹽類 | 未檢出` 錯位
14. `R14_non_food_exclusion`：排除純藥品/化粧品/醫療器材等非食品公告

---

## 環境安裝與執行方式

### 1. 建立虛擬環境並安裝依賴

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install pandas pdfplumber requests beautifulsoup4 openpyxl odfpy
```

### 2. 執行完整資料整併、PDF 修復與 14 條件驗證

```powershell
.\.venv\Scripts\python.exe src\integrate.py
```

### 3. 選用參數

- **同時匯入舊版 12/15 CSV（`food_safety_cases.csv`）合併清洗**：
  ```powershell
  .\.venv\Scripts\python.exe src\integrate.py --legacy-csv path\to\food_safety_cases.csv
  ```
- **僅重跑新北市資料（不即時重爬臺北市）**：
  ```powershell
  .\.venv\Scripts\python.exe src\integrate.py --no-crawl-taipei
  ```
- **跳過 PDF 重新下載解析（離線模式）**：
  ```powershell
  .\.venv\Scripts\python.exe src\integrate.py --no-reparse-pdf --no-crawl-taipei
  ```
