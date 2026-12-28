
import os
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

# ==============================
# 1. 讀取主資料庫與備援資料庫設定
# ==============================

PRIMARY_URL = os.getenv("PRIMARY_SUPABASE_URL")
PRIMARY_KEY = os.getenv("PRIMARY_SUPABASE_KEY")

BACKUP_URL = os.getenv("BACKUP_SUPABASE_URL")
BACKUP_KEY = os.getenv("BACKUP_SUPABASE_KEY")

TABLE_NAME = "food_safety_cases"
PAGE_SIZE = 500
BATCH_SIZE = 200


def check_config():
    required = {
        "PRIMARY_SUPABASE_URL": PRIMARY_URL,
        "PRIMARY_SUPABASE_KEY": PRIMARY_KEY,
        "BACKUP_SUPABASE_URL": BACKUP_URL,
        "BACKUP_SUPABASE_KEY": BACKUP_KEY,
    }

    missing = [name for name, value in required.items() if not value]

    if missing:
        raise ValueError(
            "缺少環境設定：" + ", ".join(missing)
        )


# ==============================
# 2. 建立資料庫連線
# ==============================

def main():
    check_config()
    print("主資料庫 URL：", PRIMARY_URL)
    print("備援資料庫 URL：", BACKUP_URL)
    print("主資料庫 Key：", "已設定" if PRIMARY_KEY else "未設定")
    print("備援資料庫 Key：", "已設定" if BACKUP_KEY else "未設定")
    primary = create_client(PRIMARY_URL, PRIMARY_KEY)
    backup = create_client(BACKUP_URL, BACKUP_KEY)

    print("主資料庫與備援資料庫連線設定完成")

    # ==============================
    # 3. 讀取主資料庫資料
    # ==============================

    offset = 0
    total_synced = 0

    while True:
        response = (
            primary.table(TABLE_NAME)
            .select("*")
            .order("case_id")
            .range(offset, offset + PAGE_SIZE - 1)
            .execute()
        )

        rows = response.data or []

        if not rows:
            break

        # ==============================
        # 4. 分批同步到備援資料庫
        # ==============================

        for start in range(0, len(rows), BATCH_SIZE):
            batch = rows[start:start + BATCH_SIZE]

            backup.table(TABLE_NAME).upsert(
                batch,
                on_conflict="case_id"
            ).execute()

            total_synced += len(batch)

        print(f"已同步 {total_synced} 筆資料")

        if len(rows) < PAGE_SIZE:
            break

        offset += PAGE_SIZE

    # ==============================
    # 5. 比較兩邊資料筆數
    # ==============================

    primary_count = (
        primary.table(TABLE_NAME)
        .select("case_id", count="exact")
        .limit(1)
        .execute()
        .count
    )

    backup_count = (
        backup.table(TABLE_NAME)
        .select("case_id", count="exact")
        .limit(1)
        .execute()
        .count
    )

    print("\n========== 同步結果 ==========")
    print(f"主資料庫筆數：{primary_count}")
    print(f"備援資料庫筆數：{backup_count}")
    print(f"本次同步筆數：{total_synced}")

    if primary_count == backup_count:
        print("筆數一致，請再進行資料內容比對")
    else:
        print("警告：兩邊筆數不一致，請檢查同步狀態")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("同步失敗：", error)
        raise
