"""
종목 조회용: 모든 종목의 최근 목표가 상향·하향을 모아 '매수 전 리마인드' 규칙으로 판정할 재료를 만들어요.

- 한경 컨센서스 기업 리포트 목록(전 종목)을 날마다 이어 받아 study/tp_all.csv 에 쌓아요 (약 400일 보관).
  처음 실행하면 400일치를 한 번에 받아요(몇 분 걸려요). 그다음부터는 최근 10일만 다시 봐요.
- 같은 증권사의 직전 목표가와 비교해 상향(+1% 초과)·하향(−1% 미만)을 가려요 (study_target_price.py 와 같은 기준).
- 최근 120일 안의 상향·하향마다 그날 기준
    pre      : 발표 전 60거래일 주가 상승률(%)          → 규칙① '상향은 이미 오른 뒤'
    from_high: 1년 고점 대비 위치(%)                    → 규칙② '하향은 고점 대비 −30~40%의 뒷북'
    post20   : 발표 뒤 20거래일 코스피 대비(%p, 지났을 때만)
  를 붙여 study/tp_recent.json 에 저장해요. 판정 문구는 index.html 이 만들어요.
"""
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta

import requests

from study_target_price import (HK_HEADERS, HK_URL, KST, PAUSE, parse_hk,
                                revisions, window, window_abs)

OUT_DIR = "study"
CACHE = os.path.join(OUT_DIR, "tp_all.csv")
OUT = os.path.join(OUT_DIR, "tp_recent.json")
KEEP_DAYS = 400        # 직전 목표가를 찾으려고 넉넉히 보관
RECENT_DAYS = 120      # 이 기간의 상향·하향만 판정
PER_STOCK = 20         # 종목마다 최근 몇 건까지 (종목 조회 카드는 이 중 6건만 보여요)
# 원자료에 0이 하나 더 붙거나 빠진 목표가가 가끔 있어요. 이 범위를 벗어나면 입력 실수로 보고 빼요.
TYPO_CHG = (-80, 300)       # 직전 목표가 대비 변화(%)
TYPO_RATIO = (0.3, 6)       # 목표가 ÷ 그날 주가
FIELDS = ["key", "date", "code", "name", "broker", "tp", "opinion"]
TITLE_RE = re.compile(r"^\s*(.+?)\(([0-9A-Z]{6})\)")


def load_cache():
    if not os.path.exists(CACHE):
        return {}
    with open(CACHE, encoding="utf-8") as f:
        return {r["key"]: {**r, "tp": int(r["tp"])} for r in csv.DictReader(f)}


