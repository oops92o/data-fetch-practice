"""
VKOSPI 기준 정하기 시험 (한 번 돌려 보고 지울 파일이에요).

10년치 VKOSPI를 받아서, '공포 점수'를 네 가지 방식으로 매겨 보고 결과를 로그에만 찍어요.
아무 파일도 저장하거나 커밋하지 않아요. 대시보드는 건드리지 않아요.

점수는 공포·탐욕과 같은 방향이에요: 0 = 공포(VKOSPI가 높음), 100 = 탐욕(VKOSPI가 낮음).
  1년 순위   : 최근 250거래일 안에서 오늘 VKOSPI가 몇 번째인가 (지금 VKOSPI 카드 방식)
  3년 순위   : 최근 750거래일 안에서
  10년 순위  : 최근 2,500거래일 안에서
  50일 대비  : 오늘 VKOSPI ÷ 최근 50일 평균 을 최근 1년 안에서 줄 세움 (CNN 공포·탐욕 방식)

확인할 것
  ① 12/4(48.71)가 방식마다 몇 점인가
  ② 2026년 점수가 0~100에 고르게 퍼지는가, 한쪽(0점 근처)에 붙어 있는가
  ③ 급등일(11/27·11/30·12/3)과 급락일(12/4)을 구분하는가
"""

import statistics
import time
from datetime import datetime, timedelta

from fetch_futures import vkospi_series     # 대시보드가 쓰는 것과 같은 함수

START_YEAR = 2016
METHODS = [("1년 순위", "r250"), ("3년 순위", "r750"), ("10년 순위", "r2500"), ("50일 대비", "ma50")]
KEY_DATES = ["20261127", "20261130", "20261201", "20261202", "20261203", "20261204"]
BUCKETS = [(0, 25, "극단적 공포"), (25, 45, "공포"), (45, 55, "중립"), (55, 75, "탐욕"), (75, 101, "극단적 탐욕")]


# ── 받아 오기: KRX 화면은 한 번에 받는 기간이 제한될 수 있어서 1년씩 나눠요 ──
def fetch_all(end):
    out = {}
    cur = datetime(START_YEAR, 1, 1)
    last = datetime.strptime(end, "%Y%m%d")
    while cur <= last:
        stop = min(cur + timedelta(days=364), last)
        rows = vkospi_series(stop.strftime("%Y%m%d"), days=(stop - cur).days)
        for d, v in rows:
            out[d] = v
        print(f"  받음: {cur:%Y-%m-%d} ~ {stop:%Y-%m-%d} · {len(rows)}일")
        cur = stop + timedelta(days=1)
        time.sleep(1)
    return sorted(out.items())


def kospi_changes(start, end):
    from pykrx import stock
    df = stock.get_index_ohlcv_by_date(start, end, "1001")
    c = [(d.strftime("%Y%m%d"), float(v)) for d, v in df["종가"].items() if v > 0]
    return {c[i][0]: (c[i][1] / c[i - 1][1] - 1) * 100 for i in range(1, len(c))}


# ── 계산 (인터넷 없이 돌아가는 순수 계산) ──────────────────────────
def rank_fear(window, last):
    """window 안에서 last 이하인 비율(%)을 뒤집어요: VKOSPI가 높을수록 점수가 낮아요(공포)."""
    return 100.0 - 100.0 * sum(1 for x in window if x <= last) / len(window)


