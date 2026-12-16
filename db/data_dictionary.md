# 資料字典（Data Dictionary）｜食品抽驗不合格與違規公告分析系統

- **設計者**：Leo（資料庫設計主責）
- **對應建表檔**：`schema.sql`
- **實測資料基準**：2026-12-16（臺北市 116 筆 + 新北市 73 筆，共 189 筆公告；食藥署 API 尚未取得樣本，先於 `data_sources` 預留 `FDA` 來源紀錄）

---

## 1. 資料表總覽

| 資料表名稱 | 中文名稱 | 一筆資料代表什麼 | 主鍵（PK） |
|---|---|---|---|
| `data_sources` | 資料來源主檔 | 1 個官方資料來源（食藥署／臺北市／新北市） | `source_code` |
| `crawl_batches` | 爬蟲蒐集批次表 | 1 次資料蒐集與整合執行批次 | `batch_id` |
| `food_safety_cases` | 食安公告主表（標準 12 欄） | 1 篇官方食安違規／抽驗不合格／產品回收公告 | `case_id` |
| `inspection_details` | 抽驗產品明細子表 | 1 篇公告底下的 1 筆不合格產品檢驗細項 | `detail_id` |

---

## 2. 各資料表欄位明細

### 2.1 `data_sources`（資料來源主檔）

| 欄位名稱 | 型態 | 主鍵/外鍵 | NULL 規則 | 說明 |
|---|---|---|---|---|
| `source_code` | `VARCHAR(20)` | PK | NOT NULL | 來源代碼：`FDA`（食藥署）、`TAIPEI`（臺北市）、`NTPC`（新北市） |
| `source_name` | `VARCHAR(100)` | — | NOT NULL | 來源中文名稱 |
| `agency_name` | `VARCHAR(100)` | — | NOT NULL | 官方發布機關全稱 |
| `region` | `VARCHAR(50)` | — | NOT NULL | 涵蓋地區（`全國` / `臺北市` / `新北市`） |
| `official_url` | `TEXT` | — | NOT NULL | 官方資料入口網址 |
| `data_format` | `VARCHAR(50)` | — | NOT NULL | 原始資料格式（例：`HTML + PDF`、`API JSON`） |
| `update_frequency` | `VARCHAR(50)` | — | NOT NULL | 官方更新頻率 |
| `owner_name` | `VARCHAR(50)` | — | NOT NULL | 負責組員（註記是否已正式確認） |
| `integration_status` | `VARCHAR(30)` | — | NOT NULL | 整合狀態：`active`（已匯入測試）/ `pending`（待取得樣本） |

---

### 2.2 `crawl_batches`（爬蟲蒐集批次表）

| 欄位名稱 | 型態 | 主鍵/外鍵 | NULL 規則 | 說明 |
|---|---|---|---|---|
| `batch_id` | `VARCHAR(50)` | PK | NOT NULL | 批次編號，格式為 `B` + 14 碼時間戳（例：`B20261216145345`） |
| `source_code` | `VARCHAR(20)` | FK (`data_sources`) | NOT NULL | 所屬資料來源代碼 |
| `collected_at` | `DATETIME` | — | NOT NULL | 批次蒐集時間（`YYYY-MM-DD HH:MM:SS`） |
| `record_count` | `INTEGER` | — | NOT NULL | 該批次成功匯入筆數 |
| `notes` | `TEXT` | — | NULL | 批次說明（例如 PDF 修復版本、驗證結果） |

---

### 2.3 `food_safety_cases`（食安公告主表｜標準 12 欄＋追溯欄）

