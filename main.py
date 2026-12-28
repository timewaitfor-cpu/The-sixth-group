
import requests
import json
import hashlib
import pandas as pd

from pathlib import Path
from datetime import datetime

# =====================================
# Tom - TFDA 食品不符合資料蒐集
# =====================================

API_URL = "https://data.fda.gov.tw/data/opendata/export/52/json"

YEARS = [2024, 2025, 2026]

BASE = Path(__file__).parent

RAW_DIR = BASE / "data/raw"
PROCESSED_DIR = BASE / "data/processed"
REPORT_DIR = BASE / "data/reports"

for folder in [RAW_DIR, PROCESSED_DIR, REPORT_DIR]:
    folder.mkdir(parents=True, exist_ok=True)


def download_data():

    response = requests.get(
        API_URL,
        timeout=120,
        headers={"User-Agent": "Tom-TFDA-Research/1.0"}
    )

    response.raise_for_status()

    data = response.json()

    if not isinstance(data, list):
        raise ValueError("API 回傳格式不是 JSON 陣列")

    # 保存原始資料，不修改
    raw_file = RAW_DIR / "tfda_unqualified_raw.json"

    raw_file.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print("原始 JSON 下載成功")
    print("原始資料筆數：", len(data))

    return data


def create_source_id(row):

    # 沒有官方案件編號時，建立來源資料指紋
    content = json.dumps(
        row,
        ensure_ascii=False,
        sort_keys=True
    )

    return hashlib.sha256(
        content.encode("utf-8")
    ).hexdigest()


def clean_data(data):
    # 1. 先針對原始資料每筆 dict 算出指紋，避免被後續新增欄位影響
    source_ids = [create_source_id(record) for record in data]

    df = pd.DataFrame(data)
    df["來源識別碼"] = source_ids

    # 2. 轉換發布日期並篩選 2024-2026
    df["發布日期_標準化"] = pd.to_datetime(
        df["發布日期"],
        errors="coerce"
    )

    df = df[
        df["發布日期_標準化"].dt.year.isin(YEARS)
    ].copy()

    # 3. 最後再標記資料來源
    df["資料來源"] = "TFDA"
    df["資料集名稱"] = "不符合食品資訊資料集"
    df["資料集編號"] = "6133"

    return df


def validate_data(df):

    report = {}

    report["total_records"] = len(df)

    report["yearly_records"] = (
        df["發布日期_標準化"]
        .dt.year.value_counts()
        .sort_index()
        .to_dict()
    )

    report["missing_values"] = (
        df.isna().sum().to_dict()
    )

    report["duplicate_source_ids"] = int(
        df["來源識別碼"].duplicated().sum()
    )

    report["invalid_dates"] = int(
        df["發布日期_標準化"].isna().sum()
    )

    report["sample_records"] = (
        df.head(10)
        .fillna("")
        .to_dict(orient="records")
    )

    return report



def main():

    print("開始下載食藥署資料...")

    raw_data = download_data()

    print("原始資料筆數：", len(raw_data))

    df = clean_data(raw_data)

    # 台灣時區蒐集時間
    from datetime import datetime, timezone, timedelta

    collected_at = datetime.now(
        timezone(timedelta(hours=8))
    ).isoformat(timespec="seconds")

    # 建立正式 12 欄資料
    final_df = pd.DataFrame({
        "case_id": df["來源識別碼"],
        "batch_id": "",
        "agency": "衛生福利部食品藥物管理署",
        "region": df["產地"],
        "announcement_date": df["發布日期_標準化"].dt.strftime("%Y-%m-%d"),
        "announcement_type": "不符合食品資訊",
        "title": df["主旨"],
        "violation_type": df["原因"],
        "content": df.apply(
            lambda row: "\n".join(
                f"{name}：{row[name]}"
                for name in [
                    "進口商名稱",
                    "進口商地址",
                    "檢驗方法",
                    "不合格原因暨檢出量詳細說明",
                    "法規限量標準",
                    "處置情形",
                    "報驗受理日期",
                    "製造廠或出口商名稱",
                    "牌名",
                    "重量",
                    "貨品分類號列"
                ]
                if pd.notna(row[name])
                and str(row[name]).strip()
            ),
            axis=1
        ),
        "source_url": API_URL,
        "attachment_url": df["附圖"],
        "collected_at": collected_at
    })

    # 固定欄位順序
    fields = [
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
        "collected_at"
    ]

    final_df = final_df[fields]

    # 空字串及空值統計
    missing_report = {}

    for column in fields:
        missing_report[column] = int(
            (
                final_df[column].isna()
                | final_df[column].astype(str).str.strip().eq("")
            ).sum()
        )

    # 輸出正式 CSV
    output_file = (
        PROCESSED_DIR / "tfda_2024_2026.csv"
    )

    final_df.to_csv(
        output_file,
        index=False,
        encoding="utf-8-sig"
    )

    # 驗證報告
    report = {
        "source": API_URL,
        "total_records": len(final_df),
        "column_count": len(final_df.columns),
        "columns": fields,
        "yearly_records": (
            final_df["announcement_date"]
            .str[:4]
            .value_counts()
            .sort_index()
            .to_dict()
        ),
        "duplicate_case_id": int(
            final_df["case_id"].duplicated().sum()
        ),
        "missing_values_including_empty": missing_report,
        "collected_at": collected_at
    }

    report_file = REPORT_DIR / "validation_12_columns.json"

    report_file.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    print("\n===== 正式 12 欄轉換完成 =====")
    print("資料筆數：", len(final_df))
    print("欄位數量：", len(final_df.columns))
    print("年度統計：", report["yearly_records"])
    print("重複識別碼：", report["duplicate_case_id"])
    print("各欄位空值：", missing_report)
    print("輸出檔案：", output_file)

if __name__ == "__main__":
    main()