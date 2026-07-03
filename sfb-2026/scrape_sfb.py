#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
證期局（金管會證券期貨局）2026 年裁罰案件自動擷取工具
===================================================

用途
----
自動抓取證期局「裁罰案」公告清單中所有 2026 年（民國115年）案件，
輸出成 data.json，供 index.html 儀表板以「匯入資料」載入。

為何要在你的機器上跑
--------------------
產生此工具的沙箱環境其對外網路政策封鎖了 sfb.gov.tw，無法直連官網。
本腳本設計為在「可連線」的環境（你的公司內網／個人電腦）執行。

用法
----
    pip install requests beautifulsoup4
    python scrape_sfb.py                # 只抓清單（快）
    python scrape_sfb.py --details      # 逐案進入詳細頁擷取罰鍰金額與缺失事由（較慢）
    python scrape_sfb.py --year 2026 --out data.json

然後開啟 index.html →「⭱ 匯入資料」→ 選擇產生的 data.json。

備註
----
政府網站 DOM 可能改版；若擷取數為 0，請用瀏覽器開發者工具檢查清單頁的
連結結構，並調整下方 LIST_URL / 分頁參數 / 選擇器。程式已盡量以 dataserno
正規式為主、對版面變動較不敏感。
"""
import argparse, json, re, sys, time
from urllib.parse import urljoin

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError:
    sys.exit("請先安裝相依套件：pip install requests beautifulsoup4")

BASE = "https://www.sfb.gov.tw"
# 「裁罰案」清單頁（id=104）。若要含「重大裁罰公布」可另加 id=103。
LIST_URL = BASE + "/ch/home.jsp?id=104&parentpath=0,2,102"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9",
}

# 文號前綴 → 受處分對象類別（與 index.html 的 CAT_ORDER 對齊；為啟發式，可於詳細頁校正）
CAT_BY_DOC = [
    ("金管證券", "證券商"),
    ("金管證投", "投信投顧"),
    ("金管證期", "期貨"),
    ("金管證審", "會計師"),
    ("金管證發", "公發公司／負責人"),
    ("金管證交", "證券商"),
]
LAW_BY_DOC = {
    "金管證券": "證券交易法",
    "金管證投": "證券投資信託及顧問法",
    "金管證期": "期貨交易法",
    "金管證審": "會計師法／洗錢防制法",
    "金管證發": "證券交易法",
}

DOC_RE = re.compile(r"金管證[一-鿿]?[^）)]*?第\d+號")
SERNO_RE = re.compile(r"dataserno=(\d{8,})")


def classify(doc: str):
    for pref, cat in CAT_BY_DOC:
        if doc.startswith(pref):
            return cat, LAW_BY_DOC.get(pref, "證券交易法")
    return "其他", "證券交易法"


def serno_to_date(serno: str) -> str:
    """dataserno 前 8 碼為 YYYYMMDD（公告日）。"""
    y, m, d = serno[:4], serno[4:6], serno[6:8]
    return f"{y}-{m}-{d}"


def fetch(url: str) -> BeautifulSoup:
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    r.encoding = r.apparent_encoding or "utf-8"
    return BeautifulSoup(r.text, "html.parser")


def parse_list_page(soup: BeautifulSoup):
    """從清單頁抓出所有 Penalty 案件連結。回傳 [{id,url,title}]。"""
    out = {}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "dtable=Penalty" not in href:
            continue
        m = SERNO_RE.search(href)
        if not m:
            continue
        serno = m.group(1)
        title = a.get("title") or a.get_text(strip=True)
        out[serno] = {"id": serno, "url": urljoin(BASE, href), "title": title}
    return list(out.values())


def next_page_url(soup: BeautifulSoup, current: str):
    """尋找『下一頁』連結；政府 JSP 常見文字為「下一頁」「下頁」「>」。"""
    for a in soup.find_all("a", href=True):
        txt = a.get_text(strip=True)
        if txt in ("下一頁", "下頁", "下十頁", "»", ">"):
            return urljoin(BASE, a["href"])
    return None


def enrich_from_detail(case: dict):
    """進入詳細頁擷取罰鍰金額與缺失事由（best-effort）。"""
    try:
        soup = fetch(case["url"])
    except Exception as e:
        print(f"  · 詳細頁失敗 {case['id']}: {e}", file=sys.stderr)
        return
    text = soup.get_text("\n", strip=True)
    # 罰鍰金額：抓「罰鍰新臺幣 X 萬元 / X 元」
    m = re.search(r"罰鍰[^0-9]{0,6}新臺幣\s*([0-9,]+)\s*(萬)?元", text)
    if m:
        amt = int(m.group(1).replace(",", ""))
        if m.group(2):
            amt *= 10000
        case["amount"] = amt
    # 缺失事由：取「主旨」或「事實」段落首句
    body = re.split(r"主旨[:：]|事實[及與]?理由[:：]?", text)
    if len(body) > 1:
        seg = body[1].strip().split("\n")[0]
        if seg:
            case["summary"] = seg[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2026, help="目標西元年（預設 2026）")
    ap.add_argument("--out", default="data.json")
    ap.add_argument("--details", action="store_true", help="逐案抓詳細頁（金額／事由）")
    ap.add_argument("--max-pages", type=int, default=40)
    ap.add_argument("--sleep", type=float, default=0.8, help="每次請求間隔秒數（禮貌爬取）")
    args = ap.parse_args()

    prefix = str(args.year)
    seen, cases = set(), []
    url, pages = LIST_URL, 0

    while url and pages < args.max_pages:
        pages += 1
        print(f"抓取清單第 {pages} 頁… {url}", file=sys.stderr)
        soup = fetch(url)
        items = parse_list_page(soup)
        year_hits = 0
        stop = False
        for it in items:
            if it["id"] in seen:
                continue
            seen.add(it["id"])
            yr = it["id"][:4]
            if yr != prefix:
                # 清單多為時間新→舊；遇到比目標年更舊者可提前停止
                if yr.isdigit() and int(yr) < args.year:
                    stop = True
                continue
            year_hits += 1
            doc_m = DOC_RE.search(it["title"] or "")
            doc = doc_m.group(0) if doc_m else ""
            cat, law = classify(doc)
            # 受處分對象：標題去掉尾端括號文號
            entity = re.sub(r"[（(]金管證.*$", "", it["title"] or "").strip("。 ")
            cases.append({
                "id": it["id"],
                "date": serno_to_date(it["id"]),
                "entity": entity or it["title"],
                "category": cat,
                "docNo": doc,
                "law": law,
                "disposition": "罰鍰",
                "amount": None,
                "summary": (it["title"] or "").strip(),
                "url": it["url"],
            })
        print(f"  本頁 {args.year} 年案件 {year_hits} 筆（累計 {len(cases)}）", file=sys.stderr)
        if stop:
            break
        nxt = next_page_url(soup, url)
        url = nxt if nxt and nxt != url else None
        time.sleep(args.sleep)

    if args.details:
        for i, c in enumerate(cases, 1):
            print(f"詳細頁 {i}/{len(cases)} {c['id']}", file=sys.stderr)
            enrich_from_detail(c)
            time.sleep(args.sleep)

    cases.sort(key=lambda c: c["date"])
    out = {
        "meta": {
            "source": "金融監督管理委員會 證券期貨局（證期局）裁罰案件",
            "sourceUrl": LIST_URL,
            "year": args.year,
            "collectedAt": time.strftime("%Y-%m-%d"),
            "collectedBy": f"scrape_sfb.py（官網直擷，{'含詳細頁' if args.details else '僅清單'}）",
            "note": f"由 scrape_sfb.py 於官網直接擷取之 {args.year} 年裁罰案。",
        },
        "cases": cases,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"\n完成：{len(cases)} 筆 → {args.out}", file=sys.stderr)
    if not cases:
        print("（0 筆：清單 DOM 可能已改版，請檢查 LIST_URL 與選擇器。）", file=sys.stderr)


if __name__ == "__main__":
    main()
