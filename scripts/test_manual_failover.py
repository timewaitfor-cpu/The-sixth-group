
import os
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

TABLE_NAME = "food_safety_cases"

def main():
    # 讀取目前指定使用的資料庫
    active_database = os.getenv(
        "ACTIVE_DATABASE", "primary"
    ).strip().lower()

    print("========== 人工故障切換測試 ==========")
    print("目前指定資料庫：", active_database)

    if active_database == "primary":
        db_url = os.getenv("PRIMARY_SUPABASE_URL")
        db_key = os.getenv("PRIMARY_SUPABASE_KEY")
        print("目前使用：主資料庫")

    elif active_database == "backup":
        db_url = os.getenv("BACKUP_SUPABASE_URL")
        db_key = os.getenv("BACKUP_SUPABASE_KEY")
        print("目前使用：備援資料庫")

    else:
        print("ERROR：ACTIVE_DATABASE 設定錯誤")
        print("請設定為 primary 或 backup")
        return

    if not db_url or not db_key:
        print("ERROR：資料庫 URL 或 Key 尚未設定")
        return

    try:
        db = create_client(db_url, db_key)

        response = (
            db.table(TABLE_NAME)
            .select("case_id, title, region, announcement_date")
            .order("case_id")
            .limit(5)
            .execute()
        )

        records = response.data or []

        print("\n資料庫連線成功")
        print("成功讀取筆數：", len(records))

        for index, row in enumerate(records, 1):
            print(f"\n第 {index} 筆")
            print("case_id：", row["case_id"])
            print("title：", row["title"])
            print("region：", row["region"])
            print("announcement_date：", row["announcement_date"])

        if records:
            print("\nSUCCESS：人工切換讀取測試成功")
        else:
            print("\nWARNING：資料庫沒有讀取到資料")

    except Exception as error:
        print("\nERROR：資料庫讀取失敗")
        print(error)


if __name__ == "__main__":
    main()
