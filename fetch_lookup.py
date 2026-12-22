"""
코스피·코스닥 전 종목을 '내 종목 트래킹'과 같은 규칙으로 분석해 lookup.json 으로 저장합니다.
대시보드 맨 위 '종목 조회' 검색창이 이 파일을 씁니다.

검색창 아래 '내 종목' 버튼 목록은 watchlist.json 에서 읽어요 (이 스크립트와는 상관없어요).

판정 규칙 (예전 '내 종목 트래킹'과 같아요)
  파는 힘 3가지: ① 외국인 5일 순매도 ② 연기금 5일 순매도 ③ 대차잔고 5일 증가
  회복 신호 4가지: 외국인 매수 전환, 연기금 매수 전환, 대차잔고 5일 감소, 종가가 5일 평균 위
  외국인 대량 매도 경고: 20일 외국인 순매도가 시가총액의 1% 이상이고, 5일씩 4묶음 중 순매수 묶음이 1개 이하
    (study/foreign_accum.md 2년 백테스트: 이런 종목은 60일 뒤 같은 시총 구간 평균보다 평균 −2.0%,
     평균을 이긴 비율 35% (전체 38%). 소형주에서 특히 뚜렷했어요)

그리고 매일 '파는 힘 우세(3/3)'와 '사는 힘 우세(0/3)' 종목을 signal_log.json 에 적어 두고,
5일·10일 뒤 실제 주가가 어땠는지 계산해 lookup.json 의 validation 에 넣어요.
("이 신호가 과거에 얼마나 맞았나"를 보려는 거예요. 기록이 쌓일수록 믿을 만해져요.)

필요한 것: KRX_ID / KRX_PW (pykrx 로그인), 같은 폴더의 lending.json · signals.json · market.json
"""

import json
import math
import os
import time
from datetime import datetime, timedelta, timezone

# ── 내 입맛대로 바꾸는 설정 ─────────────────────────────────────────
DAYS = 20               # 몇 거래일치 수급을 볼지 (트래킹 카드와 같게)
HORIZONS = (5, 10)      # 신호가 맞았는지 볼 기간 (거래일)
LOG_KEEP = 30           # 결과를 못 낸 날의 종목 목록을 며칠까지 들고 있을지 (결과는 계속 보관해요)
EOK = 1e8
MARKETS = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}
STATUS = {3: ("sell", "파는 힘 우세"), 0: ("buy", "사는 힘 우세")}
HEAVY_SELL_PCT = -1.0   # 외국인 20일 순매수 ÷ 시총 (%) 이 이 값 이하면 '대량 매도'
ADJ_MIN = 0.015         # 전일가가 등락률과 이보다 더 어긋나면 액면분할·병합·무상증자 등으로 봐요
HEAVY_SELL_MAX_POS = 1  # 그리고 5일 묶음 4개 중 순매수 묶음이 이 개수 이하
OUT_FILE = "lookup.json"
LOG_FILE = "signal_log.json"


# ── 0. 도우미 (예전 fetch_watch.py 에 있던 것들) ────────────────────
def load(path, default=None):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except ValueError:      # 파일이 깨져 있으면 없는 셈 쳐요
        print("  읽기 실패, 건너뜀:", path)
        return default


def last_closed_day():
    """수급 확정치가 나오는 저녁 6시(한국시간) 전이면 오늘은 '아직 진행 중'으로 보고 빼요.
    GitHub 예약 실행이 늦어져 장중에 돌면, 반쪽짜리 오늘 숫자가 들어가는 걸 막으려는 거예요."""
    now = datetime.now(timezone(timedelta(hours=9)))
    if now.hour < 18:
        now -= timedelta(days=1)
    return now.strftime("%Y%m%d")


