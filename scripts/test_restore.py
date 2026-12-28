
import os
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

TABLE_NAME = "food_safety_cases"

PRIMARY_URL = os.getenv("PRIMARY_SUPABASE_URL")
PRIMARY_KEY = os.getenv("PRIMARY_SUPABASE_KEY")

BACKUP_URL = os.getenv("BACKUP_SUPABASE_URL")
BACKUP_KEY = os.getenv("BACKUP_SUPABASE_KEY")


def main():
    print("========== 安全資料還原測試 ==========")

    # 1. 檢查環境設定
    if not all([PRIMARY_URL, PRIMARY_KEY, BACKUP_URL, BACKUP_KEY]):
        print("ERROR：主資料庫或備援資料庫設定不完整")
        return

    try:
        # 2. 建立兩個資料庫連線
        primary = create_client(PRIMARY_URL, PRIMARY_KEY)
        backup = create_client(BACKUP_URL, BACKUP_KEY)

        print("主資料庫與備援資料庫連線成功")

        # 3. 從備援資料庫讀取一筆完整資料
        backup_response = (
            backup.table(TABLE_NAME)
            .select("*")
            .order("case_id")
            .limit(1)
            .execute()
        )

        backup_records = backup_response.data or []

        if not backup_records:
            print("ERROR：備援資料庫沒有可還原的資料")
            return

        restore_record = backup_records[0]
        case_id = restore_record["case_id"]

        print("\n========== 備援資料讀取 ==========")
        print("準備還原 case_id：", case_id)
        print("資料標題：", restore_record.get("title"))

        # 4. 檢查主資料庫是否已有相同紀錄
        primary_response = (
            primary.table(TABLE_NAME)
            .select("*")
            .eq("case_id", case_id)
            .limit(1)
            .execute()
        )

        primary_records = primary_response.data or []

        if primary_records:
            primary_record = primary_records[0]

            # 如果資料不同，停止，避免覆蓋正式資料
            if primary_record != restore_record:
                print("\nERROR：主資料庫與備援資料庫內容不同")
                print("為避免覆蓋正式資料，本次還原已停止")
                return

            print("\n主資料庫已有此筆資料")
            print("內容完全一致，允許進行安全 Upsert")

        else:
            print("\n主資料庫缺少此筆資料")
            print("準備從備援資料庫還原")

        # 5. 將備援資料 Upsert 回主資料庫
        primary.table(TABLE_NAME).upsert(
            restore_record,
            on_conflict="case_id"
        ).execute()

        print("\n已將備援資料寫入主資料庫")

        # 6. 再次讀取主資料庫，確認還原結果
        verify_response = (
            primary.table(TABLE_NAME)
            .select("*")
            .eq("case_id", case_id)
            .limit(1)
            .execute()
        )

        verify_records = verify_response.data or []

        if not verify_records:
            print("ERROR：還原後仍然找不到資料")
            return

        if verify_records[0] == restore_record:
            print("\n========== 還原測試結果 ==========")
            print("備援資料庫：資料讀取成功")
            print("主資料庫：資料寫入成功")
            print("還原後內容：完全一致")
            print("\nSUCCESS：安全資料還原測試成功")
        else:
            print("ERROR：還原後資料內容不一致")

    except Exception as e:
        print("\nERROR：還原測試發生錯誤")
        print(e)


if __name__ == "__main__":
    main()
