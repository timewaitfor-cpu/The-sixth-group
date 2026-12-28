
import os
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

TABLE_NAME = "food_safety_cases"

# 讀取目前要使用的資料庫
ACTIVE_DB = os.getenv("ACTIVE_DB", "primary").strip().lower()

DATABASES = {
    "primary": {
        "name": "主資料庫",
        "url": os.getenv("PRIMARY_SUPABASE_URL"),
        "key": os.getenv("PRIMARY_SUPABASE_KEY"),
    },
    "backup": {
        "name": "備援資料庫",
        "url": os.getenv("BACKUP_SUPABASE_URL"),
        "key": os.getenv("BACKUP_SUPABASE_KEY"),
    },
}


def main():
    print("========== 人工故障切換測試 ==========")

    if ACTIVE_DB not in DATABASES:
        print("ERROR：資料庫設定錯誤")
        print("請設定 ACTIVE_DB=primary 或 backup")
        return

    db = DATABASES[ACTIVE_DB]

    print("目前選擇資料庫：", db["name"])

    if not db["url"] or not db["key"]:
        print("ERROR：資料庫 URL 或 KEY 尚未設定")
        return

    try:
        client = create_client(db["url"], db["key"])

        response = (
            client.table(TABLE_NAME)
            .select("case_id, title, region, announcement_date")
            .order("case_id")
            .limit(5)
            .execute()
        )

        records = response.data or []

        print("資料庫連線成功")
        print("成功讀取筆數：", len(records))

        for index, row in enumerate(records, 1):
            print(f"\n第 {index} 筆")
            print("case_id：", row["case_id"])
            print("title：", row["title"])
            print("region：", row["region"])
            print("announcement_date：", row["announcement_date"])

        if records:
            print("\nSUCCESS：人工切換測試成功")
            print("目前由", db["name"], "提供資料")
        else:
            print("\nWARNING：資料庫連線成功，但沒有讀取到資料")

    except Exception as e:
        print("\nERROR：資料庫讀取失敗")
        print(e)


if __name__ == "__main__":
    main()
