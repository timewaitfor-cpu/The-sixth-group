import csv
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Query

app = FastAPI(title="食安公告 API")
DATA = Path(__file__).with_name("food_safety_cases_unified.csv")


def labels(row):
    return dict.fromkeys(x.strip() for x in row["violation_type"].split("、") if x.strip())


def filtered(q: str = "", region: str = "", category: str = "",
             start_date: date | None = None, end_date: date | None = None):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "開始日期不得晚於結束日期")
    keyword = q.strip().casefold()
    area = region.strip().replace("台", "臺")
    with DATA.open(encoding="utf-8-sig", newline="") as f:
        rows = [
            r for r in csv.DictReader(f)
            if (not area or area == r["region"].replace("台", "臺"))
            and (not category or category in labels(r))
            and (not start_date or r["announcement_date"] >= start_date.isoformat())
            and (not end_date or r["announcement_date"] <= end_date.isoformat())
            and (not keyword or any(keyword in r[k].casefold()
                                    for k in ("title", "content", "violation_type", "agency")))
        ]
    return sorted(rows, key=lambda r: (r["announcement_date"], r["case_id"]), reverse=True)


@app.get("/food/violations", summary="搜尋食品公告，依公告日期由新到舊排列")
def violations(page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
               rows=Depends(filtered)):
    offset = (page - 1) * size
    return dict(total=len(rows), page=page, size=size, items=rows[offset:offset + size])


@app.get("/food/categories", summary="統計違規類型，每則公告在同一類最多計一次")
def categories(rows=Depends(filtered)):
    counts = Counter(label for r in rows for label in labels(r))
    return dict(total=len(rows), categories=dict(counts.most_common()))


@app.get("/food/trend", summary="每月公告數及更新提醒")
def trend(version: str | None = Query(None, pattern="^[a-f0-9]{64}$",
                                      description="上次相同查詢回傳的版本碼"),
          rows=Depends(filtered)):
    counts = Counter(r["announcement_date"][:7] for r in rows)
    monthly = []
    if counts:
        year, month = map(int, min(counts).split("-"))
        last = max(counts)
        while (key := f"{year:04}-{month:02}") <= last:
            monthly.append(dict(month=key, count=counts[key]))
            year, month = year + month // 12, month % 12 + 1
    data = json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()
    current = hashlib.sha256(data).hexdigest()
    changed = version is not None and version != current
    return dict(total=len(rows), monthly=monthly, version=current, has_updates=changed,
                latest_date=rows[0]["announcement_date"] if rows else None,
                reminder="符合條件的食安公告已更新，請重新查詢。" if changed else None)

from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5500", "http://127.0.0.1:5500", "http://10.167.215.16:5500"],
    allow_methods=["GET"],
)


@app.get("/", include_in_schema=False)
@app.get("/code_artifact.html", include_in_schema=False)
def dashboard():
    return FileResponse(DATA.with_name("code_artifact.html"))
