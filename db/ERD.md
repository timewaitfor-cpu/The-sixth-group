# 資料庫實體關聯圖（ERD）｜食品抽驗不合格與違規公告分析系統

## 設計核心理念（白話說明）

1. **為什麼拆成 4 張表而不是全部塞在 1 張大表？**
   - 一篇官方公告（例如「115年10月後市場農藥抽驗」）裡面可能包含 **3～10 件不合格食品**。
   - 如果只用 1 張表，統計「不合格食品件數」會把 1 篇公告誤算成 1 件食品，導致 Dashboard 數據失真。
   - 因此設計為 **主表 `food_safety_cases`（1 筆 = 1 篇公告，對齊團隊標準 12 欄）** 搭配 **子表 `inspection_details`（1 筆 = 1 項不合格產品檢驗細項）**，呈現 **一對多（1 : N）** 關聯。
2. **如何確保資料可追溯？**
   - `data_sources` 記錄三個官方來源（食藥署、臺北市、新北市）。
   - `crawl_batches` 記錄每一次爬蟲執行的時間與筆數。
   - `food_safety_cases` 同時保留系統主鍵 `case_id` 與官方原始編號 `official_source_id`（例如臺北市公告網址的 `s=` 參數），並設定 `UNIQUE(source_url, title)` 防止重複匯入。

---

## ERD 關聯圖（Mermaid）

```mermaid
erDiagram
    data_sources {
        VARCHAR source_code PK "來源代碼 (FDA / TAIPEI / NTPC)"
        VARCHAR source_name "來源名稱"
        VARCHAR agency_name "發布機關全稱"
        VARCHAR region "涵蓋地區"
        TEXT official_url "官方入口網址"
        VARCHAR data_format "原始格式"
        VARCHAR update_frequency "更新頻率"
        VARCHAR owner_name "負責組員"
        VARCHAR integration_status "整合狀態 (active / pending)"
    }

    crawl_batches {
        VARCHAR batch_id PK "批次編號 (B+YYYYMMDDHHMMSS)"
        VARCHAR source_code FK "來源代碼"
        DATETIME collected_at "執行時間"
        INTEGER record_count "匯入筆數"
        TEXT notes "備註"
    }

    food_safety_cases {
        VARCHAR case_id PK "系統案件主鍵 (C+數字)"
        VARCHAR batch_id FK "蒐集批次編號"
        VARCHAR source_code FK "來源代碼"
        VARCHAR official_source_id "官方原始編號 (可為NULL)"
        VARCHAR agency "發布機關全稱"
        VARCHAR region "縣市別"
        DATE announcement_date "公告日期 (YYYY-MM-DD)"
        VARCHAR announcement_type "公告類型 (三分類)"
        VARCHAR title "公告標題"
        VARCHAR violation_type "違規分類"
        TEXT content "清洗後公告全文或明細"
        TEXT source_url "官方個別公告網址"
        TEXT attachment_url "附件網址 (可為NULL)"
        DATETIME collected_at "資料蒐集時間"
    }

    inspection_details {
        INTEGER detail_id PK "明細流水號"
        VARCHAR case_id FK "關聯公告 case_id"
        VARCHAR sample_no "原始表單序號"
        VARCHAR product_name "抽驗食品品名"
        VARCHAR origin "食品原產地或出口國 (可為NULL)"
        VARCHAR retailer_name "抽驗業者或進口商名稱"
        VARCHAR retailer_district "抽驗業者行政區"
        VARCHAR retailer_address "抽驗業者地址"
        VARCHAR supplier_name "供應商或製造商"
        VARCHAR supplier_region "來源縣市"
        VARCHAR supplier_address "來源地址"
        VARCHAR inspection_item "不合格檢驗項目"
        VARCHAR detected_value "檢出值 (保留文字含單位)"
        VARCHAR legal_limit "法規限量 (可為NULL)"
        VARCHAR judgment "判定結果"
        TEXT raw_line "清洗後原始明細列"
    }

    data_sources ||--o{ crawl_batches : "產生多個蒐集批次"
    data_sources ||--o{ food_safety_cases : "發布多篇食安公告"
    crawl_batches ||--o{ food_safety_cases : "包含多筆案件紀錄"
    food_safety_cases ||--o{ inspection_details : "拆解為多筆不合格細項"
```

---

## 關聯規則摘要

| 關聯方向 | 關係類型 | 說明 |
|---|---|---|
| `data_sources` → `crawl_batches` | 1 對 多 | 每個資料來源（如臺北市）可執行多次爬蟲批次。 |
| `data_sources` → `food_safety_cases` | 1 對 多 | 每個資料來源對應多篇食安公告。 |
| `crawl_batches` → `food_safety_cases` | 1 對 多 | 每次爬蟲批次可匯入多筆案件紀錄。 |
| `food_safety_cases` → `inspection_details` | 1 對 0..多 | 1 篇抽驗公告可對應多筆不合格產品檢驗細項；新聞型公告若尚未拆解產品細項則對應 0 筆。 |
