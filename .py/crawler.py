VERSION = "V13"
import requests
import pandas as pd
import pdfplumber
import re
import time
import hashlib
from pathlib import Path
import shutil
import json
import unicodedata
from urllib.parse import urlparse
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin
from io import BytesIO

# ==========================================
# 1. 基本設定
# ==========================================

NTPC_URL = "https://data.ntpc.gov.tw/datasets/" "078cb722-15ac-4e1e-b541-e75bfe0aa440"

NTPC_API = (
    "https://data.ntpc.gov.tw/api/datasets/" "078cb722-15ac-4e1e-b541-e75bfe0aa440/csv"
)

TZ = timezone(timedelta(hours=8))
NOW = datetime.now(TZ)
BATCH_ID = "B" + NOW.strftime("%Y%m%d%H%M%S")

START_DATE = "2024-01-01"
END_DATE = min("2026-12-31", NOW.strftime("%Y-%m-%d"))

session = requests.Session()
session.headers.update({"User-Agent": "FoodSafetyResearchCrawler/1.0"})

session.mount(
    "https://",
    HTTPAdapter(
        max_retries=Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET"],
        )
    ),
)

OUT = Path("output") / BATCH_ID
RAW = OUT / "raw_data"

manifest = []
CACHE = {}
ocr_stats = {"attempted": 0, "success": 0, "failed": 0}
metadata = []
index_status = []
visited = set()
details = []
records = []
errors = []

# ==========================================
# 2. 統一12個欄位
# ==========================================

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

# ==========================================
# 3. 網頁請求
# ==========================================


def fetch_once(url, params=None):
    cached = CACHE.get((url, tuple(sorted((params or {}).items()))))
    if cached:
        old, final = cached
        response = requests.Response()
        response.status_code = 200
        response.url = final
        response._content = old.read_bytes()
        if old.suffix == ".csv":
            response.headers["Content-Type"] = "text/csv"
    else:
        time.sleep(0.6)
        response = session.get(url, params=params, timeout=40)
    response.raise_for_status()
    data = response.content
    digest = hashlib.sha256(data).hexdigest()
    suffix = (
        ".pdf"
        if data.startswith(b"%PDF")
        else (
            ".xlsx"
            if data.startswith(b"PK")
            else (
                ".xls"
                if data.startswith(b"\xd0\xcf\x11\xe0")
                else (
                    ".csv"
                    if "csv" in response.headers.get("Content-Type", "").lower()
                    else ".bin"
                )
            )
        )
    )
    path = RAW / (digest + suffix)
    path.write_bytes(data)
    manifest.append(
        {
            "requested_url": url,
            "url": response.url,
            "file": str(path.relative_to(OUT)),
            "sha256": digest,
            "params": params or {},
        }
    )
    return response


OFFICIAL_HOSTS = {
    "www.health.ntpc.gov.tw",
    "health.ntpc.gov.tw",
    "foodtracer.health.ntpc.gov.tw",
    "data.ntpc.gov.tw",
}
NEWS = "https://www.health.ntpc.gov.tw/news/"


def fetch(url, params=None):
    from html import unescape

    seen = set()
    for _ in range(8):
        if url in seen:
            raise ValueError("重新導向循環")
        seen.add(url)
        if urlparse(url).hostname not in OFFICIAL_HOSTS or not url.startswith(
            "https://"
        ):
            raise ValueError("非官方網址 " + url)
        response = fetch_once(url, params)
        params = None
        if response.content.startswith((b"%PDF", b"PK", b"\xd0\xcf")):
            return response
        soup = BeautifulSoup(response.content, "html.parser")
        scripts = "\n".join(x.get_text() for x in soup.select("script"))
        match = re.search(
            r"(?:window\.)?location(?:\.href)?\s*=\s*['\"]([^'\"]+)['\"]", scripts
        )
        if not match or (soup.get_text(strip=True) and len(response.content) > 3000):
            return response
        url = urljoin(response.url, unescape(match.group(1)))
        if urlparse(url).hostname not in OFFICIAL_HOSTS:
            raise ValueError("非官方重新導向")
        if urlparse(url).path == "/" or "mode=404" in url:
            raise ValueError("來源導向首頁或404：" + url)
    raise ValueError("重新導向超過上限")


