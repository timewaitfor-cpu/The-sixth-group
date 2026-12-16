"""V14 批次整併。python finalize.py 批次資料夾 [--offline] [--audit]
預設只輸出 final/food_safety_cases.csv，原始檔不改寫。
"""

import csv, re, json, hashlib, argparse, time, unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin, unquote, urlparse
import requests
from bs4 import BeautifulSoup
from openpyxl import load_workbook

csv.field_size_limit(20000000)


def norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s or "")))


def key(s):
    return unquote(s).split("#")[0].rstrip("/")


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def count_missing(rows, fields):
    return {k: sum(not x.get(k, "").strip() for x in rows) for k in fields}


def category(x):
    t = norm(x["title"])
    b = norm(x["content"])
    # 以實際判定為優先，避免把例行檢驗項目清單當成違規清單。
    rules = [
        ("違規食品廣告", "食品廣告違規"),
        ("疑似食品中毒症狀.{0,150}地面不潔", "餐飲衛生缺失"),
        ("疑似檢出蘇丹色素.{0,500}檢驗方法適用性", "疑似非法添加物（待查）"),
        (
            "確認檢出蘇丹|含有蘇丹|檢出工業用染料「蘇丹|檢出蘇丹色素|檢出蘇丹紅",
            "非法添加物",
        ),
        ("疑似檢出苯駢芘", "疑似苯駢芘超標（待查）"),
        ("檢出苯駢芘", "污染物（苯駢芘）"),
        ("乃卡巴|Nicarbazin", "動物用藥"),
        ("檢出腸桿菌科|複抽檢驗結果檢出「腸桿菌科", "微生物"),
        (
            "檢出殘留農藥不合格|檢出農藥殘留|香菜檢出農藥|Propiconazole|Pyrimethanil",
            "農藥殘留",
        ),
        ("二氧化硫[|]不合格|檢出防腐劑「苯甲酸|檢出殺菌劑", "食品添加物"),
    ]
    if (
        ("清明" in t or "春節" in t)
        and "檢出農藥" in b
        and re.search("檢出二氧化硫|檢出防腐劑", b)
    ):
        return "農藥殘留、食品添加物", "內文多項判定"
    for pattern, label in rules:
        if re.search(pattern, b, re.I):
            return label, "依檢驗或公告內文分類"
    if (
        re.search("中聯|問題油脂|問題油品|油品事件", t + b[:120])
        and x["announcement_type"] == "產品回收"
    ):
        return "油品下架回收（原因待查）", "回收主題，未推定污染物"
    if "紅麴" in t + b[:100] and "回收" in b:
        return "紅麴原料預防性回收", "回收主題"
    if "寶林茶室" in t + b[:100] and "回收" in b:
        return "疑似食物中毒預防性回收", "回收主題"
    return (
        (x["violation_type"], "沿用原分類")
        if x["violation_type"]
        else ("待確認", "缺少分類證據")
    )


