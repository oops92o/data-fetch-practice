"""
미국 국채 10년물·30년물 입찰 결과 → treasury.json

예전 oops92o/treasury-tracker(30년물만, 신규 발행만)를 옮겨 와서 넓혔어요.
  - 10년물·30년물 모두, 매달 하는 재발행 입찰까지 포함
    (재발행은 남은 만기로 적혀요: '9-Year 10-Month' → 10년물, '29-Year 11-Month' → 30년물)
  - 응찰률, 간접입찰(해외 수요), 직접입찰, 딜러 비중을 직전 6회 평균과 비교해 수요 강함·보통·약함
  - 직전 같은 만기 입찰 대비 낙찰 금리 변화
  - 다가오는 10년물·30년물 입찰 일정

테일·스톱스루(시장 예상 금리 WI 대비 낙찰 금리)는 공식 API에 WI 가 없어서 계산하지 않아요.
데이터: U.S. Treasury Fiscal Data API (키 없이 무료) https://fiscaldata.treasury.gov/api-documentation/
"""
import json
import re
import statistics
from datetime import datetime, timedelta, timezone

import requests

KST = timezone(timedelta(hours=9))
OUT = "treasury.json"
BASE = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/"
FIELDS = ["auction_date", "security_type", "security_term", "inflation_index_security", "cusip",
          "high_yield", "bid_to_cover_ratio", "offering_amt", "total_accepted",
          "primary_dealer_accepted", "direct_bidder_accepted", "indirect_bidder_accepted"]
SINCE_DAYS = 3 * 365       # 3년치
AVG_N = 6                  # 직전 6회 평균과 비교 (업계에서 흔히 쓰는 기준)
KEEP = 24                  # 만기별로 보관할 입찰 수
STALE_DAYS = 45            # 만기별 마지막 입찰이 이보다 오래되면 경고 (10·30년물은 매달 입찰)


def bucket(term):
    """'10-Year', '9-Year 10-Month' → 10 / '30-Year', '29-Year 11-Month' → 30 / 그 밖 → None."""
    m = re.match(r"(\d+)-Year(?:\s+(\d+)-Month)?", term or "")
    if not m:
        return None
    years = int(m.group(1)) + int(m.group(2) or 0) / 12
    if 9 <= years <= 10.01:
        return 10
    if 29 <= years <= 30.01:
        return 30
    return None


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_auctions(now):
    since = (now - timedelta(days=SINCE_DAYS)).strftime("%Y-%m-%d")
    params = {"fields": ",".join(FIELDS),
              "filter": f"auction_date:gte:{since},security_type:in:(Note,Bond)",
              "sort": "-auction_date", "page[size]": 2000}
    r = requests.get(BASE + "auctions_query", params=params, timeout=30)
    if r.status_code == 400:
        raise SystemExit("필드 이름이 바뀐 것 같아요. 서버 응답: " + r.text[:500])
    r.raise_for_status()
    rows = []
    for x in r.json().get("data", []):
        t = bucket(x.get("security_term"))
        if not t or x.get("inflation_index_security") == "Yes":
            continue
        acc = num(x.get("total_accepted"))
        hy, btc = num(x.get("high_yield")), num(x.get("bid_to_cover_ratio"))
        if not acc or hy is None or btc is None:      # 결과가 아직 안 올라온 예정 입찰은 빼요
            continue
        share = lambda k: round(num(x.get(k)) / acc * 100, 2) if num(x.get(k)) is not None else None
        rows.append({"date": x["auction_date"], "term": t, "label": x.get("security_term"),
                     "reopen": x.get("security_term") not in ("10-Year", "30-Year"),
                     "high_yield": hy, "btc": btc, "amount_bn": round((num(x.get("offering_amt")) or 0) / 1e9, 1),
                     "indirect": share("indirect_bidder_accepted"), "direct": share("direct_bidder_accepted"),
                     "dealer": share("primary_dealer_accepted")})
    return sorted(rows, key=lambda r: r["date"])