def news_date(soup):
    for tag in soup.select(
        'meta[property="article:published_time"], time[datetime], meta[itemprop="datePublished"]'
    ):
        d = normalize_date(tag.get("content") or tag.get("datetime") or "")
        if d:
            return d
    text = soup.get_text(" ", strip=True)
    m = re.search(
        r"(?:發布日期|發佈日期|公告日期|刊登日期|發布時間|發佈時間)\s*[:：]?\s*(\d{3,4}[年./-]\d{1,2}[月./-]\d{1,2})",
        text,
    )
    return normalize_date(m.group(1)) if m else None


def normalize_date(value):
    value = str(value).strip()

    if re.fullmatch(r"\d{8}", value):
        value = value[:4] + "-" + value[4:6] + "-" + value[6:]

    match = re.search(r"(\d{3,4})[年./-](\d{1,2})" r"[月./-](\d{1,2})", value)

    if not match:
        return None

    year, month, day = map(int, match.groups())

    if year < 1911:
        year += 1911

    try:
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return None


def in_period(date):
    return bool(date and START_DATE <= date <= END_DATE)


# ==========================================
# 5. 食品違規關鍵字
# ==========================================

VIOLATION_KEYWORDS = {
    "農藥殘留": ["農藥", "農藥殘留"],
    "重金屬": ["重金屬", "鉛", "鎘", "汞"],
    "微生物": ["大腸桿菌", "沙門氏菌", "微生物"],
    "食品添加物": ["防腐劑", "甜味劑", "漂白劑", "苯甲酸", "己二烯酸"],
    "動物用藥": ["動物用藥", "抗生素"],
    "真菌毒素": ["黃麴毒素", "赭麴毒素"],
    "標示違規": ["標示不符", "標示違規"],
    "廣告違規": ["不實廣告", "誇大不實"],
    "衛生違規": ["衛生缺失", "衛生違規"],
    "非法添加物": ["蘇丹紅", "非法添加"],
}

FOOD_CATEGORIES = {
    "蔬果": ["蔬菜", "水果", "蔬果"],
    "肉品": ["豬肉", "牛肉", "雞肉", "禽畜"],
    "水產品": ["水產", "魚類", "蝦"],
    "乳製品": ["牛奶", "乳品", "乳製品"],
    "飲料": ["飲料", "飲用水", "咖啡"],
    "加工食品": ["豆製品", "糕餅", "速食麵"],
    "食品添加物": ["食品添加物"],
}


def classify(text, mapping):
    result = [
        category
        for category, words in mapping.items()
        if any(word in text for word in words)
    ]
    return "、".join(result) if result else None


def stable_id(value):
    return "C" + str(int(hashlib.sha256(value.encode("utf-8")).hexdigest()[:15], 16))


def create_record(
    agency,
    region,
    title,
    date,
    content,
    source_url,
    attachment_url=None,
    kind_override=None,
):
    row = dict.fromkeys(COLUMNS, None)

    text = title + "\n" + content
    kind = kind_override

    if not kind:
        return None

    row.update(
        {
            "case_id": stable_id((source_url or "") + "|" + (attachment_url or "")),
            "batch_id": BATCH_ID,
            "agency": agency,
            "region": region,
            "announcement_date": date,
            "announcement_type": kind,
            "title": title,
            "violation_type": classify(text, VIOLATION_KEYWORDS),
            "content": content,
            "source_url": source_url,
            "attachment_url": attachment_url,
            "collected_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        }
    )

    return row


# ==========================================
# 9. 新北市衛生局爬蟲
# ==========================================


# 新北市：只採用明確判定欄位，避免把表頭當成違規。

_OCR = None
ocr_evidence = []
ocr_jobs = []


def scan_pdf(data, url, pages):
    global _OCR
    import pymupdf
    import numpy as np
    from paddleocr import PaddleOCR

    if _OCR is None:
        _OCR = PaddleOCR(
            lang="chinese_cht",
            text_detection_model_name="PP-OCRv5_mobile_det",
            text_recognition_model_name="PP-OCRv5_mobile_rec",
            enable_mkldnn=False,
            device="cpu",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )
    lines = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for i in pages:
            pix = doc[i].get_pixmap(dpi=180, colorspace=pymupdf.csRGB, alpha=False)
            image = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                pix.height, pix.width, 3
            )
            for result in _OCR.predict(image):
                obj = result.json
                obj = obj.get("res", obj)
                boxes = obj.get("rec_boxes", [])
                for j, (text, score) in enumerate(
                    zip(obj.get("rec_texts", []), obj.get("rec_scores", []))
                ):
                    text = str(text)
                    ocr_evidence.append(
                        {
                            "url": url,
                            "page": i + 1,
                            "text": text,
                            "confidence": float(score),
                            "box": (
                                list(map(float, boxes[j])) if j < len(boxes) else None
                            ),
                        }
                    )
                    lines.append(text)
    return lines


