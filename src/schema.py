"""Standard 12-column schema definition and normalization utilities."""

import hashlib
import re
import unicodedata
from datetime import datetime
from urllib.parse import urlparse, unquote

STANDARD_COLUMNS = [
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

START_DATE = "2024-01-01"
END_DATE = "2026-12-31"

VALID_ANNOUNCEMENT_TYPES = {
    "食品抽驗不合格",
    "違規公告",
    "產品回收",
}

AGENCY_MAP = {
    "新北市衛生局": "新北市政府衛生局",
    "新北市政府衛生局": "新北市政府衛生局",
    "臺北市衛生局": "臺北市政府衛生局",
    "台北市衛生局": "臺北市政府衛生局",
    "臺北市政府衛生局": "臺北市政府衛生局",
    "台北市政府衛生局": "臺北市政府衛生局",
}

REGION_MAP = {
    "新北市": "新北市",
    "臺北市": "臺北市",
    "台北市": "臺北市",
}

ANNOUNCEMENT_TYPE_MAP = {
    "抽驗不合格": "食品抽驗不合格",
    "食品抽驗不合格": "食品抽驗不合格",
    "違規公告": "違規公告",
    "產品回收": "產品回收",
}

ANNOUNCEMENT_TYPE_PRIORITY = {
    "食品抽驗不合格": 1,
    "產品回收": 2,
    "違規公告": 3,
}

ATTACHMENT_PLACEHOLDERS = {
    "公告頁未列直接附件",
    "無附件",
    "無",
    "待查",
    "附件待查",
    "多附件待查",
    "nan",
    "None",
}

DATE_PLACEHOLDERS = {
    "公告日待查",
    "公告日期待查",
    "待查",
    "nan",
    "None",
}

FIELD_LIMITS = {
    "case_id": 50,
    "batch_id": 50,
    "agency": 100,
    "region": 50,
    "announcement_type": 100,
    "title": 500,
    "violation_type": 200,
}

# Ordered keyword rules for violation_type classification (judgment-first)
VIOLATION_RULES = [
    (r"違規食品廣告|誇大不實|不實廣告|食品廣告違規|廣告違規|膨風廣告", "食品廣告違規"),
    (r"蘇丹色素|蘇丹紅|蘇丹三號|蘇丹四號|工業用染料|非法添加|非准用著色劑|非准用之著色劑|皂黃|二甲基黃", "非法添加物"),
    (r"苯駢芘", "污染物（苯駢芘）"),
    (r"乃卡巴|Nicarbazin|動物用藥|抗生素|氯黴素|磺胺劑|乙型受體素|瘦肉精|孔雀綠|硝基呋喃", "動物用藥"),
    (r"腸桿菌科|大腸桿菌|沙門氏菌|金黃色葡萄球菌|李斯特菌|微生物|生菌數|衛生標準不符", "微生物"),
    (r"黃麴毒素|赭麴毒素|真菌毒素|橘黴素|棒麴毒素", "真菌毒素"),
    (r"重金屬|(?<!鉛筆)鉛(?:超標|含量|檢出)|鎘(?:超標|含量|檢出)|汞(?:超標|含量|檢出)|砷(?:超標|含量|檢出)", "重金屬"),
    (
        r"農藥殘留|農藥多重殘留|殘留農藥|二硫代胺基甲酸鹽|後市場-農藥|後市場－農藥|"
        r"加保扶|芬普尼|陶斯松|益滅松|普拔克|賜派芬|安丹|理有龍|達滅芬|待克利|撲滅寧|"
        r"普克利|派美尼|滅芬座|賽速安|滅芬農|阿巴汀|氟比來|草殺淨|達特南|賽滅寧|賓克隆|"
        r"因滅汀|阿納寧|剋安勃|賽座滅|納乃得|氟尼胺|撲克拉|派滅芬|祿芬隆|依普同|毆殺斯|"
        r"合賽多|四氯異苯腈|得克利|百克敏|畢達本|芬化利|賽普洛|護汰寧|益達胺",
        "農藥殘留",
    ),
    (
        r"防腐劑|苯甲酸|己二烯酸|去水醋酸|二氧化硫|漂白劑|過氧化氫|殺菌劑|甜味劑|"
        r"環己基|糖精|醋磺內酯鉀|硼酸|著色劑|亞硝酸鹽|順丁烯二酸|食品添加物",
        "食品添加物",
    ),
    (r"標示不符|標示違規|營養標示|有效日期標示|產地標示", "標示違規"),
    (r"食品中毒|食物中毒|地面不潔|衛生缺失|衛生違規|GHP|食品良好衛生規範", "餐飲衛生缺失"),
    (r"中聯|問題油品|問題油脂|油品事件|紅麴|預防性下架|預防性回收|下架回收", "產品預防性下架回收"),
]

# Standard clean mapping for noisy legacy violation_type labels
VIOLATION_LABEL_CLEANUP = {
    "廣告違規": "食品廣告違規",
    "衛生違規": "餐飲衛生缺失",
    "油品下架回收（原因待查）": "產品預防性下架回收",
    "油品下架回收(原因待查)": "產品預防性下架回收",
    "疑似非法添加物（待查）": "非法添加物",
    "疑似非法添加物(待查)": "非法添加物",
    "疑似苯駢芘超標（待查）": "污染物（苯駢芘）",
    "疑似苯駢芘超標(待查)": "污染物（苯駢芘）",
    "污染物(苯駢芘)": "污染物（苯駢芘）",
    "紅麴原料預防性回收": "產品預防性下架回收",
    "疑似食物中毒預防性回收": "產品預防性下架回收",
}


def normalize_text(value: object) -> str:
    """NFKC-normalize and strip whitespace; returns empty string for None/NaN."""
    if value is None:
        return ""
    s = str(value)
    if s.strip().lower() == "nan":
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("\u3000", " ").replace("\u00a0", " ")
    return s.strip()


def clean_cell_text(value: object) -> str:
    """Clean a PDF/table cell: NFKC normalize and collapse internal newlines cleanly."""
    s = normalize_text(value)
    if not s:
        return ""
    # Preserve a space if newline separates two ASCII alphanumeric characters
    s = re.sub(r"(?<=[A-Za-z0-9])\s*[\r\n]+\s*(?=[A-Za-z0-9])", " ", s)
    # Remove remaining internal newlines (e.g., inside CJK company names or addresses)
    s = re.sub(r"[\r\n]+", "", s)
    # Collapse multiple spaces
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def normalize_case_id(case_id: object, fallback_seed: str = "") -> str:
    """Ensure case_id matches ^C[0-9]+$."""
    s = normalize_text(case_id)
    if re.fullmatch(r"C[0-9]+", s):
        return s
    if re.fullmatch(r"[0-9]+", s):
        return "C" + s
    seed = fallback_seed or s or "unknown"
    return "C" + str(int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:15], 16))


