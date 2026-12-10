"""
어제 급등주, 오늘은? — 종목 단위 급등 다음 날 추적 (풀다 '100억 급등_다음날' 카드에서 가져온 생각)

급등: 그날 등락률 +10% 이상 그리고 거래대금 300억 이상 (코스피·코스닥 전체)
다음 날 판정: +3% 이상 '이어감' / −3% 이하 '되돌림' / 그 사이 '지킴'
→ 날마다 쌓아서 "급등 다음 날 보통 어땠나"(평균, 되돌림 비율)를 우리 데이터로 만들어요.
  상한가(+29% 이상)와 그 밖, 거래대금 1,000억 이상과 그 밖을 나눠서도 세요.

테마 단위 판정(fetch_themes.py 의 spike)과 짝이에요: 그쪽은 '테마 묶음', 이쪽은 '종목 하나하나'.

결과: spikes.json (대시보드·텔레그램용), 기록: spike_log.json (날짜별 급등 종목과 다음 날 결과, 약 1년 보관)
pykrx 로 하루 한 번 전 종목 시세를 받아요 (최근 6거래일을 다시 받아 덮어써서, 하루 빠져도 메워져요).
"""
import json
import time
from datetime import datetime, timedelta, timezone

UP = 10.0          # 급등 기준 등락률(%)
VAL = 300e8        # 급등 기준 거래대금(원)
NEXT = 3.0         # 다음 날 이어감/되돌림 경계(%)
LIMIT = 29.0       # 상한가로 볼 등락률
BIG_VAL = 1000e8   # 큰 거래대금 기준
REFETCH = 6        # 최근 몇 거래일을 다시 받을지
BACKFILL = 60      # 기록이 거의 없으면(처음 실행) 이만큼 거슬러 받아 기준값을 바로 만들어요
KEEP = 260         # 기록 보관 거래일 수
KST = timezone(timedelta(hours=9))
LOG = "spike_log.json"
OUT = "spikes.json"


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def trading_days(n):
    """최근 n개 거래일(장 마감 전이면 오늘 제외)."""
    from pykrx import stock

    now = datetime.now(KST)
    end = now if now.hour >= 16 else now - timedelta(days=1)
    start = (end - timedelta(days=n * 2 + 15)).strftime("%Y%m%d")
    df = stock.get_index_ohlcv_by_date(start, end.strftime("%Y%m%d"), "1001")
    return [d.strftime("%Y%m%d") for d in df.index][-n:]


def day_quotes(d):
    """그날 전 종목 {코드: (등락률, 거래대금, 고가/전일종가−1 %, 종가)}"""
    from pykrx import stock

    df = stock.get_market_ohlcv(d, market="ALL")
    out = {}
    for code, r in df.iterrows():
        close, chg = float(r["종가"]), float(r["등락률"])
        if close <= 0:
            continue
        prev = close / (1 + chg / 100) if chg > -100 else None
        hi = round((float(r["고가"]) / prev - 1) * 100, 2) if prev else None
        out[code] = (round(chg, 2), float(r["거래대금"]), hi, close)
    return out


def classify(x):
    return "이어감" if x >= NEXT else ("되돌림" if x <= -NEXT else "지킴")


def stats(rows):
    g = [r for r in rows if r.get("next") is not None]
    if not g:
        return {"n": 0}
    nx = [r["next"] for r in g]
    cnt = {k: sum(classify(x) == k for x in nx) for k in ("이어감", "지킴", "되돌림")}
    s = sorted(nx)
    return {"n": len(g), "avg": round(sum(nx) / len(nx), 2), "med": round(s[len(s) // 2], 2),
            **cnt, "back_pct": round(cnt["되돌림"] / len(g) * 100), "cont_pct": round(cnt["이어감"] / len(g) * 100)}


def build(log, quotes, names):
    """quotes = {날짜: day_quotes}. log 를 고쳐서 돌려주고 spikes.json 내용을 만들어요."""
    days = sorted(quotes)
    for i, d in enumerate(days):
        q = quotes[d]
        sp = [{"c": c, "n": names.get(c, c), "chg": v[0], "val": round(v[1] / 1e8), "hi": v[2]}
              for c, v in q.items() if v[0] >= UP and v[1] >= VAL]
        sp.sort(key=lambda r: -r["chg"])
        if i + 1 < len(days):                       # 다음 거래일 결과 붙이기
            nq = quotes[days[i + 1]]
            for r in sp:
                if r["c"] in nq:
                    r["next"] = nq[r["c"]][0]
                    r["next_hi"] = nq[r["c"]][2]
        else:                                       # 아직 다음 날이 없으면, 예전에 붙인 결과가 있으면 유지
            old = {r["c"]: r for r in log.get(d, [])}
            for r in sp:
                if old.get(r["c"], {}).get("next") is not None:
                    r["next"], r["next_hi"] = old[r["c"]]["next"], old[r["c"]].get("next_hi")
        log[d] = sp
    for d in sorted(log)[:-KEEP]:
        del log[d]

    last = days[-1]
    prev = days[-2] if len(days) >= 2 else None
    all_rows = [r for d in sorted(log) for r in log[d]]
    graded = [dict(r, d=d) for d in sorted(log) for r in log[d] if r.get("next") is not None]
    out = {
        "date": last,
        "settings": {"up": UP, "val_eok": round(VAL / 1e8), "next": NEXT, "limit": LIMIT, "big_val_eok": round(BIG_VAL / 1e8)},
        "today": [{k: r[k] for k in ("c", "n", "chg", "val", "hi")} for r in log.get(last, [])][:20],
        "today_n": len(log.get(last, [])),
        "prev": None,
        "stats": {
            "all": stats(all_rows),
            "limit": stats([r for r in all_rows if r["chg"] >= LIMIT]),
            "nolimit": stats([r for r in all_rows if r["chg"] < LIMIT]),
            "bigval": stats([r for r in all_rows if r["val"] * 1e8 >= BIG_VAL]),
            "recent20": stats([r for d in sorted(log)[-20:] for r in log[d]]),
        },
        "since": sorted(log)[0] if log else None,
        "days_logged": len(log),
    }
    if prev and log.get(prev):
        rows = log[prev]
        out["prev"] = {
            "date": prev, "summary": stats(rows),
            "rows": [{"n": r["n"], "chg": r["chg"], "next": r.get("next"), "res": classify(r["next"]) if r.get("next") is not None else None}
                     for r in sorted(rows, key=lambda r: -(r.get("next") if r.get("next") is not None else -99))],
        }
    return log, out


def main():
    from pykrx import stock

    log = load(LOG, {})
    days = trading_days(BACKFILL if len(log) < 20 else REFETCH)
    print("거래일:", days[0], "~", days[-1])
    quotes = {}
    for d in days:
        quotes[d] = day_quotes(d)
        print(f"  {d}: {len(quotes[d])}종목")
        time.sleep(0.5)
    codes = {c for d in days for c, v in quotes[d].items() if v[0] >= UP and v[1] >= VAL}
    names = {}
    for c in codes:
        try:
            names[c] = stock.get_market_ticker_name(c)
        except Exception:
            names[c] = c
    log, out = build(log, quotes, names)
    with open(LOG, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, separators=(",", ":"))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    p = out["prev"] or {}
    print("오늘 급등", out["today_n"], "종목 · 어제 급등 다음 날:", json.dumps(p.get("summary"), ensure_ascii=False),
          "· 누적", json.dumps(out["stats"]["all"], ensure_ascii=False))


if __name__ == "__main__":
    main()
