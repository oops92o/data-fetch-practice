"""
종목 조회의 캔들차트 자료(시가·고가·저가·종가·거래량 + 외국인 순매수)를 모아요.

결과는 main 이 아니라 'candles-data' 브랜치에 있어요.
  raw/날짜.json   하루치 전 종목 원본. 한 번 받은 날은 다시 받지 않아요.
  c/종목코드.json  대시보드가 읽는 종목별 1년치. raw 를 모아 매번 새로 만들어요.
이 브랜치는 매번 커밋 1개로 덮어써요. 전 종목 1년치를 main 에 매일 커밋하면 저장소가 계속 커지기 때문이에요.

KRX 는 한꺼번에 많이 요청하면 막아요. 그래서
  - 최근 날부터 과거로, 한 번에 BACKFILL_DAYS 일치만 받고 다음 실행이 이어 받아요.
  - 연달아 실패하면 바로 멈추고, 그때까지 받은 것은 저장해요.

액면분할·무상증자 보정: KRX 등락률은 보정된 기준가로 계산돼 있어요.
그래서 '등락률로 거꾸로 구한 전일가'와 '실제 전일 종가'가 다르면 그 비율만큼 예전 가격을 맞춰요.

KRX 통계는 2026-12-25부터 로그인 없이 받아요.
"""

import glob
import json
import os
import sys
import time
from datetime import datetime, timedelta

from fetch_lookup import EOK, last_closed_day, load, save

KEEP = 250                                               # 보관할 거래일 수 (약 1년)
BACKFILL_DAYS = int(os.environ.get("BACKFILL_DAYS") or 25)   # 한 번에 받을 최대 거래일 수
BUDGET_MIN = float(os.environ.get("CANDLE_BUDGET_MIN") or 15)
PAUSE = 1.0                                              # 요청 사이 쉬는 시간(초)
ADJ_MIN = 0.015                                          # 전일가가 이보다 더 어긋나면 분할 등으로 봐요
OUT = os.environ.get("CANDLE_DIR", "candles")


# ── 1. KRX에서 가져오기 ─────────────────────────────────────────────
def trading_days(end_day):
    from pykrx import stock
    start = (datetime.strptime(end_day, "%Y%m%d") - timedelta(days=int(KEEP * 1.6))).strftime("%Y%m%d")
    idx = stock.get_index_ohlcv_by_date(start, end_day, "1001")
    return [d.strftime("%Y%m%d") for d in idx[idx["종가"] > 0].index][-KEEP:]


def fetch_day(d):
    """하루치 {종목코드: [시가, 고가, 저가, 종가, 거래량, 등락률, 외국인 순매수(억)]}. 반쪽 자료면 오류를 내요."""
    from pykrx import stock
    rows = {}
    for m, least in (("KOSPI", 700), ("KOSDAQ", 1200)):
        df = stock.get_market_ohlcv_by_ticker(d, market=m)
        time.sleep(PAUSE)
        n = 0
        for t, r in df.iterrows():
            c = int(r["종가"])
            if c > 0:
                rows[t] = [int(r["시가"]), int(r["고가"]), int(r["저가"]), c, int(r["거래량"]),
                           round(float(r["등락률"]), 2), 0.0]
                n += 1
        if n < least:
            raise RuntimeError(f"{m} 시세가 {n}종목뿐이에요")
    for investor, least in (("외국인", 500), ("기타외국인", 1)):    # 대시보드 다른 숫자와 같게 둘을 더해요
        df = stock.get_market_net_purchases_of_equities(d, d, "ALL", investor)
        time.sleep(PAUSE)
        if len(df) < least:
            raise RuntimeError(f"{investor} 수급이 {len(df)}종목뿐이에요")
        for t, r in df.iterrows():
            if t in rows:
                rows[t][6] = round(rows[t][6] + float(r["순매수거래대금"]) / EOK, 2)
    return rows


def collect(days, raw_dir):
    """없는 날을 최근부터 받아요. 돌려주는 값: 새로 받은 날 수."""
    missing = [d for d in reversed(days) if not os.path.exists(f"{raw_dir}/{d}.json")]
    print(f"1년 {len(days)}거래일 중 없는 날 {len(missing)}일, 이번에 최대 {BACKFILL_DAYS}일 받아요")
    t0, got = time.time(), 0
    for d in missing[:BACKFILL_DAYS]:
        if time.time() - t0 > BUDGET_MIN * 60:
            print("  시간이 다 돼서 멈춰요. 다음 실행이 이어 받아요.")
            break
        for attempt in range(2):
            try:
                rows = fetch_day(d)
                break
            except Exception as e:      # KRX가 막으면 여러 모양의 오류가 나요
                print(f"  {d} 실패 ({attempt + 1}/2): {type(e).__name__} {str(e)[:120]}")
                rows = None
                if attempt == 0:
                    time.sleep(30)
        if rows is None:
            print("  KRX가 막은 것 같아 여기서 멈춰요.")
            break
        save(f"{raw_dir}/{d}.json", rows)
        got += 1
        print(f"  {d}: {len(rows)}종목")
    return got


