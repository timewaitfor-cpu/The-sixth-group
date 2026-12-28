# TFDA 食品不符合資料蒐集專案

## 1. 專案基本資訊

| 項目 | 內容 |
|---|---|
| 專案名稱 | TFDA 食品不符合資料蒐集 |
| 負責人 | Tom |
| 資料來源 | 衛生福利部食品藥物管理署 |
| 資料集 | 不符合食品資訊 |
| 蒐集期間 | 2024～2026 年 |
| 程式語言 | Python |
| 使用套件 | requests、pandas |
| 統一資料格式 | 12 個欄位 |
| 目前正式資料筆數 | 2,005 筆 |

## 2. 官方資料來源

官方 API：

https://data.fda.gov.tw/data/opendata/export/52/json

- HTTP Method：GET
- 回傳格式：JSON
- 資料取得方式：Python requests
- API Key：目前使用的公開資料網址未要求提供 Key
- 日期篩選：下載後由 Python 篩選 2024～2026 年

API 更新頻率、流量限制及資料完整性，仍須依官方最新說明確認。

## 3. 專案資料夾結構

```text
TFDA_Tom/
│
├── main.py
├── requirements.txt
├── README.md
│
└── data/
    ├── raw/
    │   └── tfda_unqualified_raw.json
    │
    ├── processed/
    │   ├── tfda_2024_2026_interim.csv
    │   └── tfda_2024_2026.csv
    │
    └── reports/
        ├── validation.json
        └── validation_12_columns.json
```

## 4. 統一資料欄位定義

正式資料統一使用以下 12 個欄位：

| 欄位名稱 | 中文說明 |
|---|---|
| case_id | 內部案件識別碼 |
| batch_id | 批次識別碼 |
| agency | 資料發布機關 |
| region | 食品產地（暫定定義） |
| announcement_date | 公告日期 |
| announcement_type | 公告類型 |
| title | 公告標題 |
| violation_type | 違規類型 |
| content | 檢驗及違規內容 |
| source_url | 原始資料網址 |
| attachment_url | 附件網址 |
| collected_at | 資料蒐集時間 |

### 欄位處理原則

1. 原始資料沒有提供的欄位保留空值。
2. case_id 為內部建立的識別碼，不代表官方案件編號。
3. batch_id 沒有明確官方批次編號時保留空值。
4. region 暫定使用食品產地。
5. content 整合檢驗方法、檢驗結果、法規標準及處置資訊。
6. 保留原始 JSON，以便追溯與重新解析。

## 5. 環境建置

### 安裝 Python 套件

在 VS Code Terminal 執行：

```bash
pip install -r requirements.txt
```

requirements.txt：

```text
requests
pandas
```

### 執行爬蟲

在專案根目錄執行：

```bash
py main.py
```

程式會執行：

1. 連接食藥署官方 API。
2. 下載原始 JSON。
3. 保存原始資料。
4. 篩選 2024～2026 年資料。
5. 清洗及轉換欄位。
6. 產生統一 12 欄 CSV。
7. 執行基本資料驗證。
8. 輸出驗證報告。

## 6. 輸出檔案說明

| 檔案 | 用途 |
|---|---|
| tfda_unqualified_raw.json | 官方原始 JSON |
| tfda_2024_2026_interim.csv | 初步清洗資料 |
| tfda_2024_2026.csv | 正式 12 欄 CSV |
| validation.json | 初步驗證報告 |
| validation_12_columns.json | 正式資料驗證報告 |

## 7. 資料品質驗證

目前正式 CSV 已完成初步驗收：

- 正式資料筆數：2,005 筆
- 欄位數量：12 欄
- 資料品質檢查：已執行並回報通過

各年度筆數、空值數量及重複識別碼數量，應以最新 validation_12_columns.json 為準。

## 8. 錯誤處理與注意事項

1. API 無法連線時，檢查網路及官方服務