def scores(series):
    """날짜마다 네 방식의 점수. {날짜: {"r250": 점수, ...}}"""
    vals = [v for _, v in series]
    ratio = [None] * len(vals)
    for i in range(49, len(vals)):
        ratio[i] = vals[i] / (sum(vals[i - 49:i + 1]) / 50)
    out = {}
    for i, (d, v) in enumerate(series):
        s = {}
        for key, n in (("r250", 250), ("r750", 750), ("r2500", 2500)):
            if i + 1 >= n:
                s[key] = rank_fear(vals[i - n + 1:i + 1], v)
        if i >= 49 + 249:
            w = [r for r in ratio[i - 249:i + 1] if r is not None]
            s["ma50"] = rank_fear(w, ratio[i])
        out[d] = s
    return out


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def report(series, sc, kchg):
    vals_old = [v for d, v in series if d < "20260101"]
    vals_26 = [(d, v) for d, v in series if d >= "20260101"]
    today_d, today_v = series[-1]

    print("\n━━ ① VKOSPI 분포 ━━")
    for name, xs in (("2016~2025", vals_old), ("2026년", [v for _, v in vals_26])):
        if xs:
            print(f"  {name:<10} 10%={pct(xs,10):.1f} 25%={pct(xs,25):.1f} 중앙={pct(xs,50):.1f} "
                  f"75%={pct(xs,75):.1f} 90%={pct(xs,90):.1f} 99%={pct(xs,99):.1f} 최고={max(xs):.1f}")
    if vals_26:
        hi = max(vals_26, key=lambda x: x[1]); lo = min(vals_26, key=lambda x: x[1])
        print(f"  2026년 최고 {hi[1]:.2f} ({hi[0]}) · 최저 {lo[1]:.2f} ({lo[0]})")
    if vals_old:
        above = sum(1 for v in vals_old if v < today_v) / len(vals_old) * 100
        print(f"  {today_d} 값 {today_v:.2f}는 2016~2025년 날들 중 {above:.1f}%보다 높아요")

    print("\n━━ ② 방식별 2026년 점수 분포 (0 = 공포) ━━")
    for name, key in METHODS:
        xs = [sc[d][key] for d, _ in vals_26 if key in sc[d]]
        if not xs:
            print(f"  {name}: 자료 부족"); continue
        parts = []
        for lo_, hi_, lab in BUCKETS:
            parts.append(f"{lab} {sum(1 for x in xs if lo_ <= x < hi_) / len(xs) * 100:.0f}%")
        print(f"  {name:<8} 오늘 {sc[today_d].get(key, float('nan')):5.1f}점 · 평균 {statistics.mean(xs):5.1f} · "
              f"흩어짐 {statistics.pstdev(xs):4.1f} · 10점 미만 {sum(1 for x in xs if x < 10) / len(xs) * 100:.0f}% | "
              + " · ".join(parts))

    print("\n━━ ③ 주요 날짜 ━━")
    print("  날짜      VKOSPI  코스피   " + "  ".join(f"{n:>8}" for n, _ in METHODS))
    days = [d for d in KEY_DATES if d in sc]
    if vals_26:
        days = [max(vals_26, key=lambda x: x[1])[0], min(vals_26, key=lambda x: x[1])[0]] + days
    v_by = dict(series)
    for d in days:
        k = kchg.get(d)
        print(f"  {d}  {v_by[d]:6.2f}  " + (f"{k:+6.2f}%" if k is not None else "   -   ") + "  "
              + "  ".join(f"{sc[d].get(key, float('nan')):8.1f}" for _, key in METHODS))

    print("\n━━ ④ 2026년 월별 평균 점수 (한 칸에 붙어 있는지) ━━")
    months = sorted({d[:6] for d, _ in vals_26})
    print("  월       " + "  ".join(f"{n:>8}" for n, _ in METHODS))
    for m in months:
        row = []
        for _, key in METHODS:
            xs = [sc[d][key] for d, _ in vals_26 if d.startswith(m) and key in sc[d]]
            row.append(f"{statistics.mean(xs):8.1f}" if xs else "       -")
        print(f"  {m}  " + "  ".join(row))


def main():
    end = datetime.now().strftime("%Y%m%d")
    series = fetch_all(end)
    if len(series) < 300:
        raise SystemExit(f"VKOSPI가 {len(series)}일치뿐이라 비교할 수 없어요.")
    print(f"VKOSPI {len(series)}일치: {series[0][0]} ~ {series[-1][0]}")
    try:
        kchg = kospi_changes("20251201", series[-1][0])
    except Exception as e:
        print("  코스피 등락은 못 받았어요(표의 코스피 칸만 비어요):", e)
        kchg = {}
    report(series, scores(series), kchg)


if __name__ == "__main__":
    main()
