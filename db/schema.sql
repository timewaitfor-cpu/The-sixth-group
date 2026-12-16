-- ============================================================================
-- 食品抽驗不合格與違規公告分析系統｜資料庫 Schema（標準版）
-- 設計者：Leo（資料庫設計主責）
-- 設計基準：2026-12-16 雙北實測資料（189 筆公告、12 標準欄位），預留食藥署 API 擴充
-- 相容性：標準 SQL（可直接於 SQLite 3 / MySQL 8 / PostgreSQL 執行）
-- ============================================================================

-- 1. 資料來源主檔（對應團隊三來源分工：A.食藥署 / B.臺北市 / C.新北市）
CREATE TABLE IF NOT EXISTS data_sources (
    source_code      VARCHAR(20)  PRIMARY KEY,           -- 來源代碼：FDA / TAIPEI / NTPC
    source_name      VARCHAR(100) NOT NULL,              -- 來源中文名稱
    agency_name      VARCHAR(100) NOT NULL,              -- 發布機關全稱
    region           VARCHAR(50)  NOT NULL,              -- 涵蓋地區（全國 / 臺北市 / 新北市）
    official_url     TEXT         NOT NULL,              -- 官方資料入口網址
    data_format      VARCHAR(50)  NOT NULL,              -- 原始格式（API JSON / HTML+PDF 等）
    update_frequency VARCHAR(50)  NOT NULL,              -- 更新頻率（不定期 / 每月等）
    owner_name       VARCHAR(50)  NOT NULL,              -- 負責組員（註記是否已確認）
    integration_status VARCHAR(30) NOT NULL DEFAULT 'pending' -- active / pending
);

-- 2. 爬蟲蒐集批次紀錄表（追蹤每次執行批次、筆數與時間，確保可追溯）
CREATE TABLE IF NOT EXISTS crawl_batches (
    batch_id         VARCHAR(50)  PRIMARY KEY,           -- 格式：B + YYYYMMDDHHMMSS
    source_code      VARCHAR(20)  NOT NULL,              -- 關聯 data_sources.source_code
    collected_at     DATETIME     NOT NULL,              -- 批次執行時間（YYYY-MM-DD HH:MM:SS）
    record_count     INTEGER      NOT NULL DEFAULT 0,    -- 該批次匯入筆數
    notes            TEXT,                               -- 備註（如清洗版本、驗證通過率）
    FOREIGN KEY (source_code) REFERENCES data_sources(source_code)
);

-- 3. 食安違規與抽驗不合格公告主表（標準 12 欄位 + 來源追溯欄位）
--    一筆資料 = 1 篇官方公告（避免將 1 篇公告誤算為 1 件不合格食品）
CREATE TABLE IF NOT EXISTS food_safety_cases (
    case_id           VARCHAR(50)  PRIMARY KEY,          -- 系統唯一案件編號（^C[0-9]+$）
    batch_id          VARCHAR(50)  NOT NULL,             -- 蒐集批次編號（^B[0-9]{14}$）
    source_code       VARCHAR(20)  NOT NULL,             -- 資料來源代碼（TAIPEI / NTPC / FDA）
    official_source_id VARCHAR(100),                     -- 官方原始編號（例：臺北市 URL 參數 s=；無則 NULL）
    agency            VARCHAR(100) NOT NULL,             -- 發布機關全稱（例：臺北市政府衛生局）
    region            VARCHAR(50)  NOT NULL,             -- 縣市別（臺北市 / 新北市 / 全國）
    announcement_date DATE         NOT NULL,             -- 公告日期（YYYY-MM-DD，2024~2026）
    announcement_type VARCHAR(100) NOT NULL              -- 公告類型（限定三分類）
                      CHECK (announcement_type IN ('食品抽驗不合格', '產品回收', '違規公告')),
    title             VARCHAR(500) NOT NULL,             -- 官方公告標題
    violation_type    VARCHAR(200) NOT NULL,             -- 違規分類（農藥殘留、非法添加物等）
    content           TEXT         NOT NULL,             -- 清洗後公告全文或抽驗明細
    source_url        TEXT         NOT NULL,             -- 官方個別公告頁網址
    attachment_url    TEXT,                              -- 官方附件網址（無附件則為 NULL）
    collected_at      DATETIME     NOT NULL,             -- 資料蒐集時間（YYYY-MM-DD HH:MM:SS）
    FOREIGN KEY (batch_id)    REFERENCES crawl_batches(batch_id),
    FOREIGN KEY (source_code) REFERENCES data_sources(source_code),
    UNIQUE (source_url, title)
);

-- 4. 抽驗產品違規明細子表（1 篇公告對應 0～N 件不合格產品／檢驗細項）
--    保留未來 25 欄擴充與精準統計「不合格產品件數」之能力
CREATE TABLE IF NOT EXISTS inspection_details (
    detail_id         INTEGER      PRIMARY KEY AUTOINCREMENT, -- 明細流水號
    case_id           VARCHAR(50)  NOT NULL,             -- 關聯主表 food_safety_cases.case_id
    sample_no         VARCHAR(30),                       -- 原始表單序號
    product_name      VARCHAR(255) NOT NULL,             -- 抽驗食品品名
    retailer_name     VARCHAR(255),                      -- 抽驗業者名稱
    retailer_district VARCHAR(50),                       -- 抽驗業者行政區
    retailer_address  VARCHAR(500),                      -- 抽驗業者地址
    supplier_name     VARCHAR(255),                      -- 供應商／製造商名稱
    supplier_region   VARCHAR(50),                       -- 來源縣市
    supplier_address  VARCHAR(500),                      -- 來源地址
    inspection_item   VARCHAR(255),                      -- 不合格檢驗項目（例：剋安勃、環己基磺醯胺酸鹽）
    detected_value    VARCHAR(100),                      -- 檢出值（保留文字型態以相容單位如 0.02 ppm、檢出）
    legal_limit       VARCHAR(100),                      -- 法規限量標準（原始未提供時為 NULL）
    judgment          VARCHAR(50)  NOT NULL DEFAULT '不合格', -- 判定結果
    raw_line          TEXT         NOT NULL,             -- 對應清洗後原始明細列（供溯源核對）
    FOREIGN KEY (case_id) REFERENCES food_safety_cases(case_id)
);

-- ============================================================================
-- 索引設計（加速 Dashboard 查詢、篩選與 API 聚合）
-- ============================================================================
CREATE INDEX IF NOT EXISTS idx_cases_date       ON food_safety_cases(announcement_date);
CREATE INDEX IF NOT EXISTS idx_cases_region     ON food_safety_cases(region);
CREATE INDEX IF NOT EXISTS idx_cases_ann_type   ON food_safety_cases(announcement_type);
CREATE INDEX IF NOT EXISTS idx_cases_viol_type  ON food_safety_cases(violation_type);
CREATE INDEX IF NOT EXISTS idx_cases_source     ON food_safety_cases(source_code);
CREATE INDEX IF NOT EXISTS idx_details_case_id  ON inspection_details(case_id);
CREATE INDEX IF NOT EXISTS idx_details_product  ON inspection_details(product_name);
CREATE INDEX IF NOT EXISTS idx_details_item     ON inspection_details(inspection_item);
