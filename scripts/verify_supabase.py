
import os
import json
from dotenv import load_dotenv
from supabase import create_client

# ==========================================
# TFDA 主資料庫與備援資料庫
# 資料內容一致性驗證
# ==========================================

load_dotenv()

PRIMARY_URL = os.getenv("PRIMARY_SUPABASE_URL")
PRIMARY_KEY = os.getenv("PRIMARY_SUPABASE_KEY")

BACKUP_URL = os.getenv("BACKUP_SUPABASE_URL")
BACKUP_KEY = os.getenv("BACKUP_SUPABASE_KEY")

TABLE_NAME = "food_safety_cases"
PAGE_SIZE = 500

# 需要比對的 12 個欄位
COLUMNS = [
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
    "collected_at",
]


def check_config():
    required = [
        PRIMARY_URL,
        PRIMARY_KEY,
        BACKUP_URL,
        BACKUP_KEY,
    ]

    if not all(required):
        raise ValueError(
            "請檢查 .env，主資料庫或備援資料庫設定不完整"
        )

    if PRIMARY_URL.rstrip("/") == BACKUP_URL.rstrip("/"):
        raise ValueError("主資料庫與備援資料庫 URL 相同")


def get_all_records(client, database_name):
    print(f"\n正在讀取{database_name}資料...")

    all_records = []
    offset = 0

    while True:
        response = (
            client.table(TABLE_NAME)
            .select("*")
            .order("case_id")
            .range(offset, offset + PAGE_SIZE - 1)
            .execute()
        )

        records = response.data or []

        if not records:
            break

        all_records.extend(records)

        print(f"{database_name}已讀取：{len(all_records)} 筆")

        if len(records) < PAGE_SIZE:
            break

        offset += PAGE_SIZE

    return all_records


def normalize_value(value):
    # 將 JSON 欄位轉成固定格式，方便比較
    if isinstance(value, (dict, list)):
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":")
        )

    return value


def compare_records(primary_records, backup_records):
    print("\n========== 開始比對資料 ==========")

    primary_map = {
        row["case_id"]: row
        for row in primary_records
    }

    backup_map = {
        row["case_id"]: row
        for row in backup_records
    }

    primary_ids = set(primary_map.keys())
    backup_ids = set(backup_map.keys())

    missing_in_backup = primary_ids - backup_ids
    extra_in_backup = backup_ids - primary_ids

    different_records = []

    common_ids = primary_ids & backup_ids

    for case_id in sorted(common_ids):
        primary_row = primary_map[case_id]
        backup_row = backup_map[case_id]

        different_columns = []

        for column in COLUMNS:
            primary_value = normalize_value(
                primary_row.get(column)
            )

            backup_value = normalize_value(
                backup_row.get(column)
            )

            if primary_value != backup_value:
                different_columns.append(column)

        if different_columns:
            different_records.append({
                "case_id": case_id,
                "different_columns": different_columns
            })

    # ======================================
    # 驗證報告
    # ======================================

    print("\n========== 驗證結果 ==========")

    print(f"主資料庫筆數：{len(primary_records)}")
    print(f"備援資料庫筆數：{len(backup_records)}")
    print(f"共同 case_id 數量：{len(common_ids)}")

    print(
        f"備援缺少資料：{len(missing_in_backup)} 筆"
    )

    print(
        f"備援多出資料：{len(extra_in_backup)} 筆"
    )

    print(
        f"內容不同的紀錄：{len(different_records)} 筆"
    )

    if missing_in_backup:
        print("\n備援缺少的 case_id（最多顯示 10 筆）：")
        for case_id in sorted(missing_in_backup)[:10]:
            print(case_id)

    if extra_in_backup:
        print("\n備援多出的 case_id（最多顯示 10 筆）：")
        for case_id in sorted(extra_in_backup)[:10]:
            print(case_id)

    if different_records:
        print("\n內容不同的紀錄（最多顯示 10 筆）：")

        for item in different_records[:10]:
            print(
                "case_id:",
                item["case_id"],
                "不同欄位:",
                ", ".join(item["different_columns"])
            )

    # ======================================
    # 最終判定
    # ======================================

    success = (
        len(primary_records) == len(backup_records)
        and not missing_in_backup
        and not extra_in_backup
        and not different_records
    )

    print("\n========== 最終判定 ==========")

    if success:
        print("SUCCESS：主資料庫與備援資料庫內容完全一致")
    else:
        print("FAILED：兩個資料庫仍存在資料差異")
        print("請先修正差異，再重新執行驗證")

    return success


def main():
    print("===================================")
    print("TFDA 資料庫內容一致性驗證")
    print("===================================")

    check_config()

    primary = create_client(
        PRIMARY_URL,
        PRIMARY_KEY
    )

    backup = create_client(
        BACKUP_URL,
        BACKUP_KEY
    )

    primary_records = get_all_records(
        primary,
        "主資料庫"
    )

    backup_records = get_all_records(
        backup,
        "備援資料庫"
    )

    compare_records(
        primary_records,
        backup_records
    )


if __name__ == "__main__":
    try:
        main()

    except Exception as error:
        print("\n驗證失敗：", error)
        raise