def normalize_batch_id(batch_id: object, default_batch: str = "") -> str:
    """Ensure batch_id matches ^B[0-9]{14}$."""
    s = normalize_text(batch_id)
    if re.fullmatch(r"B[0-9]{14}", s):
        return s
    if re.fullmatch(r"[0-9]{14}", s):
        return "B" + s
    if default_batch and re.fullmatch(r"B[0-9]{14}", default_batch):
        return default_batch
    return "B" + datetime.now().strftime("%Y%m%d%H%M%S")


def normalize_agency(agency: object, region: str = "") -> str:
    s = normalize_text(agency)
    if s in AGENCY_MAP:
        return AGENCY_MAP[s]
    if region == "臺北市" or "臺北" in s or "台北" in s:
        return "臺北市政府衛生局"
    if region == "新北市" or "新北" in s:
        return "新北市政府衛生局"
    return s


def normalize_region(region: object, agency: str = "") -> str:
    s = normalize_text(region)
    if s in REGION_MAP:
        return REGION_MAP[s]
    if "臺北" in agency or "台北" in agency:
        return "臺北市"
    if "新北" in agency:
        return "新北市"
    return s


def normalize_date(value: object) -> str:
    """Normalize various date formats (YYYY/M/D, YYYY-MM-DD, ROC YYY年M月D日, PDF D:YYYYMMDD...) to YYYY-MM-DD."""
    s = normalize_text(value)
    if not s or s in DATE_PLACEHOLDERS:
        return ""
    # PDF metadata format: D:20261201153245+08'00'
    m_pdf = re.match(r"D:(\d{4})(\d{2})(\d{2})", s)
    if m_pdf:
        y, mo, d = map(int, m_pdf.groups())
        try:
            dt = datetime(y, mo, d).strftime("%Y-%m-%d")
            return dt if START_DATE <= dt <= END_DATE else ""
        except ValueError:
            return ""
    # Pure 8-digit YYYYMMDD
    if re.fullmatch(r"\d{8}", s):
        s = f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    m = re.search(r"(\d{3,4})[年./-](\d{1,2})[月./-](\d{1,2})", s)
    if not m:
        return ""
    y, mo, d = map(int, m.groups())
    if y < 1911:
        y += 1911
    try:
        dt = datetime(y, mo, d).strftime("%Y-%m-%d")
        return dt if START_DATE <= dt <= END_DATE else ""
    except ValueError:
        return ""


