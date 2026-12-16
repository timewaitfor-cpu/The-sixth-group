"""Taipei City Department of Health (臺北市政府衛生局) food safety crawler.

Outputs records conforming directly to the unified 12-column schema.
"""

import re
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Dict, List, Optional
from urllib.parse import urljoin

import pandas as pd
import pdfplumber
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from schema import (
    END_DATE,
    START_DATE,
    clean_cell_text,
    is_pass_or_advisory_announcement,
    normalize_date,
    normalize_record,
)

TAIPEI_URL = (
    "https://health.gov.taipei/News.aspx"
    "?n=8D1F85E4BEFB0396&sms=72544237BBE4C5F6"
)
TZ = timezone(timedelta(hours=8))

NON_FOOD_TITLE_KEYWORDS = [
    "藥品",
    "化粧品",
    "化妝品",
    "醫療器材",
    "食品容器具",
    "食藥粧",
]


def _make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": "FoodSafetyResearchCrawler/2.0"})
    s.mount(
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
    return s


def _classify_announcement_type(text: str) -> Optional[str]:
    cleaned = re.sub(
        r"(?:不合格(?:件數|數量)?[：:\s]*0\s*[件項]?"
        r"|0\s*[件項]\s*不合格"
        r"|無不合格|未發現不合格"
        r"|未發現違規|無違規)",
        "",
        text,
    )
    if re.search(r"全數合格|均符合規定|均合格", cleaned) and not re.search(
        r"[1-9]\d*\s*[件項].{0,8}不合格", cleaned
    ):
        return None
    if re.search(r"已回收|辦理回收|命.{0,12}回收|回收下架|下架回收", cleaned):
        return "產品回收"
    if re.search(r"不合格|超出標準|超過容許量|檢出超標", cleaned):
        return "食品抽驗不合格"
    if re.search(r"違規|違反食品安全|依法裁處", cleaned):
        return "違規公告"
    return None


def _is_excluded_title(title: str) -> bool:
    return any(w in title for w in NON_FOOD_TITLE_KEYWORDS)


def _read_attachment_summary(session: requests.Session, url: str) -> str:
    """Extract clean text from a PDF/Excel attachment (best-effort)."""
    try:
        r = session.get(url, timeout=20)
        r.raise_for_status()
        data = r.content
        if data.startswith(b"%PDF"):
            lines = []
            with pdfplumber.open(BytesIO(data)) as pdf:
                for page in pdf.pages[:5]:
                    t = page.extract_text() or ""
                    if t.strip():
                        lines.append(t.strip())
                    page.close()
            return "\n".join(lines)
        if data.startswith((b"PK", b"\xd0\xcf\x11\xe0")):
            sheets = pd.read_excel(BytesIO(data), sheet_name=None, header=None, dtype=str)
            parts = []
            for df in sheets.values():
                for row in df.fillna("").values.tolist():
                    vals = [clean_cell_text(c) for c in row]
                    if any(vals):
                        parts.append(" | ".join(vals))
            return "\n".join(parts)
    except Exception:
        return ""
    return ""


def crawl_taipei(
    batch_id: str,
    max_pages: int = 30,
    fetch_attachments: bool = False,
    delay: float = 0.25,
) -> List[Dict[str, str]]:
    """Crawl Taipei City food safety announcements (2024-01-01 to 2026-12-31)."""
    session = _make_session()
    seen = set()
    records: List[Dict[str, str]] = []

    for page in range(1, max_pages + 1):
        time.sleep(delay)
        resp = session.get(
            TAIPEI_URL,
            params={"page": page, "PageSize": 20},
            timeout=25,
        )
        resp.raise_for_status()
        soup = BeautifulSoup(resp.content, "html.parser")

        found = 0
        older = False

        for tr in soup.select("tr"):
            cells = tr.find_all("td")
            link = tr.select_one('a[href*="News_Content.aspx"]')
            if not link or not cells:
                continue

            title = link.get_text(strip=True)
            date_str = normalize_date(cells[-1].get_text(strip=True))
            if not date_str:
                continue
            if date_str < START_DATE:
                older = True
                continue
            if not (START_DATE <= date_str <= END_DATE):
                continue

            url = urljoin(TAIPEI_URL, link["href"])
            if url in seen:
                continue
            seen.add(url)
            found += 1

            if _is_excluded_title(title):
                continue

            try:
                time.sleep(delay)
                detail_resp = session.get(url, timeout=25)
                detail_resp.raise_for_status()
                detail = BeautifulSoup(detail_resp.content, "html.parser")
                body = detail.select_one(".area-essay, .area-editor, article")
                if body is None:
                    continue
                body_text = body.get_text("\n", strip=True)
                # Collapse multiple blank lines
                body_text = re.sub(r"\n{2,}", "\n", body_text).strip()

                attachments = []
                for a in detail.select("a[href]"):
                    href = a.get("href", "")
                    label = a.get_text(strip=True)
                    if (
                        ".pdf" in href.lower()
                        or ".xlsx" in href.lower()
                        or ".ods" in href.lower()
                        or "不合格名冊" in label
                        or "抽驗名冊" in label
                    ):
                        full_u = urljoin(url, href)
                        if full_u.startswith(("http://", "https://")):
                            attachments.append(full_u)
                attachments = list(dict.fromkeys(attachments))

                texts = [body_text]
                if fetch_attachments and attachments:
                    att_text = _read_attachment_summary(session, attachments[0])
                    if att_text:
                        texts.append(att_text)

                full_content = "\n".join(t for t in texts if t)
                if is_pass_or_advisory_announcement(title, full_content):
                    continue
                kind = _classify_announcement_type(title + "\n" + full_content)
                if not kind:
                    continue

                raw = {
                    "batch_id": batch_id,
                    "agency": "臺北市政府衛生局",
                    "region": "臺北市",
                    "announcement_date": date_str,
                    "announcement_type": kind,
                    "title": title,
                    "violation_type": "",
                    "content": full_content,
                    "source_url": url,
                    "attachment_url": attachments[0] if attachments else "",
                    "collected_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
                }
                records.append(normalize_record(raw, default_batch=batch_id))
            except Exception:
                continue

        print(f"  Taipei page {page}: found={found}, total_kept={len(records)}", flush=True)
        if older or found == 0:
            break

    return records