def grade(cur, prev):
    """직전 AVG_N 회 평균과 비교해 수요 강함·보통·약함. 점수가 ±2 이상이면 강함/약함."""
    if len(prev) < 3:
        return None
    avg = {k: round(statistics.mean(p[k] for p in prev if p[k] is not None), 2)
           for k in ("btc", "indirect", "dealer")}
    score, why = 0, []
    if cur["btc"] >= avg["btc"] + 0.05:
        score += 1; why.append("응찰률 평균 위")
    elif cur["btc"] <= avg["btc"] - 0.05:
        score -= 1; why.append("응찰률 평균 아래")
    if cur["indirect"] is not None and cur["indirect"] >= avg["indirect"] + 3:
        score += 1; why.append("해외 수요(간접) 많음")
    elif cur["indirect"] is not None and cur["indirect"] <= avg["indirect"] - 3:
        score -= 1; why.append("해외 수요(간접) 적음")
    if cur["dealer"] is not None and cur["dealer"] <= avg["dealer"] - 2:
        score += 1; why.append("딜러 떠안은 물량 적음")
    elif cur["dealer"] is not None and cur["dealer"] >= avg["dealer"] + 2:
        score -= 1; why.append("딜러 떠안은 물량 많음")
    label = "강함" if score >= 2 else "약함" if score <= -2 else "보통"
    return {"label": label, "score": score, "why": why, "avg": avg}


def build(rows):
    out = {}
    for t in (10, 30):
        rs = [r for r in rows if r["term"] == t]
        for i, r in enumerate(rs):
            prev = rs[max(0, i - AVG_N):i]
            r["grade"] = grade(r, prev)
            r["yield_chg_bp"] = round((r["high_yield"] - rs[i - 1]["high_yield"]) * 100, 1) if i else None
        out[str(t)] = rs[-KEEP:]
    return out


def fetch_upcoming(now):
    """다가오는 10년물·30년물 입찰 (없거나 실패하면 빈 목록)."""
    try:
        r = requests.get(BASE + "upcoming_auctions", params={"page[size]": 100}, timeout=30)
        r.raise_for_status()
        today = now.strftime("%Y-%m-%d")
        up = [{"date": x.get("auction_date"), "term": bucket(x.get("security_term")),
               "label": x.get("security_term"), "amount_bn": round((num(x.get("offering_amt")) or 0) / 1e9, 1)}
              for x in r.json().get("data", [])
              if bucket(x.get("security_term")) and (x.get("auction_date") or "") >= today]
        return sorted(up, key=lambda x: x["date"])
    except Exception as e:                       # 일정은 덤이라 실패해도 결과는 저장해요
        print("  다가오는 입찰 일정을 못 받았어요:", e)
        return []


def main():
    now = datetime.now(KST)
    rows = fetch_auctions(now)
    by = build(rows)
    latest = {t: (rs[-1] if rs else None) for t, rs in by.items()}
    warn = []
    for t, r in latest.items():
        if not r or (now.date() - datetime.strptime(r["date"], "%Y-%m-%d").date()).days > STALE_DAYS:
            warn.append(f"{t}년물 마지막 입찰이 {r['date'] if r else '없음'} — API 반영이 늦거나 필터를 확인해야 해요")
    result = {"updated": now.strftime("%Y-%m-%d %H:%M"), "source": "U.S. Treasury Fiscal Data API",
              "latest": latest, "auctions": by, "upcoming": fetch_upcoming(now), "warn": warn,
              "settings": {"avg_n": AVG_N, "btc_gap": 0.05, "indirect_gap": 3, "dealer_gap": 2}}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    for t, r in latest.items():
        if r:
            g = r.get("grade") or {}
            print(f"{t}년물 {r['date']} {r['label']}: {r['high_yield']}% · 응찰 {r['btc']}배 · 간접 {r['indirect']}% · "
                  f"딜러 {r['dealer']}% → {g.get('label')} {g.get('why')}")
    for w in warn:
        print("⚠️", w)
    print("다가오는 입찰:", [(u["date"], u["label"]) for u in result["upcoming"][:4]])


if __name__ == "__main__":
    main()
