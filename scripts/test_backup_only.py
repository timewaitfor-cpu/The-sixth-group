
import os
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

BACKUP_URL = os.getenv("BACKUP_SUPABASE_URL")
BACKUP_KEY = os.getenv("BACKUP_SUPABASE_KEY")

TABLE_NAME = "food_safety_cases"

def main():
    print("========== 備援資料庫獨立測試 ==========")

    backup = create_client(
        BACKUP_URL,
        BACKUP_KEY
    )

    response = (
        backup.table(TABLE_NAME)
        .select(
            "case_id, title, region, announcement_date"
        )
        .order("case_id")
        .limit(5)
        .execute()
    )

    records = response.data or []

    print("備援資料庫連線成功")
    print("成功讀取筆數：", len(records))

    for index, row in enumerate(records, 1):
        print(f"\n第 {index} 筆")
        print("case_id：", row["case_id"])
        print("title：", row["title"])
        print("region：", row["region"])
        print("announcement_date：", row["announcement_date"])

    if records:
        print("\nSUCCESS：備援資料庫可以獨立讀取資料")
    else:
        print("\nWARNING：目前沒有讀取到資料")

if __name__ == "__main__":
    main()