def pymupdf_open_count(data):
    import pymupdf

    return pymupdf.open(stream=data, filetype="pdf")


def ocr_rows(items):
    """Conservative spatial matching; ambiguous rows remain review-only."""
    results = []
    for h in items:
        if (
            not h.get("box")
            or h["confidence"] < 0.90
            or not re.fullmatch(
                r"判定(?:結果)?|結果判定|合格與否", re.sub(r"\s+", "", h["text"])
            )
        ):
            continue
        x1, y1, x2, y2 = h["box"]
        for v in items:
            if (
                v["page"] != h["page"]
                or not v.get("box")
                or v["confidence"] < 0.90
                or not re.fullmatch(r"不合格|不符合規定|不符合標準", v["text"].strip())
            ):
                continue
            a, b, c, d = v["box"]
            if b < y2 or not x1 <= (a + c) / 2 <= x2:
                continue
            peers = [
                q
                for q in items
                if q is not v
                and q["page"] == v["page"]
                and q.get("box")
                and q["confidence"] >= 0.90
                and q["box"][2] < a
                and abs((q["box"][1] + q["box"][3] - b - d) / 2)
                <= max(5, (d - b) * 0.45)
                and re.search(r"[\u4e00-\u9fff]", q["text"])
            ]
            if not peers:
                continue
            if any(q["text"].strip() in {"合格", "符合規定"} for q in peers):
                continue
            line = "OCR待複核 第%d頁 | %s | 判定：%s" % (
                v["page"],
                " | ".join(q["text"] for q in sorted(peers, key=lambda q: q["box"][0])),
                v["text"],
            )
            results.append((v["url"], line))
    return list(dict.fromkeys(results))


