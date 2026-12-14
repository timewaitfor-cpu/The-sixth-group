
import requests
import pandas as pd
import pdfplumber
import re
import time
import hashlib
from bs4 import BeautifulSoup
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin
from io import BytesIO

# ==========================================
# 1. 基本設定
# ==========================================

TAIPEI_URL = (
    "https://health.gov.taipei/News.aspx"
    "?n=8D1F85E4BEFB0396"
    "&sms=72544237BBE4C5F6"
)

NTPC_URL = (
    "https://data.ntpc.gov.tw/datasets/"
    "078cb722-15ac-4e1e-b541-e75bfe0aa440"
)

NTPC_API = (
    "https://data.ntpc.gov.tw/api/datasets/"
    "078cb722-15ac-4e1e-b541-e75bfe0aa440/csv"
)

TZ = timezone(timedelta(hours=8))
NOW = datetime.now(TZ)
BATCH_ID = NOW.strftime("%Y%m%d%H%M%S")

START_DATE = "2024-01-01"
END_DATE = min("2026-12-31", NOW.strftime("%Y-%m-%d"))

session = requests.Session()
session.headers.update({
    "User-Agent": "FoodSafetyResearchCrawler/1.0"
})

records = []
errors = []

# ==========================================
# 2. 統一25個欄位
# ==========================================

COLUMNS = [
    "case_id",
    "event_id",
    "batch_id",
    "agency",
    "region",
    "announcement_date",
    "announcement_type",
    "title",
    "product_name",
    "food_category",
    "company_name",
    "company_address",
    "origin",
    "batch_number",
    "inspection_date",
    "violation_type",
    "inspection_item",
    "detected_value",
    "legal_limit",
    "legal_basis",
    "action_taken",
    "content",
    "source_url",
    "attachment_url",
    "collected_at"
]

# ==========================================
# 3. 網頁請求
# ==========================================

def fetch(url, params=None):
    time.sleep(1.5)
    response = session.get(
        url, params=params, timeout=40
    )
    response.raise_for_status()
    return response


def get_soup(url, params=None):
    response = fetch(url, params)
    return BeautifulSoup(
        response.content, "html.parser"
    )

# ==========================================
# 4. 日期轉換
# ==========================================

def normalize_date(value):
    value = str(value).strip()

    if re.fullmatch(r"\d{8}", value):
        value = (
            value[:4] + "-" +
            value[4:6] + "-" +
            value[6:]
        )

    match = re.search(
        r"(\d{3,4})[年./-](\d{1,2})"
        r"[月./-](\d{1,2})",
        value
    )

    if not match:
        return None

    year, month, day = map(int, match.groups())

    if year < 1911:
        year += 1911

    try:
        return datetime(
            year, month, day
        ).strftime("%Y-%m-%d")
    except ValueError:
        return None


def in_period(date):
    return bool(
        date and START_DATE <= date <= END_DATE
    )

# ==========================================
# 5. 食品違規關鍵字
# ==========================================

VIOLATION_KEYWORDS = {
    "農藥殘留": ["農藥", "農藥殘留"],
    "重金屬": ["重金屬", "鉛", "鎘", "汞"],
    "微生物": [
        "大腸桿菌", "沙門氏菌", "微生物"
    ],
    "食品添加物": [
        "防腐劑", "甜味劑", "漂白劑",
        "苯甲酸", "己二烯酸"
    ],
    "動物用藥": ["動物用藥", "抗生素"],
    "真菌毒素": ["黃麴毒素", "赭麴毒素"],
    "標示違規": ["標示不符", "標示違規"],
    "廣告違規": ["不實廣告", "誇大不實"],
    "衛生違規": ["衛生缺失", "衛生違規"],
    "非法添加物": ["蘇丹紅", "非法添加"]
}

FOOD_CATEGORIES = {
    "蔬果": ["蔬菜", "水果", "蔬果"],
    "肉品": ["豬肉", "牛肉", "雞肉", "禽畜"],
    "水產品": ["水產", "魚類", "蝦"],
    "乳製品": ["牛奶", "乳品", "乳製品"],
    "飲料": ["飲料", "飲用水", "咖啡"],
    "加工食品": ["豆製品", "糕餅", "速食麵"],
    "食品添加物": ["食品添加物"]
}