# ── 2. 종목별로 다시 묶기 (인터넷 없이 돌아가는 계산) ────────────────
def adjust(rows):
    """[(며칠째, [시,고,저,종,거래량,등락률,외국인])] 를 날짜 순서로 받아 분할 등을 보정해요."""
    out, k = [], 1.0
    for j in range(len(rows) - 1, -1, -1):
        i, (o, h, l, c, v, chg, f) = rows[j]
        if not (o and h and l):         # 거래정지 날은 시가·고가·저가가 0 이에요
            o = h = l = c
        px = [o, h, l, c]
        if k != 1.0:
            px = [round(p * k, 0 if p * k >= 1000 else 1) for p in px]
            px = [int(p) if p == int(p) else p for p in px]
            v = round(v / k)
        out.append((i, px, v, f))
        if j and rows[j - 1][0] == i - 1 and chg > -100:
            ratio = c / (1 + chg / 100) / rows[j - 1][1][3]
            if abs(ratio - 1) > ADJ_MIN:
                k *= ratio
    return out[::-1]


def build(days, raw_dir, out_dir):
    """이어져 있는 최근 날들만 써서 종목별 파일을 만들어요. 돌려주는 값: (종목 수, 쓴 날들)"""
    use = []
    for d in reversed(days):
        if not os.path.exists(f"{raw_dir}/{d}.json"):
            break
        use.append(d)
    use.reverse()
    if not use:
        return 0, use
    by = {}
    for i, d in enumerate(use):
        for t, r in load(f"{raw_dir}/{d}.json", {}).items():
            by.setdefault(t, []).append((i, r))
    os.makedirs(out_dir, exist_ok=True)
    for p in glob.glob(f"{out_dir}/*.json"):
        os.remove(p)
    n = 0
    for t, rows in by.items():
        if rows[-1][0] != len(use) - 1:     # 마지막 날에 없는 종목(상장폐지)은 빼요
            continue
        a = adjust(rows)
        save(f"{out_dir}/{t}.json", {
            "d": [int(use[i]) for i, _, _, _ in a],
            "o": [p[0] for _, p, _, _ in a], "h": [p[1] for _, p, _, _ in a],
            "l": [p[2] for _, p, _, _ in a], "c": [p[3] for _, p, _, _ in a],
            "v": [v for _, _, v, _ in a],
            "f": [round(f, 1) or 0 for _, _, _, f in a],
        })
        n += 1
    return n, use


def main():
    raw_dir, out_dir = f"{OUT}/raw", f"{OUT}/c"
    os.makedirs(raw_dir, exist_ok=True)
    days = trading_days(last_closed_day())
    if len(days) < 100:
        print(f"거래일이 {len(days)}일치뿐이에요. KRX 접속이 되는지 확인하세요.")
        sys.exit(1)
    got = collect(days, raw_dir)
    for p in glob.glob(f"{raw_dir}/*.json"):            # 1년 지난 날은 지워요
        if os.path.basename(p)[:8] < days[0]:
            os.remove(p)
    if got:
        n, use = build(days, raw_dir, out_dir)
        if n < 2000:
            print(f"종목이 {n}개뿐이라 올리지 않아요")
            sys.exit(1)
        save(f"{OUT}/meta.json", {"last": use[-1], "first": use[0], "days": len(use), "stocks": n})
        size = sum(os.path.getsize(p) for p in glob.glob(f"{out_dir}/*.json")) / 1e6
        print(f"저장 완료: {use[0]} ~ {use[-1]} {len(use)}거래일 / {n}종목 / {size:.1f}MB")
    if not os.path.exists(f"{raw_dir}/{days[-1]}.json"):
        print(f"::warning::최근 거래일 {days[-1]} 자료를 못 받았어요")
        sys.exit(3)                                     # 받은 만큼은 저장됐고, 실패로 표시만 해요


if __name__ == "__main__":
    main()