| 欄位名稱 | 型態 | 主鍵/外鍵 | NULL 規則 | 說明與設計依據 |
|---|---|---|---|---|
| `case_id` | `VARCHAR(50)` | PK | NOT NULL | 系統案件唯一識別碼（`^C[0-9]+$`）。改用 `VARCHAR` 而非 `BIGINT`，確保 `C` 前綴不被截斷且跨來源一致。 |
| `batch_id` | `VARCHAR(50)` | FK (`crawl_batches`) | NOT NULL | 對應蒐集批次編號。 |
| `source_code` | `VARCHAR(20)` | FK (`data_sources`) | NOT NULL | 對應來源代碼（`TAIPEI` / `NTPC` / `FDA`）。 |
| `official_source_id` | `VARCHAR(100)` | — | NULL | 官方原始公告編號（臺北市由 URL `s=` 取得，116/116 唯一；新北市無固定官方編號故留 `NULL`）。 |
| `agency` | `VARCHAR(100)` | — | NOT NULL | 發布機關全稱（`臺北市政府衛生局`、`新北市政府衛生局`）。 |
| `region` | `VARCHAR(50)` | — | NOT NULL | 標準縣市別（`臺北市`、`新北市`）。 |
| `announcement_date` | `DATE` | — | NOT NULL | 標準化公告日期（`YYYY-MM-DD`，範圍 2024-01-01 ～ 2026-12-31）。 |
| `announcement_type` | `VARCHAR(100)` | — | NOT NULL | 僅允許三種標準值：`食品抽驗不合格`、`產品回收`、`違規公告`（設有 `CHECK` 約束）。 |
| `title` | `VARCHAR(500)` | — | NOT NULL | 官方原始公告標題（經 NFKC 正規化）。 |
| `violation_type` | `VARCHAR(200)` | — | NOT NULL | 違規分類（僅由標題與實際違規／檢出段落擷取，排除法條制式字樣與「待查」佔位詞）。 |
| `content` | `TEXT` | — | NOT NULL | 清洗後公告全文或修復後之 PDF 抽驗明細。 |
| `source_url` | `TEXT` | — | NOT NULL | 個別公告頁 `https://` 網址；搭配 `title` 設 `UNIQUE(source_url, title)` 防止重複匯入。 |
| `attachment_url` | `TEXT` | — | NULL | 官方附件（PDF 等）下載連結；若原始公告無附件則為 `NULL`（不可填「公告頁未列直接附件」）。 |
| `collected_at` | `DATETIME` | — | NOT NULL | 資料蒐集時間（`YYYY-MM-DD HH:MM:SS`）。 |

---

### 2.4 `inspection_details`（抽驗產品明細子表）

| 欄位名稱 | 型態 | 主鍵/外鍵 | NULL 規則 | 說明與設計依據 |
|---|---|---|---|---|
| `detail_id` | `INTEGER` | PK (自動遞增) | NOT NULL | 檢驗明細流水號。 |
| `case_id` | `VARCHAR(50)` | FK (`food_safety_cases`) | NOT NULL | 關聯所屬公告的 `case_id`。 |
| `sample_no` | `VARCHAR(30)` | — | NULL | 原始 PDF 抽驗表序號（例：`9`、`13`）。 |
| `product_name` | `VARCHAR(255)` | — | NOT NULL | 抽驗食品品名（例：`空心菜`、`菜包`、`杭菊花`）。 |
| `retailer_name` | `VARCHAR(255)` | — | NULL | 抽驗業者／販售場所名稱。 |
| `retailer_district` | `VARCHAR(50)` | — | NULL | 抽驗業者行政區。 |
| `retailer_address` | `VARCHAR(500)` | — | NULL | 抽驗業者地址。 |
| `supplier_name` | `VARCHAR(255)` | — | NULL | 供應商或製造商名稱。 |
| `supplier_region` | `VARCHAR(50)` | — | NULL | 來源縣市別。 |
| `supplier_address` | `VARCHAR(500)` | — | NULL | 來源業者地址。 |
| `inspection_item` | `VARCHAR(255)` | — | NULL | 不合格之具體檢驗項目（例：`剋安勃(Chlorantraniliprole)`、`苯甲酸`）。 |
| `detected_value` | `VARCHAR(100)` | — | NULL | **刻意使用 `VARCHAR` 而非數值型態**：因官方資料可能含單位（如 `0.02 ppm`）或文字（如 `檢出`、`陽性`），保留原貌可避免匯入失敗。 |
| `legal_limit` | `VARCHAR(100)` | — | NULL | 法規限量標準；原始來源未單獨提供時保留 `NULL`，不編造。 |
| `judgment` | `VARCHAR(50)` | — | NOT NULL | 判定結果（預設 `不合格`）。 |
| `raw_line` | `TEXT` | — | NOT NULL | 對應清洗後的原始明細列文字，方便回頭核對 PDF 原檔。 |

---

## 3. 索引設計說明（為什麼建這些索引？）

- `idx_cases_date`（`announcement_date`）：加速 Dashboard 依年份／月份繪製趨勢圖與時間區間篩選。
- `idx_cases_region`（`region`）：加速依縣市（臺北市／新北市）篩選與比較圖表。
- `idx_cases_ann_type` / `idx_cases_viol_type`：加速依公告類型、違規分類做圓餅圖／長條圖聚合統計。
- `idx_details_case_id` / `idx_details_product` / `idx_details_item`：加速主表與子表 `JOIN` 查詢特定食品品名或農藥／添加物項目。