def parse_tables(tables, url):
    """Separate product-level judgment from individual test judgment."""

    def norm(v):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v or "")))

    bad = re.compile(
        r"(?:不合格|不符合(?:規定|標準)?|超標|違規)(?:[。.]|[（(].*[）)])?"
    )
    out = []
    recognized = False
    for table in tables:
        labels = {}
        food = None
        serial = None
        for row in table:
            cells = [norm(v) for v in row]

            def indices(pattern):
                return [i for i, v in enumerate(cells) if re.fullmatch(pattern, v)]

            names = indices(
                r"抽驗產品(?:名稱)?|抽驗品名|食品名稱|產品名稱|品名|檢體名稱|樣品名稱|抽驗食品|樣品品名|檢體品名"
            )
            items = indices(r"檢驗項目|檢測項目|抽驗項目")
            results = indices(
                r"檢驗結果|檢測結果|抽驗結果|檢出值|檢驗值|檢測值|檢出量|結果值"
            )
            judgments = indices(
                r"判定|判定結果|結果判定|合格與否|符合規定|是否符合規定|總判定|整體判定|檢驗判定|結果"
            )
            if names or (items and (results or judgments)):
                new_labels = {
                    "food": names,
                    "item": items,
                    "result": results,
                    "judge": judgments,
                    "serial": indices(r"序號|編號"),
                }
                if names:
                    labels = new_labels
                else:
                    for k, v in new_labels.items():
                        if v:
                            labels[k] = v
                if not labels:
                    continue
                for k in new_labels:
                    labels.setdefault(k, [])
                food = None
                serial = None
                recognized |= bool(
                    labels["food"] and (labels["result"] or labels["judge"])
                )
                continue
            if not labels:
                continue

            def pick(key):
                return next(
                    (
                        str(row[i]).strip()
                        for i in labels[key]
                        if i < len(row) and norm(row[i])
                    ),
                    None,
                )

            new_serial = pick("serial")
            if new_serial and new_serial != serial:
                food = None
                serial = new_serial
            food = pick("food") or food
            item = pick("item")
            result = pick("result")
            # When a table has explicit pass/fail and measured-value cells,
            # use the value after the individual judgment, not the judgment itself.
            if labels["item"]:
                ic = labels["item"][0]
                for j in range(ic + 1, len(cells) - 1):
                    if (
                        cells[j] in {"合格", "不合格", "符合規定", "不符合規定"}
                        and cells[j + 1]
                    ):
                        result = str(row[j + 1]).strip()
                        break
            # A judgment to the left of the test item is product-level only.
            item_col = labels["item"][0] if labels["item"] else None
            test_cols = [
                i for i in labels["judge"] if item_col is not None and i > item_col
            ]
            overall_cols = [i for i in labels["judge"] if i not in test_cols]

            def fails(cols):
                return any(i < len(cells) and bad.fullmatch(cells[i]) for i in cols)

            test_bad = fails(test_cols) or (
                not test_cols and bool(result and bad.fullmatch(norm(result)))
            )
            # Explicit individual pass takes precedence over product-level failure.
            explicit_pass = any(
                i < len(cells) and cells[i] in {"合格", "符合規定", "符合標準"}
                for i in test_cols
            )
            if item_col is not None:
                trailing = cells[item_col + 1 :]
                if any(v in {"合格", "符合規定", "符合標準"} for v in trailing):
                    explicit_pass = True
                if any(bad.fullmatch(v) for v in trailing) and not explicit_pass:
                    test_bad = True
            if explicit_pass:
                test_bad = False
            overall_bad = fails(overall_cols) or bool(
                item_col is not None and any(bad.fullmatch(v) for v in cells[:item_col])
            )
            if not (test_bad or overall_bad):
                continue
            line = " | ".join(str(c or "") for c in row)
            out.append((url, line))
            details.append(
                {
                    "attachment_url": url,
                    "food_name": food,
                    "inspection_item": item if test_bad else None,
                    "inspection_result": result if test_bad else None,
                    "violation_result": (
                        "不合格" if test_bad else "食品整體不合格（個別項目未確認）"
                    ),
                    "evidence": line,
                }
            )
    return list(dict.fromkeys(out)), recognized


import argparse
from urllib.parse import unquote, urldefrag
from collections import Counter

INDEX = "https://www.health.ntpc.gov.tw/article/食品2026060414"
FOOD = r"食品|食安|餐飲|食材|農藥|食用|食物|蔬果|農產|茶葉|牛奶|乳品|飲料|水產|肉品|辣椒|紅麴|便當|湯圓|餅乾|糕點|保健食|米粉|粄條|食油|醬油"
OTHER = r"藥品|藥物|化[妝粧]品|醫療器材|食藥[粧妝]|食品容器具"
FAIL = r"不合格|不符(?:合)?(?:規定|標準)|超標|超過容許量"
review, excluded, seen, cases = [], [], {}, {}


def canonical(url):
    return unquote(urldefrag(url)[0])


def period(title):
    m = re.search(
        r"(?<!\d)(\d{3,4})年\s*(?:(\d{1,2})月)?", unicodedata.normalize("NFKC", title)
    )
    if not m:
        return None, None
    y = int(m[1])
    if y < 1000:
        y += 1911
    return y, f"{y}-{int(m[2]):02}" if m[2] and 1 <= int(m[2]) <= 12 else None