def realized_vol(closes, n):
    """최근 n일 일간 수익률로 계산한 연간 변동성(%). VKOSPI와 같은 단위라 나란히 비교할 수 있어요."""
    c = closes[-(n + 1):]
    if len(c) < n + 1:
        return None
    rets = [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return round(math.sqrt(var) * math.sqrt(250) * 100, 1)


def move_label(chg, vol20):
    """오늘 등락이 평소 하루 폭(20일 변동성 ÷ 16)의 몇 배인지로 말해요."""
    if not vol20:
        return None, None
    daily = vol20 / 15.8
    ratio = abs(chg) / daily if daily else 0
    label = "평소 범위" if ratio < 1 else ("큰 편" if ratio < 2 else "이례적")
    return round(ratio, 1), label


def side(v, flat=0):
    return 1 if v > flat else (-1 if v < -flat else 0)


def streak(values):
    """맨 끝(최근)부터 같은 부호가 며칠째인지. 순매수면 +, 순매도면 −"""
    if not values or values[-1] == 0:
        return 0
    s, n = side(values[-1]), 0
    for v in reversed(values):
        if side(v) == s:
            n += 1
        else:
            break
    return n * s


# ── 1. KRX에서 가져오기 ─────────────────────────────────────────────
def trading_days(end_day):
    """코스피 지수 자료로 최근 DAYS+1 거래일과 코스피 20일 변동성을 구해요.
    (등락률을 계산하려면 하루 더 앞의 종가가 필요해서 +1 이에요)"""
    from pykrx import stock
    end = datetime.strptime(end_day, "%Y%m%d")
    start = (end - timedelta(days=90)).strftime("%Y%m%d")
    idx = stock.get_index_ohlcv_by_date(start, end_day, "1001")
    idx = idx[idx["종가"] > 0]
    days = [d.strftime("%Y%m%d") for d in idx.index]
    if len(days) < DAYS + 1:
        raise RuntimeError(f"거래일이 {len(days)}일치뿐이에요. KRX 로그인을 확인하세요.")
    return days[-(DAYS + 1):], realized_vol([float(c) for c in idx["종가"]], 20)


def adjust_closes(days, prices, rates):
    """액면분할·병합 등으로 가격 단위가 바뀐 종목은 예전 종가를 지금 기준에 맞춰요 (prices 를 직접 고쳐요).
    KRX 등락률은 보정된 기준가로 계산돼 있어서, 거꾸로 구한 전일가와 실제 전일 종가의 비율이 곧 보정 비율이에요."""
    fixed = set()
    for t in prices[days[-1]]:
        k = 1.0
        for i in range(len(days) - 1, 0, -1):
            now, prev = prices[days[i]].get(t), prices[days[i - 1]].get(t)
            chg = rates[days[i]].get(t)
            if now is None or prev is None:
                if prev is not None:
                    prices[days[i - 1]][t] = prev * k
                continue
            raw_now = now / k               # now 는 앞 차례에서 이미 보정됐어요
            if chg is not None and chg > -100:
                ratio = raw_now / (1 + chg / 100) / prev
                if abs(ratio - 1) > ADJ_MIN:
                    k *= ratio
                    fixed.add(t)
            if k != 1.0:
                prices[days[i - 1]][t] = round(prev * k)
    return fixed


def fetch_prices(days):
    """{날짜: {종목코드: 종가}}, {종목코드: 시장}, {종목코드: 시가총액(억)} (마지막 날 기준)."""
    from pykrx import stock
    prices, rates, market_of, cap_of = {}, {}, {}, {}
    for d in days:
        prices[d], rates[d] = {}, {}
        for m, label in MARKETS.items():
            df = stock.get_market_ohlcv_by_ticker(d, market=m)
            last = d == days[-1]
            for t, r in df.iterrows():
                if float(r["종가"]) > 0:
                    prices[d][t] = float(r["종가"])
                    rates[d][t] = float(r["등락률"])
                    market_of[t] = label
                    if last and "시가총액" in df.columns and float(r["시가총액"]) > 0:
                        cap_of[t] = float(r["시가총액"]) / EOK
            if last and "시가총액" not in df.columns:   # 시세에 시총이 없으면 따로 받아요 (시장당 1번)
                try:
                    cap = stock.get_market_cap(d, market=m)["시가총액"]
                    cap_of.update({t: float(v) / EOK for t, v in cap.items() if float(v) > 0})
                except Exception as e:
                    print("  시가총액 못 받음:", m, e)
            time.sleep(0.4)
        print(f"  시세 {d}: {len(prices[d])}종목")
    print(f"  시가총액: {len(cap_of)}종목")
    print(f"  가격 단위가 바뀌어 보정한 종목: {len(adjust_closes(days, prices, rates))}")
    return prices, market_of, cap_of


def heavy_sell(fr, cap_eok):
    """외국인 대량 매도 여부와 20일 순매수 ÷ 시총(%). fr = 최근 20거래일 외국인 순매수(억)."""
    if not cap_eok or len(fr) < 20:
        return False, None
    pct = sum(fr[-20:]) / cap_eok * 100
    blocks = [sum(fr[-20:][i:i + 5]) for i in range(0, 20, 5)]
    pos = sum(1 for b in blocks if b > 0)
    return (pct <= HEAVY_SELL_PCT and pos <= HEAVY_SELL_MAX_POS), round(pct, 2)


def fetch_flows(days):
    """외국인(외국인+기타외국인)과 연기금의 날짜별 종목 순매수(억 원), 그리고 종목명.
    트래킹 카드도 외국인에 기타외국인을 더해서 써요."""
    from pykrx import stock
    flows = {"f": {}, "p": {}}
    names = {}
    for d in days:
        for investor, key in (("외국인", "f"), ("기타외국인", "f"), ("연기금", "p")):
            df = stock.get_market_net_purchases_of_equities(d, d, "ALL", investor)
            day = flows[key].setdefault(d, {})
            for t, r in df.iterrows():
                day[t] = day.get(t, 0.0) + float(r["순매수거래대금"]) / EOK
                names[t] = r["종목명"]
            time.sleep(0.4)
        print(f"  수급 {d}: 외국인 {len(flows['f'][d])} / 연기금 {len(flows['p'][d])}종목")
    return flows, names


# ── 2. 계산 (인터넷 없이도 돌아가는 순수 계산) ──────────────────────
def analyze(t, days, prices, flows, ls, kospi_vol, cap_eok=None):
    """한 종목을 트래킹 카드와 같은 규칙으로 분석해요. 오늘 종가가 없으면 None."""
    closes = [prices[d].get(t) for d in days]          # DAYS+1 개 (맨 앞은 등락률 계산용)
    if closes[-1] is None:
        return None
    fd = days[1:]
    fr = [round(flows["f"].get(d, {}).get(t, 0.0), 1) for d in fd]
    pe = [round(flows["p"].get(d, {}).get(t, 0.0), 1) for d in fd]

    f5, p5 = sum(fr[-5:]), sum(pe[-5:])
    lend_up = bool(ls and ls.get("chg5") is not None and ls["chg5"] > 0)
    pressure = int(f5 < 0) + int(p5 < 0) + int(lend_up)

    recent = [c for c in closes[-5:] if c is not None]
    ma5 = sum(recent) / len(recent)
    checks = [
        fr[-1] > 0,
        pe[-1] > 0,
        bool(ls and ls.get("chg5") is not None and ls["chg5"] < 0),
        closes[-1] > ma5,
    ]

    valid = [c for c in closes if c is not None]
    chg = round((closes[-1] / closes[-2] - 1) * 100, 2) if closes[-2] else 0.0
    vol20 = realized_vol(valid, 20)
    ratio, label = move_label(chg, vol20)
    first = next(c for c in closes[1:] if c is not None) if any(c is not None for c in closes[1:]) else None

    row = {
        "c": [int(c) if c is not None else None for c in closes],
        "f": fr, "p": pe,
        "pr": pressure,
        "ck": "".join("1" if ok else "0" for ok in checks),
        "fs": streak(fr), "ps": streak(pe),
        "chg": chg,
        "r20": round((closes[-1] / first - 1) * 100, 1) if first else None,
    }
    heavy, fpct = heavy_sell(fr, cap_eok)
    if fpct is not None:
        row["fw"] = fpct            # 외국인 20일 순매수 ÷ 시총 (%)
        row["cap"] = round(cap_eok)
    if heavy:
        row["fx"] = 1               # 외국인 대량 매도 경고
    if vol20:
        row["v"] = [vol20, ratio, label, round(vol20 / kospi_vol, 1) if kospi_vol else None]
    if ls:
        row["l"] = [ls["bal_eok"], ls["chg5"], ls["chg20"], ls.get("chg5_eok"), ls["signal"]]
    return row


def update_log(log, today, stocks):
    """오늘의 '파는 힘 우세'·'사는 힘 우세' 종목을 기록에 적어요 (같은 날은 덮어쓰기).
    대차 자료가 없는 종목은 파는 힘을 2가지로만 본 것이라 검증에서 빼요."""
    days = dict(log.get("days", {}))
    days[today] = {
        "g3": sorted(t for t, s in stocks.items() if s["pr"] == 3 and "l" in s),
        "g0": sorted(t for t, s in stocks.items() if s["pr"] == 0 and "l" in s),
        "res": days.get(today, {}).get("res", {}),
    }
    return {"version": 1, "days": days}


def score_log(log, days, stocks):
    """기록된 날마다, 그날 신호가 붙은 종목들이 h 거래일 뒤 평균 몇 % 움직였는지 계산해 기록에 남겨요.
    한 번 계산한 결과는 바뀌지 않으니 계속 보관하고, 다 계산한 날은 종목 목록을 지워 파일을 가볍게 해요.
    비교 대상은 같은 날 대차 자료가 있는 전체 종목 평균이에요."""
    pos = {d: i for i, d in enumerate(days)}
    base = [t for t, s in stocks.items() if "l" in s]

    def avg_ret(tickers, i, h):
        rs = []
        for t in tickers:
            s = stocks.get(t)
            if not s:
                continue
            a, b = s["c"][i], s["c"][i + h]
            if a and b:
                rs.append(b / a - 1)
        return (round(sum(rs) / len(rs) * 100, 2), len(rs)) if rs else (None, 0)

    for d, e in log["days"].items():
        if "g3" not in e:
            continue                          # 이미 다 계산한 날
        i = pos.get(d)
        for h in HORIZONS:
            if str(h) in e["res"] or i is None or i + h >= len(days):
                continue                      # 이미 했거나, 아직 h 일이 안 지났어요
            g3, n3 = avg_ret(e["g3"], i, h)
            g0, n0 = avg_ret(e["g0"], i, h)
            al, na = avg_ret(base, i, h)
            if al is not None:
                e["res"][str(h)] = {"g3": g3, "n3": n3, "g0": g0, "n0": n0, "all": al, "na": na}
        done = all(str(h) in e["res"] for h in HORIZONS)
        too_old = i is None and sorted(log["days"]).index(d) < len(log["days"]) - LOG_KEEP
        if done or too_old:                   # 결과만 남기고 종목 목록은 지워요
            e.pop("g3", None)
            e.pop("g0", None)
    return log


def summarize(log):
    """쌓인 결과를 기간별로 평균 내요."""
    out = {}
    for h in HORIZONS:
        rows = [dict(date=d, **e["res"][str(h)]) for d, e in sorted(log["days"].items())
                if str(h) in e.get("res", {})]
        if not rows:
            continue
        def mean(k):
            v = [r[k] for r in rows if r[k] is not None]
            return round(sum(v) / len(v), 2) if v else None
        comp = [r for r in rows if r["g3"] is not None]
        out[str(h)] = {
            "dates": len(rows), "first": rows[0]["date"], "last": rows[-1]["date"],
            "g3": mean("g3"), "g0": mean("g0"), "all": mean("all"),
            # 파는 힘 우세 종목이 전체 평균보다 못했던 날의 비율
            "g3_worse": round(sum(1 for r in comp if r["g3"] < r["all"]) / len(comp) * 100) if comp else None,
        }
    return out


def build(days, prices, market_of, flows, names, lend, sig, sector_of, kospi_vol, old_log, cap_of=None):
    rules = {}
    for side_name in ("up", "down"):
        for x in sig.get(side_name, []):
            rules[x["ticker"]] = (x["rules"], side_name)

    stocks = {}
    for t in prices[days[-1]]:
        ls = dict(zip(lend["fields"], lend["stocks"][t])) if lend and t in lend["stocks"] else None
        row = analyze(t, days, prices, flows, ls, kospi_vol, (cap_of or {}).get(t))
        if row is None:
            continue
        row["n"] = names.get(t) or (ls["name"] if ls else t)
        row["m"] = market_of.get(t, "")
        if t in sector_of:
            row["sec"] = sector_of[t]
        if t in rules:
            row["r"], row["rs"] = rules[t]
        stocks[t] = row

    log = score_log(update_log(old_log, days[-1], stocks), days, stocks)
    return {
        "version": 1,
        "date": days[-1],
        "dates": days,
        "lend_date": lend["date"] if lend else None,
        "kospi_vol": kospi_vol,
        "horizons": list(HORIZONS),
        "log_days": len(log["days"]),
        "validation": summarize(log),
        "stocks": stocks,
    }, log


def save(path, data, compact=True):
    """임시 파일에 다 쓴 뒤 바꿔 끼워요. 중간에 실패해도 기존 파일이 깨지지 않게요."""
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        if compact:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


# ── 3. 실행 ─────────────────────────────────────────────────────────
def main():
    end_day = last_closed_day()
    print("기준:", end_day, "까지 확정된 날만 써요")
    days, kospi_vol = trading_days(end_day)
    print("거래일:", days[0], "~", days[-1])

    prices, market_of, cap_of = fetch_prices(days)
    flows, names = fetch_flows(days[1:])

    lend = load("lending.json")
    sig = load("signals.json", {"up": [], "down": []})
    sector_of = (load("market.json", {}) or {}).get("sector_of", {})
    old_log = load(LOG_FILE, {"days": {}})

    data, log = build(days, prices, market_of, flows, names, lend, sig, sector_of, kospi_vol, old_log, cap_of)
    save(OUT_FILE, data)
    save(LOG_FILE, log)

    n = len(data["stocks"])
    cnt = {k: sum(1 for s in data["stocks"].values() if s["pr"] == k) for k in range(4)}
    print(f"저장 완료: {data['date']} / {n}종목 / 파는 힘 0~3: {cnt}"
          f" / 외국인 대량 매도 {sum(1 for s in data['stocks'].values() if s.get('fx'))}종목")
    print(f"신호 기록 {data['log_days']}일째, 검증 가능한 기간: {list(data['validation'])}")


if __name__ == "__main__":
    main()
