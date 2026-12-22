# 食安公告 API

使用 Python 3.11 以上版本，在解壓縮的目錄執行

    python -m pip install -r requirements.txt
    python -m uvicorn main:app

開啟 http://127.0.0.1:8000/docs，選擇端點後按 Try it out 和 Execute。

三個 GET 端點都支援 q（搜尋標題、內文、違規類型、機關）、region（完整地區名，台與臺通用）、category（單一完整類型）、start_date 和 end_date（公告日期，YYYY-MM-DD，含起迄日）。多條件須同時符合。

- /food/violations?q=農藥&region=台北市&page=1&size=10 回傳完整公告，最新在前。預設每頁 20 筆，最多 100 筆。
- /food/categories?start_date=2025-01-01&end_date=2025-12-31 回傳公告數 total 與各類公告數 categories。依頓號拆分類型，多類公告會分別計入各類，所以加總可能高於 total。
- /food/trend?category=農藥殘留 回傳第一筆至最後一筆符合條件的公告之間各月筆數 monthly，中間缺月補零。無結果時回傳空陣列。每筆公告只算一次。

## 更新提醒

第一次呼叫 /food/trend 時保存 version，此時 has_updates 為 false。前端定期用同樣篩選條件加上 version 參數重查。符合條件的資料新增、修改或刪除時，has_updates 會變成 true。顯示 reminder 後保存新版本碼，避免重複提醒。

服務每次查詢讀取同目錄的 food_safety_cases_unified.csv。更新時請以相同格式的完整檔案替換，無需重啟。沒有自動抓取政府網站資料或主動推播。