def entry(source, title, url, date=None):
    y, month = period(title)
    if date:
        y = int(date[:4])
    row = dict(
        source=source,
        title=title,
        url=url,
        year=y,
        report_month=month,
        announcement_date=date,
        status="待解析",
    )
    index_status.append(row)
    if y and not 2024 <= y <= 2026 or date and not in_period(date):
        row["status"] = "期間外"
        excluded.append(row)
    elif not url.startswith("https://") or urlparse(url).hostname not in OFFICIAL_HOSTS:
        row["status"] = "網址待查"
        review.append(row)
    elif canonical(url) in seen:
        row["status"] = "重複網址"
    else:
        seen[canonical(url)] = row


def official():
    url = INDEX
    pages = set()
    while url:
        if url in pages:
            raise ValueError("抽驗分頁循環")
        pages.add(url)
        r = fetch(url)
        soup = BeautifulSoup(r.content, "html.parser")
        links = soup.select('a.title[href*="/article/"]')
        if not links:
            raise ValueError("抽驗索引空白")
        for a in links:
            entry("官網抽驗", a.get_text(strip=True), urljoin(r.url, a["href"]))
        nxt = soup.select_one('a[rel=next],a[title="下一頁"]')
        url = urljoin(r.url, nxt["href"]) if nxt else None


def api():
    data = fetch_once(NTPC_API + "/file").content
    df = pd.read_csv(BytesIO(data), dtype=str, encoding="utf-8-sig").fillna("")
    if df.empty:
        raise ValueError("API 空白")
    df.to_csv(RAW / "api_file_list.csv", index=False, encoding="utf-8-sig")
    for item in df.itertuples():
        entry("API", item.filename, item.domainname.strip())


def news():
    url = NEWS
    pages = set()
    while url:
        r = fetch(url)
        soup = BeautifulSoup(r.content, "html.parser")
        links = soup.select('.entry-title a[href*="/news/"]')
        sig = tuple(a["href"] for a in links)
        if not sig or sig in pages:
            raise ValueError("新聞索引空白或重複 " + url)
        pages.add(sig)
        dates = []
        for a in links:
            box = a.find_parent(class_="entry")
            y = box.select_one(".yymm") if box else None
            md = box.select_one(".date") if box else None
            date = (
                normalize_date(y.get_text(strip=True) + "." + md.get_text(strip=True))
                if y and md
                else None
            )
            dates.append(date)
            entry("新聞", a.get_text(strip=True), urljoin(r.url, a["href"]), date)
        if all(dates) and max(dates) < START_DATE:
            return
        nxt = next(
            (
                a
                for a in soup.select("a.page-link[href]")
                if a.get_text(strip=True) in ("»", "下一頁", ">")
            ),
            None,
        )
        url = urljoin(r.url, nxt["href"]) if nxt else None
        if not url:
            review.append(dict(url=r.url, status="新聞末頁，請核對歷史範圍"))


def classify_news(text):
    kinds = set()
    for line in re.split(r"[。！？；\n]", text):
        if re.search(OTHER, line) or not re.search(FOOD, line):
            continue
        if re.search(
            r"下架回收|回收下架|自主召回|(?:命令|要求|已|啟動|辦理|自主).{0,15}(?:下架|召回|回收)|產品回收公告",
            line,
        ):
            kinds.add("產品回收")
        if re.search(
            r"違反食品安全衛生管理法|依法裁處|處以.{0,12}罰鍰|違規.{0,12}(?:公告|裁罰)|裁罰.{0,10}萬元",
            line,
        ) and not re.search(r"若|倘|如有|將可|最高可", line):
            kinds.add("違規公告")
        if (
            re.search(FAIL, line)
            and re.search(r"抽驗|檢驗|檢出|檢測|農藥|殘留|[1-9]\d*件", line)
            and not re.search(
                r"無不合格|未發現|未檢出|(?<!\d)0件|若|如有|不合格率|並無|沒有不合格",
                line,
            )
        ):
            kinds.add("食品抽驗不合格")
    return kinds