def normalize_collected_at(value: object, fallback: str = "") -> str:
    """Normalize collected_at to YYYY-MM-DD HH:MM:SS."""
    s = normalize_text(value)
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return fallback or datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_announcement_type(value: object) -> str:
    s = normalize_text(value)
    return ANNOUNCEMENT_TYPE_MAP.get(s, s)


def normalize_url(value: object, allow_empty: bool = True) -> str:
    s = normalize_text(value)
    if not s or s in ATTACHMENT_PLACEHOLDERS:
        return "" if allow_empty else s
    # If multiple URLs were joined by " | ", keep the first valid HTTP(S) URL
    if " | " in s:
        parts = [p.strip() for p in s.split(" | ") if p.strip()]
        for p in parts:
            if is_valid_url(p):
                return p
    return s


def is_valid_url(url: str) -> bool:
    if not url:
        return False
    try:
        u = urlparse(url)
        return u.scheme in {"http", "https"} and bool(u.hostname)
    except ValueError:
        return False


def canonical_url_key(url: str) -> str:
    return unquote(url or "").split("#")[0].rstrip("/")


def classify_violation_type(title: str, content: str, existing: str = "") -> str:
    """Determine standardized violation_type from title, content, and existing label."""
    existing_clean = normalize_text(existing)
    if existing_clean in VIOLATION_LABEL_CLEANUP:
        existing_clean = VIOLATION_LABEL_CLEANUP[existing_clean]

    # If existing is already clean and has no "待查" / "待確認", keep it unless empty
    if existing_clean and not re.search(r"待查|待確認|原因不明", existing_clean):
        return existing_clean

    t = normalize_text(title)
    b = normalize_text(content)

    # Check multi-violation seasonal inspection news (e.g., 清明/春節)
    if ("清明" in t or "春節" in t) and "檢出農藥" in b and re.search(r"檢出二氧化硫|檢出防腐劑", b):
        return "農藥殘留、食品添加物"

    # Match against judgment-oriented text first (avoid routine test-list false positives)
    matched = []
    # For PDF table lines, title + content is concise and specific
    search_text = f"{t}\n{b}"
    for pattern, label in VIOLATION_RULES:
        if re.search(pattern, search_text, re.I):
            if label not in matched:
                matched.append(label)
            # Stop early for high-specificity single-issue categories
            if label in {"食品廣告違規", "非法添加物", "污染物（苯駢芘）", "餐飲衛生缺失"}:
                return label

    if matched:
        # Remove generic fallback if specific chemical/microbial violation matched
        specific = [m for m in matched if m != "產品預防性下架回收"]
        if specific:
            return "、".join(specific[:3])
        return matched[0]

    return existing_clean or "其他違規"


def normalize_record(raw: dict, default_batch: str = "") -> dict:
    """Transform any raw record dict into the standardized 12-column schema."""
    region = normalize_region(raw.get("region"), str(raw.get("agency") or ""))
    agency = normalize_agency(raw.get("agency"), region)
    title = normalize_text(raw.get("title"))
    source_url = normalize_url(raw.get("source_url"), allow_empty=False)
    attachment_url = normalize_url(raw.get("attachment_url"), allow_empty=True)

    # Fix legacy NTPC records where source_url was OpenData portal and attachment_url was article page
    if (
        region == "新北市"
        and "data.ntpc.gov.tw/datasets/" in source_url
        and "health.ntpc.gov.tw/article/" in attachment_url
    ):
        source_url = attachment_url
        attachment_url = ""

    ann_type = normalize_announcement_type(raw.get("announcement_type"))
    ann_date = normalize_date(raw.get("announcement_date"))
    content = normalize_text(raw.get("content"))
    violation_type = classify_violation_type(title, content, raw.get("violation_type") or "")
    case_id = normalize_case_id(
        raw.get("case_id"),
        fallback_seed=f"{canonical_url_key(source_url)}|{title}",
    )
    batch_id = normalize_batch_id(raw.get("batch_id"), default_batch=default_batch)
    collected_at = normalize_collected_at(raw.get("collected_at"))

    return {
        "case_id": case_id,
        "batch_id": batch_id,
        "agency": agency,
        "region": region,
        "announcement_date": ann_date,
        "announcement_type": ann_type,
        "title": title,
        "violation_type": violation_type,
        "content": content,
        "source_url": source_url,
        "attachment_url": attachment_url,
        "collected_at": collected_at,
    }