def save_cache(rows, cutoff):
    keep = sorted((r for r in rows.values() if r["date"] >= cutoff), key=lambda r: (r["date"], r["code"], r["broker"]))
    with open(CACHE, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in keep:
            w.writerow({k: r.get(k) for k in FIELDS})
    return keep


def fetch_page(sd, ed, page):
    params = {"sdate": sd, "edate": ed, "now_page": page, "search_value": "", "report_type": "CO",
              "pagenum": 80, "search_text": "", "business_code": ""}
    for i in range(3):
        try:
            r = requests.get(HK_URL, params=params, headers=HK_HEADERS, timeout=25)
            r.raise_for_status()
            r.encoding = r.apparent_encoding or "euc-kr"
            return r.text
        except Exception as e:
            print(f"  한경 요청 실패({i + 1}/3): {e}")
            time.sleep(5)
    return ""


def collect_all(rows, since):
    """since(YYYYMMDD) 이후 전 종목 리포트를 받아 rows(key→행)에 더해요. 새로 더한 개수를 돌려줘요."""
    sd = f"{since[:4]}-{since[4:6]}-{since[6:]}"
    ed = datetime.now(KST).strftime("%Y-%m-%d")
    added, page, known_streak, prev_dates = 0, 1, 0, None
    while page <= 800:
        html = fetch_page(sd, ed, page)
        time.sleep(PAUSE)
        # 쪽 넘김 판단은 목표가 없는 줄까지 포함한 '날짜 칸'으로 해요 (목표가 있는 줄만 세면 80건보다 적어 1쪽에서 멈춰요)
        dates = [d.replace("-", "") for d in re.findall(r"<td[^>]*>\s*(\d{4}-\d{2}-\d{2})\s*</td>", html)]
        if not dates:
            if page == 1:
                i0 = html.find("<table")
                print("  한경 목록을 못 읽었어요. 표 앞부분:", re.sub(r"\s+", " ", html[max(0, i0):i0 + 800] if i0 >= 0 else html[:600]))
            break
        if dates == prev_dates:                      # 쪽 번호를 무시하고 같은 쪽을 주면 멈춤
            print("  같은 쪽이 반복돼 멈춰요")
            break
        prev_dates = dates
        got = parse_hk(html)
        new = known = 0
        for g in got:
            m = TITLE_RE.match(g["title"] or "")
            if not m or not g.get("tp") or not g["broker"] or g["date"] < since:
                continue
            key = f"{g['date']}{m.group(2)}{g['broker']}{g['tp']}"
            if key in rows:
                known += 1
                continue
            rows[key] = {"key": key, "date": g["date"], "code": m.group(2), "name": m.group(1).strip()[:20],
                         "broker": g["broker"], "tp": g["tp"], "opinion": (g.get("opinion") or "")[:10]}
            new += 1
        added += new
        known_streak = known_streak + 1 if (known and not new) else 0
        if page % 20 == 0:
            print(f"  {page}쪽까지 · 새로 {added}건 · 이 쪽 날짜 {min(dates)}~{max(dates)}")
        if min(dates) < since or known_streak >= 3:  # 기간 시작보다 옛날로 넘어갔거나, 이미 받은 구간에 들어섰으면 멈춤
            break
        page += 1
    print(f"  한경 목록 {page}쪽 · 새 리포트 {added}건")
    return added


def looks_typo(chg, tp, price):
    if chg <= TYPO_CHG[0] or chg >= TYPO_CHG[1]:
        return True
    return bool(price) and not TYPO_RATIO[0] <= tp / price <= TYPO_RATIO[1]


def judge_events(by_code, since_recent, today):
    """최근 상향·하향에 발표 전 60일 상승률, 1년 고점 대비 위치, 이후 20일 코스피 대비를 붙여요."""
    from pykrx import stock
    out = {}
    start = (datetime.strptime(since_recent, "%Y%m%d") - timedelta(days=420)).strftime("%Y%m%d")
    k = stock.get_index_ohlcv_by_date(start, today, "1001")["종가"]
    kx = {d.strftime("%Y%m%d"): float(v) for d, v in k.items()}
    codes = sorted(by_code)
    print(f"  주가 붙일 종목 {len(codes)}개")
    for n, code in enumerate(codes, 1):
        evs = by_code[code]
        try:
            c = stock.get_market_ohlcv_by_date(start, today, code, adjusted=True)["종가"]
            px = {d.strftime("%Y%m%d"): float(v) for d, v in c.items() if v > 0}
            days = [d for d in sorted(px) if d in kx]
        except Exception as e:
            print(f"  {code} 주가 실패: {e}")
            days = []
        rows = []
        for e in evs:
            r = {"d": e["date"], "b": e["broker"], "k": e["kind"], "chg": e["chg"], "tp": e["tp"], "prev": e["prev_tp"],
                 "pre": None, "fh": None, "p20": None}
            t = next((i for i, d in enumerate(days) if d >= e["date"]), None) if days else None
            near = px[days[t if t is not None else -1]] if days else None
            if looks_typo(e["chg"], e["tp"], near):
                print(f"  입력 실수로 보여 뺌: {code} {e['date']} {e['broker']} {e['prev_tp']:,} → {e['tp']:,} (주가 {near})")
                continue
            if t is not None and t >= 1:
                r["pre"] = window_abs(days, px, max(0, t - 61), t - 1)
                hi = max(px[d] for d in days[max(0, t - 250):t + 1])
                r["fh"] = round((px[days[t]] / hi - 1) * 100, 1)
                r["p20"] = window(days, px, kx, t, t + 20)
            rows.append(r)
        if rows:
            out[code] = rows
        if n % 50 == 0:
            print(f"  {n}/{len(codes)}")
        time.sleep(0.2)
    return out


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    now = datetime.now(KST)
    today = now.strftime("%Y%m%d")
    cutoff = (now - timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    rows = load_cache()
    first = min((r["date"] for r in rows.values()), default=None)
    if first and first <= (now - timedelta(days=KEEP_DAYS - 30)).strftime("%Y%m%d"):
        last = max(r["date"] for r in rows.values())
        since = (datetime.strptime(last, "%Y%m%d") - timedelta(days=10)).strftime("%Y%m%d")
    else:                                            # 처음이거나 보관분이 짧으면 400일치를 다시 받아요
        since = cutoff
    print(f"한경 컨센서스 전 종목 리포트: {since}부터 (보관 {len(rows)}건)")
    collect_all(rows, since)
    keep = save_cache(rows, cutoff)
    if not keep:
        print("리포트가 없어요 — 위 로그를 확인해 주세요")
        sys.exit(1)

    # 종목별·증권사별 직전 목표가 비교
    per = {}
    for r in keep:
        per.setdefault(r["code"], []).append(r)
    names = {c: rs[-1]["name"] for c, rs in per.items()}
    since_recent = (now - timedelta(days=RECENT_DAYS)).strftime("%Y%m%d")
    recent = {}
    for code, rs in per.items():
        revs = [e for e in revisions(sorted(rs, key=lambda r: (r["date"], r["key"]))) if e["kind"] != "유지" and e["date"] >= since_recent]
        if revs:
            recent[code] = revs[-PER_STOCK:]
    print(f"최근 {RECENT_DAYS}일 상향·하향이 있는 종목 {len(recent)}개")
    judged = judge_events(recent, since_recent, today)

    data = {
        "updated": now.strftime("%Y-%m-%d %H:%M"),
        "source": "한경 컨센서스 기업 리포트 목록",
        "first_date": keep[0]["date"], "last_report": keep[-1]["date"],
        "recent_days": RECENT_DAYS, "reports": len(keep),
        "stocks": {c: {"n": names.get(c, ""), "ev": judged[c]} for c in sorted(judged)},
        # 리포트는 있지만 같은 증권사 직전 목표가가 없어 비교 못 한 종목 (최근 120일 리포트 수)
        "covered": {c: sum(1 for r in rs if r["date"] >= since_recent) for c, rs in per.items()
                    if any(r["date"] >= since_recent for r in rs)},
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    ups = sum(1 for s in judged.values() for e in s if e["k"] == "상향")
    downs = sum(1 for s in judged.values() for e in s if e["k"] == "하향")
    print(f"저장: {OUT} · 종목 {len(judged)}개 · 상향 {ups}건 · 하향 {downs}건 · 마지막 리포트 {data['last_report']}")


if __name__ == "__main__":
    main()