def run(root, offline=False, audit=False, cache=None, display=False):
    root = Path(root)
    out = root / "final"
    out.mkdir(exist_ok=True)
    info = {"input": {}, "excel": {}, "issues": []}
    tables = {}
    if (root / "food_safety.xlsx").exists():
        book = load_workbook(root / "food_safety.xlsx", read_only=True, data_only=True)
        for sheet in book:
            it = sheet.values
            header = list(next(it, ()))
            tables[sheet.title] = [
                dict(zip(header, ["" if v is None else str(v) for v in row]))
                for row in it
            ]
            info["excel"][sheet.title] = {"rows": len(tables[sheet.title])}
        book.close()

    def read(name):
        path = root / (name + ".csv")
        data = tables.get(name, [])
        if path.exists():
            with path.open(encoding="utf-8-sig", newline="") as f:
                data = list(csv.DictReader(f))
            if name in tables:
                info["excel"][name]["different_rows"] = abs(
                    len(data) - len(tables[name])
                ) + sum(a != b for a, b in zip(data, tables[name]))
        info["input"][name] = {
            "rows": len(data),
            "missing": count_missing(data, list(data[0])) if data else {},
        }
        return data

    rows, idx, details, errors, cov, excluded, review = map(
        read,
        "food_safety_cases all_announcements inspection_details failed_downloads coverage_report excluded_records manual_review".split(),
    )
    if not rows:
        raise SystemExit(
            "找不到案件，請提供含 food_safety_cases.csv 或 food_safety.xlsx 的完整批次。"
        )
    fields = list(rows[0])
    original = {x["case_id"] for x in rows}
    lookup = defaultdict(list)
    for i in idx:
        for cid in i["case_ids"].split(","):
            if cid:
                lookup[cid].append(i)
    groups = defaultdict(list)
    for d in details:
        groups[d["case_id"]].append(d)
    info.update(
        coverage_matches=Counter((i["source"], i["year"], i["status"]) for i in idx)
        == Counter(
            {(i["source"], i["year"], i["status"]): int(i["count"]) for i in cov}
        ),
        status=Counter(x["status"] for x in idx),
        details=Counter(x["level"] for x in details),
        detail_ids=len(groups),
        orphan_details=sorted(set(groups) - original),
        missing_index=sorted(original - set(lookup)),
        index_only=sorted(set(lookup) - original),
        duplicate_ids=len(rows) - len(original),
        errors=Counter(x["error"].split(":")[0][:20] for x in errors),
        error_urls=len(set(x["url"] for x in errors)),
        review=Counter(x["status"] for x in review),
        excluded=Counter(x["status"] for x in excluded),
        original_urls=len(set(x["source_url"] for x in rows)),
    )
    source_errors = {key(x.get("parent") or x["url"]) for x in errors}
    memo = {}

    def page(url):
        if not url.startswith("https://www.health.ntpc.gov.tw/"):
            return None
        if key(url) in memo:
            return memo[key(url)]
        try:
            p = Path(cache) / digest(url) if cache else None
            if p and p.exists():
                data = p.read_bytes()
            elif offline:
                return None
            else:
                time.sleep(0.45)
                z = requests.get(url, timeout=18, allow_redirects=False)
                if z.status_code != 200:
                    raise ValueError(z.status_code)
                data = z.content
            soup = BeautifulSoup(data, "html.parser")
            if not soup.title or not soup.select_one("#content"):
                raise ValueError("版型待查")
            memo[key(url)] = soup
        except Exception as exc:
            info["issues"].append([url, str(exc)])
            memo[key(url)] = None
        return memo[key(url)]

    def extract(url, title):
        soup = page(url)
        if not soup or norm(title) not in norm(soup.title.text):
            return "", []
        body = soup.select_one("#content .entry-content")
        links = []
        for a in soup.select("#content a[href]"):
            u = urljoin(url, a["href"])
            if u.startswith("https://www.health.ntpc.gov.tw/archive/") and re.search(
                r"\.(pdf|ods|xlsx?|csv|docx?|zip)$", urlparse(u).path, re.I
            ):
                links.append(requests.utils.requote_uri(u))
        return body.get_text(" ", strip=True) if body else "", list(
            dict.fromkeys(links)
        )

    # 僅重查原本排除的高相關新聞，需有原頁標題及具體處置證據。
    used = {key(x["source_url"]) for x in rows}
    now = datetime.now(timezone(timedelta(hours=8)))
    for i in excluded:
        title = i["title"]
        url = i["url"]
        if (
            i["source"] != "新聞"
            or i["year"] not in ["2024", "2025", "2026"]
            or key(url) in used
        ):
            continue
        if not re.search("胡麻油|苦茶油|中聯問題油品|蘇丹紅|蘇丹色素", title):
            continue
        b, links = extract(url, title)
        if not b:
            continue
        if "抽驗" in b[:90] and "檢出苯駢芘" in b and "不符規定" in b:
            kind = "食品抽驗不合格"
        elif "蘇丹" in b and "檢出工業用染料" in b and "通知下架" in b:
            kind = "違規公告"
        elif re.search("下架回收|全面下架|已下架", title + b[:350]):
            kind = "產品回收"
        else:
            continue
        used.add(key(url))
        rows.append(
            dict(
                case_id="C" + str(int(digest(key(url) + "|" + kind)[:15], 16)),
                batch_id=rows[0]["batch_id"],
                agency="新北市政府衛生局",
                region="新北市",
                announcement_date=i["announcement_date"],
                announcement_type=kind,
                title=title,
                violation_type="",
                content=b,
                source_url=i.get("source_url") or url,
                attachment_url=links[0] if len(links) == 1 else "",
                collected_at=now.strftime("%Y-%m-%d %H:%M:%S"),
                report_year=i["year"],
                report_month=i["report_month"],
                date_status="公告日期" if i["announcement_date"] else "公告日期待查",
                verification="補查候選待複核",
            )
        )
    merged = {}
    for x in rows:
        cid = x["case_id"]
        orig = cid in original
        x["record_origin"] = "原始候選" if orig else "排除清單補查"
        x["original_ids"] = cid
        x["original_kind"] = x["announcement_type"]
        x["original_type"] = x["violation_type"] or (
            "原分類空白" if orig else "新增候選"
        )
        x["content_basis"] = "原始資料" if orig else "補查官網"
        for k in ("announcement_date", "report_month", "source_url"):
            vals = {i[k] for i in lookup[cid] if i[k]}
            if not x[k] and len(vals) == 1:
                x[k] = next(iter(vals))
        if not x["attachment_url"]:
            choices = {
                z["attachment_url"]
                for z in groups[cid]
                if z["attachment_url"] and "/archive/" in z["attachment_url"]
            }
            if len(choices) == 1:
                x["attachment_url"] = next(iter(choices))
        b, links = extract(x["source_url"], x["title"])
        if not x["content"].strip():
            other = {
                j["content"]
                for j in rows
                if key(j["source_url"]) == key(x["source_url"])
                and j["content"]
                and not j["attachment_url"]
            }
            x["content"] = b or (
                next(iter(other))
                if len(other) == 1
                else "\n".join(z["evidence"] for z in groups[cid])
            )
            x["content_basis"] = (
                "官網補回" if b else "同源或檢驗明細" if x["content"] else "內文待查"
            )
        if not x["attachment_url"] and len(links) == 1:
            x["attachment_url"] = links[0]
        x["attachment_status"] = (
            "有附件"
            if x["attachment_url"]
            else "多附件待查" if links else "公告頁未列直接附件" if b else "附件待查"
        )
        x["source_link"] = x["attachment_url"] or x["source_url"]
        x["analysis_month"] = x["report_month"] or x["announcement_date"][:7]
        x["month_basis"] = (
            "報告年月"
            if x["report_month"]
            else "公告日期" if x["announcement_date"] else "僅有年份"
        )
        x["period"] = x["analysis_month"] or x["report_year"]
        if (
            "地面不潔" in x["content"]
            and "限期改正" in x["content"]
            and "倘檢驗結果" in x["content"]
        ):
            x["announcement_type"] = "違規公告"
        if "連淨苦茶油回收" in x["title"] and "消費者端回收" in x["content"]:
            x["announcement_type"] = "產品回收"
        if "違規食品廣告" in x["content"] and re.search(
            "化[妝粧]品|藥品", x["content"]
        ):
            sentences = [
                s.strip()
                for s in re.split("[。；]", x["content"])
                if "食品廣告" in s and not re.search("化[妝粧]品|藥品|醫療器材", s)
            ]
            x["content"] = "。".join(sentences) or "食品廣告部分需回原頁核對"
            x["content_basis"] = "混合公告僅摘食品廣告，勿採總罰額"
        x["violation_type"], x["type_basis"] = category(x)
        if (
            key(x["source_url"]) in source_errors
            or x["type_basis"] != "沿用原分類"
            or not x["announcement_date"]
        ):
            x["verification"] = "待複核"
        # 新聞按來源和類別整併，抽驗報告的不同附件分開。
        k = (
            key(x["source_url"]) or cid,
            x["announcement_type"],
            "" if "/news/" in x["source_url"] else x["attachment_url"],
        )
        if k in merged:
            old = merged[k]
            ids = old["original_ids"] + "|" + cid
            if x["content"].startswith("【新北市訊】") and not old[
                "content"
            ].startswith("【新北市訊】"):
                attachment = x["attachment_url"] or old["attachment_url"]
                old.update(x)
                if attachment:
                    old.update(
                        attachment_url=attachment,
                        source_link=attachment,
                        attachment_status="有附件",
                    )
            elif not old["attachment_url"] and x["attachment_url"]:
                old.update(
                    attachment_url=x["attachment_url"],
                    source_link=x["attachment_url"],
                    attachment_status="有附件",
                )
            old["original_ids"] = ids
            old["verification"] = "同來源合併待複核"
        else:
            merged[k] = x
    final = list(merged.values())
    cols = fields + [k for k in final[0] if k not in fields]
    info.update(
        output=len(final),
        output_missing=count_missing(final, cols),
        output_types=Counter(x["announcement_type"] for x in final),
        output_years=Counter(x["report_year"] for x in final),
        sources=len(memo),
        supplemented=[
            x["title"] for x in final if x["record_origin"] == "排除清單補查"
        ],
        merged=[x["original_ids"] for x in final if "|" in x["original_ids"]],
    )
    assert original.issubset({k for x in final for k in x["original_ids"].split("|")})
    target = out / "food_safety_cases.csv"
    tmp = target.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(final)
    with tmp.open(encoding="utf-8-sig", newline="") as f:
        assert list(csv.DictReader(f)) == final
    tmp.replace(target)
    if display:
        with (out / "food_safety_cases_display.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for x in final:
                labels = {
                    "announcement_date": "公告日待查",
                    "attachment_url": x["attachment_status"],
                    "report_month": "未列報告月份",
                    "analysis_month": "僅有年份",
                }
                w.writerow({k: x[k] or labels.get(k, "待查") for k in cols})
    if audit:
        (out / "audit.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2), encoding="utf8"
        )
    print(target, len(final), info["output_missing"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("batch", type=Path, nargs="?", default=Path("."))
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--display", action="store_true", help="另存空白原因文字版")
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--cache", type=Path)
    run(
        **{("root" if k == "batch" else k): v for k, v in vars(ap.parse_args()).items()}
    )