def classify(text, mapping):
    result = [
        category
        for category, words in mapping.items()
        if any(word in text for word in words)
    ]
    return "、".join(result) if result else None


def announcement_type(text):
    # 排除零件不合格等否定語句
    text = re.sub(
        r"(?:不合格(?:件數|數量)?[：:\s]*0\s*[件項]?"
        r"|0\s*[件項]\s*不合格"
        r"|無不合格|未發現不合格"
        r"|未發現違規|無違規)",
        "",
        text
    )

    if re.search(
        r"全數合格|均符合規定|均合格",
        text
    ) and not re.search(
        r"[1-9]\d*\s*[件項].{0,8}不合格",
        text
    ):
        return None

    if re.search(
        r"已回收|辦理回收|命.{0,12}回收|回收下架",
        text
    ):
        return "產品回收"

    if re.search(
        r"不合格|超出標準|超過容許量|檢出超標",
        text
    ):
        return "抽驗不合格"

    if re.search(
        r"違規|違反食品安全|依法裁處",
        text
    ):
        return "違規公告"

    return None


def excluded_title(title):
    nonfood = [
        "藥品", "化粧品", "化妝品",
        "醫療器材", "食品容器具"
    ]
    # 混合食藥粧公告先排除，避免混入非食品
    return (
        any(word in title for word in nonfood)
        or "食藥粧" in title
    )

# ==========================================
# 6. 附件解析
# ==========================================

def read_attachment(url):
    response = fetch(url)
    data = response.content

    if data.startswith(b"%PDF"):
        texts = []

        with pdfplumber.open(BytesIO(data)) as pdf:
            for page in pdf.pages:
                texts.append(page.extract_text() or "")

        text = "\n".join(texts)

        if not text.strip():
            raise ValueError("PDF可能為掃描影像")

        return text

    if data.startswith(b"PK") or url.lower().endswith(
        (".xlsx", ".xls")
    ):
        sheets = pd.read_excel(
            BytesIO(data), sheet_name=None,
            header=None
        )

        return "\n".join(
            df.fillna("").to_csv(
                index=False, header=False
            )
            for df in sheets.values()
        )

    soup = BeautifulSoup(data, "html.parser")
    return soup.get_text("\n", strip=True)

# ==========================================
# 7. 建立統一資料紀錄
# ==========================================

def stable_id(value):
    return int(
        hashlib.sha256(
            value.encode("utf-8")
        ).hexdigest()[:15], 16
    )


def create_record(
    agency, region, title, date,
    content, source_url, attachment_url=None
):
    row = dict.fromkeys(COLUMNS, None)

    text = title + "\n" + content
    kind = announcement_type(text)

    if not kind:
        return None

    row.update({
        "case_id": stable_id(
            source_url + "|" + (attachment_url or "")
        ),
        "event_id": None,
        "batch_id": BATCH_ID,
        "agency": agency,
        "region": region,
        "announcement_date": date,
        "announcement_type": kind,
        "title": title,
        "food_category": classify(
            title, FOOD_CATEGORIES
        ),
        "violation_type": classify(
            text, VIOLATION_KEYWORDS
        ),
        "content": content,
        "source_url": source_url,
        "attachment_url": attachment_url,
        "collected_at": datetime.now(TZ).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    })

    return row

# ==========================================
# 8. 臺北市衛生局爬蟲
# ==========================================