def analyse(row, args):
    articles = row["source"] == "新聞"
    start = row["url"]
    visited = set()
    found = []

    def read(url, depth=0):
        if canonical(url) in visited:
            return
        visited.add(canonical(url))
        if depth > 4:
            raise ValueError("附件層次過深")
        r = fetch(url)
        data = r.content
        target = r.url
        tables = []
        text = ""
        pages = []
        binary = True
        if data.startswith(b"%PDF"):
            with pdfplumber.open(BytesIO(data)) as pdf:
                page_count = len(pdf.pages)
                for i, p in enumerate(pdf.pages):
                    t = p.extract_text() or ""
                    ts = p.extract_tables() or []
                    tables.extend(ts)
                    text += t + "\n"
                    if len(t.strip()) < 40 or (not ts and not articles):
                        pages.append(i)
                    p.close()
        elif data.startswith((b"PK", b"\xd0\xcf\x11\xe0")):
            tables = [
                df.fillna("").values.tolist()
                for df in pd.read_excel(
                    BytesIO(data), header=None, dtype=str, sheet_name=None
                ).values()
            ]
        elif urlparse(target).path.lower().endswith(
            ".csv"
        ) or "text/csv" in r.headers.get("Content-Type", ""):
            tables = [
                pd.read_csv(BytesIO(data), header=None, dtype=str, encoding="utf-8-sig")
                .fillna("")
                .values.tolist()
            ]
        else:
            binary = False
            soup = BeautifulSoup(data, "html.parser")
            if depth and not soup.find(["html", "body", "table", "a"]):
                raise ValueError("附件格式未支援 " + target)
            if not depth:
                row["announcement_date"] = row["announcement_date"] or news_date(soup)
                if row["announcement_date"]:
                    row["year"] = int(row["announcement_date"][:4])
                    if not in_period(row["announcement_date"]):
                        row["status"] = "期間外"
                        excluded.append(row)
                        return
                row["source_url"] = target
            main = (
                soup.select_one("#content,main,.page-content")
                or soup.select_one(".news-content,.article-content,article")
                or soup
            )
            for tag in main.select("script,style,nav,footer,header,.breadcrumb"):
                tag.decompose()
            body = (
                main.select_one(".entry-content,.article-content,.news-content") or main
            )
            text = body.get_text(" ", strip=True)
            if articles and not depth and not text:
                review.append(dict(url=start, status="新聞內文空白"))
            tables = [
                [
                    [c.get_text(strip=True) for c in tr.select("th,td")]
                    for tr in tab.select("tr")
                ]
                for tab in main.select("table")
            ]
            for a in main.select("a[href],iframe[src],embed[src],object[data]"):
                link = urljoin(target, a.get("href") or a.get("src") or a.get("data"))
                if re.search(r"\.(?:jpg|jpeg|gif|webp|png|svg)(?:$|[?#])", link, re.I):
                    if "/archive/news/large/" not in link:
                        review.append(
                            dict(url=link, parent=start, status="圖片需人工辨識")
                        )
                    continue
                if not re.search(
                    r"/archive/|mode=detail|\.(?:pdf|xlsx?|csv|ods|docx?|zip)(?:$|[?#])",
                    link,
                    re.I,
                ):
                    continue
                if urlparse(link).hostname not in OFFICIAL_HOSTS or not link.startswith(
                    "https://"
                ):
                    review.append(dict(url=link, status="外部附件", parent=start))
                    continue
                try:
                    read(link, depth + 1)
                except Exception as e:
                    errors.append(dict(url=link, parent=start, error=str(e)))
        if binary and not text and tables:
            text = "\n".join(
                " ".join(map(str, line)) for table in tables for line in table
            )
        old = len(details)
        evidence, ok = parse_tables(tables, target)
        items = details[old:]
        del details[old:]
        if data.startswith(b"%PDF") and not ok and not articles:
            pages = list(range(page_count))
        if pages:
            ocr_jobs.append(dict(url=target, pages=pages))
            review.append(dict(url=target, status="OCR 待核對", pages=str(pages)))
            if args.ocr:
                try:
                    before = len(ocr_evidence)
                    text += "\n" + "\n".join(scan_pdf(data, target, pages))
                    for _, line in ocr_rows(ocr_evidence[before:]):
                        items.append(
                            dict(
                                attachment_url=target,
                                evidence=line,
                                violation_result="OCR待複核",
                            )
                        )
                    ocr_stats["success"] += 1
                except Exception as e:
                    errors.append(dict(url=target, error=str(e)))
                    ocr_stats["failed"] += 1
                ocr_stats["attempted"] += 1
        if binary and not ok and not articles:
            review.append(dict(url=target, status="表格未辨識"))
        found.append(
            (
                target if binary else None,
                items,
                text,
                hashlib.sha256(data).hexdigest(),
                ok,
            )
        )

    read(start)
    if row["status"] == "期間外":
        return
    if not row["year"]:
        row["status"] = "年份不明"
        review.append(row)
        return
    ids = []
    for attachment, items, text, digest, ok in found:
        context = row["title"] + " " + text
        mixed = bool(re.search(OTHER, context.replace("食品藥物管理科", "")))
        food = not articles or bool(re.search(FOOD, context))
        if mixed:
            review.append(
                dict(url=attachment or start, status="含非食品關鍵字，核對個別產品")
            )
        valid = []
        for d in items:
            line = d.get("evidence", "")
            if (
                re.search(OTHER, line)
                or (mixed or not food)
                and not re.search(FOOD, line)
            ):
                review.append(dict(url=start, status="產品類別待查", evidence=line))
                continue
            valid.append(d)
        kinds = (
            classify_news(context.replace("食品藥物管理科", "")) if articles else set()
        )
        if articles and attachment and not valid:
            # A headline alone must not create another record for every attachment.
            kinds &= classify_news(text)
        if articles and not attachment and any(f[1] for f in found if f[0]):
            kinds.discard("食品抽驗不合格")
        if valid:
            kinds.add("食品抽驗不合格")
        if (
            not kinds
            and re.search(FAIL + "|回收|下架|召回|違規|裁罰", context)
            and (food or articles)
        ):
            review.append(
                dict(url=attachment or start, status="關鍵字需複核", title=row["title"])
            )
        for kind in sorted(kinds):
            key = stable_id((digest if attachment else canonical(start)) + "|" + kind)
            ids.append(key)
            if key in cases:
                continue
            lines = valid if kind == "食品抽驗不合格" else []
            content = "\n".join(d["evidence"] for d in lines) or text
            source = row.get("source_url") or NTPC_URL
            case = create_record(
                "新北市政府衛生局",
                "新北市",
                row["title"],
                row["announcement_date"],
                content,
                source,
                attachment,
                kind,
            )
            case.update(
                case_id=key,
                report_year=row["year"],
                report_month=row["report_month"],
                date_status=(
                    "公告日期" if row["announcement_date"] else "依報告年份，公告日待查"
                ),
                verification=(
                    "待複核"
                    if mixed
                    or not lines
                    or any("OCR" in d["violation_result"] for d in lines)
                    else "表格判定"
                ),
            )
            cases[key] = case
            records.append(case)
            for d in lines:
                d.update(
                    case_id=key,
                    level=(
                        "食品"
                        if not d.get("inspection_item")
                        else (
                            "檢驗群組"
                            if d.get("inspection_result") == "檢出細項"
                            else "檢驗項目"
                        )
                    ),
                )
                details.append(d)
    if ids and not row.get("announcement_date"):
        review.append(dict(url=start, title=row["title"], status="公告日期待查"))
    row["case_ids"] = ",".join(dict.fromkeys(ids))
    row["status"] = "有候選" if ids else "未確認違規"
    if not ids:
        if not articles and not any(f[-1] for f in found):
            review.append(dict(row, status="無可辨識抽驗表格"))
        else:
            excluded.append(row)