def crawl_taipei(max_pages=30):
    seen = set()

    for page in range(1, max_pages + 1):

        print(f"臺北市：第 {page} 頁")

        soup = get_soup(
            TAIPEI_URL,
            params={"page": page, "PageSize": 20}
        )

        found = 0
        older = False

        for tr in soup.select("tr"):
            cells = tr.find_all("td")
            link = tr.select_one(
                'a[href*="News_Content.aspx"]'
            )

            if not link or not cells:
                continue

            title = link.get_text(strip=True)
            date = normalize_date(
                cells[-1].get_text(strip=True)
            )

            if not date:
                continue

            if date < START_DATE:
                older = True
                continue

            if not in_period(date):
                continue

            url = urljoin(TAIPEI_URL, link["href"])

            if url in seen:
                continue

            seen.add(url)
            found += 1

            if excluded_title(title):
                continue

            try:
                detail = get_soup(url)

                body = detail.select_one(
                    ".area-essay, "
                    ".area-editor, "
                    "article"
                )

                if body is None:
                    raise ValueError("找不到公告正文")

                content = body.get_text(
                    "\n", strip=True
                )

                attachments = []

                for a in detail.select("a[href]"):
                    href = a["href"]
                    label = a.get_text(strip=True)

                    if (
                        ".pdf" in href.lower()
                        or ".xlsx" in href.lower()
                        or "不合格名冊" in label
                        or "抽驗名冊" in label
                    ):
                        attachments.append(
                            urljoin(url, href)
                        )

                attachments = list(
                    dict.fromkeys(attachments)
                )

                texts = [content]

                for attachment in attachments:
                    try:
                        texts.append(
                            read_attachment(attachment)
                        )
                    except Exception as e:
                        errors.append({
                            "url": attachment,
                            "error": str(e)
                        })

                row = create_record(
                    agency="臺北市衛生局",
                    region="臺北市",
                    title=title,
                    date=date,
                    content="\n".join(texts),
                    source_url=url,
                    attachment_url=(
                        " | ".join(attachments)
                        if attachments else None
                    )
                )

                if row:
                    records.append(row)
                    print("取得：", title)

            except Exception as e:
                errors.append({
                    "url": url,
                    "error": str(e)
                })

        if older or found == 0:
            break

# ==========================================
# 9. 新北市衛生局爬蟲
# ==========================================

def crawl_ntpc():

    print("開始下載新北市食品抽驗資料")

    response = fetch(NTPC_API)

    df = pd.read_csv(
        BytesIO(response.content),
        dtype=str,
        encoding="utf-8-sig"
    ).fillna("")

    df.columns = df.columns.str.strip()

    required = {"filename", "domainname"}

    if not required.issubset(df.columns):
        raise ValueError(
            f"API欄位不符：{list(df.columns)}"
        )

    for _, item in df.iterrows():

        title = item["filename"]
        url = item["domainname"].strip()

        if not url.startswith("https://"):
            continue

        if excluded_title(title):
            continue

        # 依檔名年份篩選，不將資料上架日期
        # 誤認為原始公告日期
        year_match = re.search(
            r"(?<!\d)(\d{3,4})\s*年", title
        )

        if year_match:
            year = int(year_match.group(1))

            if year < 1911:
                year += 1911

            if not 2024 <= year <= 2026:
                continue
        else:
            # 無法確認年份，交由人工複核
            errors.append({
                "url": url,
                "error": "檔名年份不明：" + title
            })
            continue

        try:
            content = read_attachment(url)

            row = create_record(
                agency="新北市衛生局",
                region="新北市",
                title=title,
                date=None,
                content=content,
                source_url=NTPC_URL,
                attachment_url=url
            )

            if row:
                records.append(row)
                print("取得：", title)

        except Exception as e:
            errors.append({
                "url": url,
                "error": str(e)
            })

# ==========================================
# 10. 資料清洗與輸出
# ==========================================

def export_data():

    df = pd.DataFrame(records, columns=COLUMNS)

    df = df.drop_duplicates(
        subset=["case_id"]
    )

    df = df.sort_values(
        by=["agency", "announcement_date"],
        ascending=[True, False]
    )

    df.to_csv(
        "food_safety_cases.csv",
        index=False,
        encoding="utf-8-sig"
    )

    df.to_json(
        "food_safety_cases.json",
        orient="records",
        force_ascii=False,
        indent=2
    )

    pd.DataFrame(
        errors, columns=["url", "error"]
    ).to_csv(
        "crawler_errors.csv",
        index=False,
        encoding="utf-8-sig"
    )

    print("\n========== 蒐集結果 ==========")
    print("資料總筆數：", len(df))

    if not df.empty:
        print(df.groupby("agency").size())
        print(df.groupby("announcement_type").size())

    print("錯誤及待複核數：", len(errors))
    print("CSV、JSON輸出完成")

# ==========================================
# 11. 主程式
# ==========================================

if __name__ == "__main__":

    for crawler in [crawl_taipei, crawl_ntpc]:
        try:
            crawler()
        except Exception as e:
            errors.append({
                "url": crawler.__name__,
                "error": str(e)
            })

    export_data()