def save():
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    counts = Counter((r["source"], r["year"], r["status"]) for r in index_status)
    summary = [
        dict(source=s, year=y, status=k, count=n) for (s, y, k), n in counts.items()
    ]
    files = {
        "food_safety_cases": (
            records,
            COLUMNS + ["report_year", "report_month", "date_status", "verification"],
        ),
        "inspection_details": (
            details,
            [
                "case_id",
                "level",
                "food_name",
                "inspection_item",
                "inspection_result",
                "violation_result",
                "attachment_url",
                "evidence",
            ],
        ),
        "coverage_report": (summary, ["source", "year", "status", "count"]),
        "all_announcements": (
            index_status,
            ["source", "year", "title", "url", "status"],
        ),
        "manual_review": (review, ["url", "status"]),
        "failed_downloads": (errors, ["url", "error"]),
        "excluded_records": (excluded, ["url", "status"]),
    }
    with pd.ExcelWriter(OUT / "food_safety.xlsx", engine="openpyxl") as writer:
        for name, (rows, cols) in files.items():
            df = (
                pd.DataFrame(rows, dtype=object) if rows else pd.DataFrame(columns=cols)
            )
            df.to_csv(OUT / (name + ".csv"), encoding="utf-8-sig", index=False)
            ws = writer.book.create_sheet(name)
            ws.append(list(df.columns))
            for values in (
                df.astype(object).fillna("").itertuples(index=False, name=None)
            ):
                ws.append(
                    [ILLEGAL_CHARACTERS_RE.sub("", str(v))[:32767] for v in values]
                )
                for cell in ws[ws.max_row]:
                    cell.data_type = "s"
                    cell.alignment = Alignment(vertical="top")
            for cell in ws[1]:
                cell.font = Font(color="FFFFFF", bold=True)
                cell.fill = PatternFill("solid", fgColor="126067")
                ws.column_dimensions[cell.column_letter].width = (
                    55
                    if cell.value
                    in [
                        "content",
                        "title",
                        "evidence",
                        "url",
                        "attachment_url",
                        "source_url",
                        "error",
                    ]
                    else 25
                )
            ws.freeze_panes = "B2"
            ws.auto_filter.ref = ws.dimensions
    for name, rows in dict(
        candidate_records=records,
        inspection_details_raw=details,
        attachment_manifest=manifest,
        ocr_jobs=ocr_jobs,
        ocr_evidence=ocr_evidence,
        ocr_stats=ocr_stats,
        crawler_errors=errors,
        index_status=index_status,
    ).items():
        (OUT / (name + ".json")).write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8"
        )
    print(OUT, "候選", len(records), "待核對", len(review), "錯誤", len(errors))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--index-only", action="store_true")
    parser.add_argument("--ocr", action="store_true")
    parser.add_argument("--no-news", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--reuse", type=Path)
    args = parser.parse_args()
    RAW.mkdir(exist_ok=True, parents=True)
    if args.reuse:
        for m in json.loads(
            (args.reuse / "attachment_manifest.json").read_text(encoding="utf8")
        ):
            path = args.reuse / m["file"]
            if (
                path.is_file()
                and hashlib.sha256(path.read_bytes()).hexdigest() == m["sha256"]
                and m["requested_url"] not in (INDEX, NTPC_API + "/file")
                and not re.fullmatch(NEWS + r"(?:\d+/)?", m["requested_url"])
            ):
                CACHE[(m["requested_url"], ())] = (path, m["url"])
    try:
        for task in ([official, api] if args.no_news else [official, api, news]):
            try:
                task()
            except Exception as e:
                errors.append(dict(url=task.__name__, error=str(e)))
            print(task.__name__, len(index_status), flush=True)
        if not args.index_only:
            for i, row in enumerate(list(seen.values())[: args.limit], 1):
                print(i, row["title"], flush=True)
                n = len(errors)
                try:
                    analyse(row, args)
                except Exception as e:
                    errors.append(dict(url=row["url"], error=str(e)))
                if len(errors) > n:
                    row["status"] = "部分失敗" if row.get("case_ids") else "解析失敗"
                    review.append(row)
                if i % 25 == 0:
                    (OUT / "attachment_manifest.json").write_text(
                        json.dumps(manifest), encoding="utf8"
                    )
    finally:
        save()


if __name__ == "__main__":
    main()