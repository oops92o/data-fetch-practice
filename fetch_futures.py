"""
코스피200 선물의 투자자별 순매수와, 코스피 현물의 투자자별 순매수를 날짜마다 모아서
futures.json 으로 저장합니다. 대시보드 맨 위 '외국인 현물·선물' 카드가 이 파일을 씁니다.

원자료: 한국거래소 정보데이터시스템
  - 선물: [파생상품 > 거래실적 > 투자자별 거래실적] 화면 (MDCSTAT13101, 상품 KR___FUK2I = 코스피200 선물)
          정규장과 야간장을 합친 숫자예요(화면의 '전체'와 같아요).
  - 현물: pykrx 의 코스피 시장 투자자별 거래실적
  - 로그인: 저장소 Secrets 의 KRX_ID / KRX_PW (다른 스크립트와 같아요)

── 이렇게 읽어요 ─────────────────────────────────────────────────
선물 매수는 '지수가 오른다'에 거는 것, 현물 매수는 실제로 주식을 사는 것이에요.
  현물 매수 + 선물 매수 → 상승 쪽 확신이 큼
  현물 매도 + 선물 매수 → 반등 베팅 / 헤지 풀기 / 차익거래 중 하나 (다음 날 현물이 따라오는지 확인)
  현물 매수 + 선물 매도 → 종목은 사면서 지수 하락은 막아 둠(헤지)
  현물 매도 + 선물 매도 → 하락 쪽 확신이 큼
야간장 숫자는 다음 날 아침에 확정되므로, 매번 최근 며칠을 다시 받아 덮어써요.
"""

import json
import os
import statistics
import time
from datetime import datetime, timedelta

# ── 내 입맛대로 바꾸는 설정 ─────────────────────────────────────────
DAYS = 10             # 몇 거래일치를 보여 줄지
PRODUCT = "KR___FUK2I"  # 코스피200 선물
FUT_FLAT = 500        # 선물 순매수가 ±이 금액(억) 안이면 '중립'으로 봐요
SPOT_FLAT = 300       # 현물 순매수가 ±이 금액(억) 안이면 '중립'으로 봐요
EOK = 1e8


# ── 1. 받아 오기 ───────────────────────────────────────────────────
def futures_by_investor(day):
    """하루치 코스피200 선물 투자자별 순매수(억). 예) {"외국인": 1146.4, "개인": 81.8, ...}"""
    from pykrx.website.krx.krxio import KrxWebIo

    class FuturesInvestor(KrxWebIo):
        @property
        def bld(self):
            return "dbms/MDC/STAT/standard/MDCSTAT13101"

        def fetch(self, **params):
            return self.read(**params)

    raw = FuturesInvestor().fetch(
        locale="ko_KR", prodId="", isuCd=PRODUCT,
        strtDd=day, endDd=day, inqTpCd="1",     # 1 = 기간 합계 (시작일=종료일이라 그날 하루치)
        prtType="AMT", prtCheck="SUN", aggBasTpCd="",  # aggBasTpCd 비움 = 정규+야간 전체
        share="1", money="3", csvxls_isNo="false",
    )
    out = {}
    for row in raw.get("output", []):
        name = row.get("INVST_TP_NM", "").strip()
        val = float(str(row.get("NETBID_TRDVAL", "0")).replace(",", "") or 0)
        qty = float(str(row.get("NETBID_TRDVOL", "0")).replace(",", "") or 0)
        total = float(str(row.get("ACC_BID_TRDVAL", "0")).replace(",", "") or 0)
        out[name] = {"eok": round(val / EOK, 1), "qty": int(qty), "total": total}
    return out


def spot_by_day(days):
    """날짜별 코스피 현물 순매수(억): {"20261120": {"외국인": -2471.0, "기관": ..., "개인": ...}}"""
    from pykrx import stock

    df = stock.get_market_trading_value_by_date(days[0], days[-1], "KOSPI")
    out = {}
    for idx, row in df.iterrows():
        d = idx.strftime("%Y%m%d")
        out[d] = {
            "외국인": round(row.get("외국인합계", 0) / EOK, 1),
            "기관": round(row.get("기관합계", 0) / EOK, 1),
            "개인": round(row.get("개인", 0) / EOK, 1),
        }
    return out


def last_closed_day():
    """수급 확정치가 나오는 저녁 6시(한국시간) 전이면 오늘은 '아직 진행 중'으로 보고 빼요.
    GitHub 예약 실행이 늦어져 장중에 돌면, 반쪽짜리 오늘 숫자가 들어가는 걸 막으려는 거예요."""
    from datetime import timezone
    now = datetime.now(timezone(timedelta(hours=9)))
    if now.hour < 18:
        now -= timedelta(days=1)
    return now.strftime("%Y%m%d")


def vkospi_series(end_day, days=370):
    """코스피200 변동성지수(VKOSPI) 날짜별 종가: [("20261120", 53.18), ...] 오래된 것부터.
    한국거래소 [지수 > 파생 및 기타지수 > 개별지수 시세 추이] 화면과 같은 자료예요."""
    from pykrx.website.krx.krxio import KrxWebIo

    class IndexTrend(KrxWebIo):
        @property
        def bld(self):
            return "dbms/MDC/STAT/standard/MDCSTAT01201"

        def fetch(self, **params):
            return self.read(**params)

    start = (datetime.strptime(end_day, "%Y%m%d") - timedelta(days=days)).strftime("%Y%m%d")
    raw = IndexTrend().fetch(locale="ko_KR", indTpCd="1", idxIndCd="300", idxCd="1", idxCd2="300",
                             strtDd=start, endDd=end_day, csvxls_isNo="false")
    out = []
    for row in raw.get("output", []):
        d = str(row.get("TRD_DD", "")).replace("/", "")
        try:
            v = float(str(row.get("CLSPRC_IDX", "")).replace(",", ""))
        except ValueError:
            continue
        if d:
            out.append((d, v))
    if not out:
        print("  VKOSPI 응답 칸 이름을 확인하세요:", list((raw.get("output") or [{}])[0].keys()))
    return sorted(out)


def kospi_change(start, end):
    """날짜별 코스피 등락률(%)"""
    from pykrx import stock
    df = stock.get_index_ohlcv_by_date(start, end, "1001")
    closes = df["종가"].tolist()
    out = {}
    for i in range(1, len(closes)):
        out[df.index[i].strftime("%Y%m%d")] = round((closes[i] / closes[i - 1] - 1) * 100, 2)
    return out


VK_ZONES = [(20, "calm", "평상시"), (30, "normal", "다소 높음"), (50, "high", "높음"), (999, "extreme", "금융위기급")]


def vk_zone(v):
    for limit, code, label in VK_ZONES:
        if v < limit:
            return code, label
    return VK_ZONES[-1][1], VK_ZONES[-1][2]


def vk_note(spot5, vk5):
    """블로그의 '변동성 → 외국인 한도' 논리로 외국인 5일 현물과 VKOSPI 5일 변화를 겹쳐 읽어요."""
    if spot5 is None or vk5 is None:
        return None
    buy, calming = spot5 > SPOT_FLAT, vk5 < 0
    sell = spot5 < -SPOT_FLAT
    if buy and calming:
        return ("good", "변동성이 내려가며 외국인이 사는 중 → 한도가 열리는 매수라 이어질 가능성↑")
    if buy and not calming:
        return ("warn", "변동성이 오르는데 외국인이 사는 중 → 한도가 좁아지는 중이라 오래가기 어려울 수 있어요")
    if sell and not calming:
        return ("bad", "변동성↑ → 한도 축소 → 매도의 악순환 구간이에요")
    if sell and calming:
        return ("warn", "변동성은 진정 중인데 외국인은 아직 파는 중 → 한도 말고 다른 이유(업황 의심 등)를 의심해 볼 때예요")
    return ("", "외국인 현물이 중립이라 변동성과 겹쳐 읽기 어려워요")


def recent_trading_days(n):
    """코스피 현물 거래 기록에서 최근 n개 거래일을 뽑아요."""
    from pykrx import stock

    end = last_closed_day()
    start = (datetime.strptime(end, "%Y%m%d") - timedelta(days=n * 2 + 20)).strftime("%Y%m%d")
    df = stock.get_market_trading_value_by_date(start, end, "KOSPI")
    return [d.strftime("%Y%m%d") for d in df.index][-n:]


# ── 2. 해석 ────────────────────────────────────────────────────────
def side(v, flat):
    if v is None:
        return 0
    return 1 if v > flat else (-1 if v < -flat else 0)


QUAD = {
    (1, 1): ("both_buy", "현물·선물 동시 매수", "상승 쪽 확신이 커요"),
    (-1, 1): ("fut_only", "현물 매도 · 선물 매수", "반등 베팅·헤지 풀기·차익거래 중 하나예요. 다음 날 현물이 따라오는지 보세요"),
    (1, -1): ("hedge", "현물 매수 · 선물 매도", "종목은 사면서 지수 하락은 막아 두는 모양이에요"),
    (-1, -1): ("both_sell", "현물·선물 동시 매도", "하락 쪽 확신이 커요"),
}


def quad(spot, fut):
    key = (side(spot, SPOT_FLAT), side(fut, FUT_FLAT))
    if key in QUAD:
        return QUAD[key]
    return ("mixed", "뚜렷하지 않음", "한쪽이 중립 범위 안이라 방향을 말하기 어려워요")


# ── 3-2. 동시만기 체크 ──────────────────────────────────────────────
# 외국인이 한 달 동안 '현물 매도 + 선물 매수'를 쌓았다면, 그중 일부는 차익거래(매도차익) 포지션일 수 있어요.
# 만기일에 이걸 청산하면 선물은 저절로 정산되고, 판 현물을 다시 사야 해서 장 마감 무렵 현물 매수가 나와요.
# 반대('현물 매수 + 선물 매도' 누적 = 매수차익)면 만기일에 현물 매도가 나와요.
# 다만 이 누적이 정말 차익 포지션인지는 자료로 알 수 없고, 다음 월물로 넘기면(롤오버) 청산이 안 나와요.
# 그래서 '가능성' 한 줄로만 띄우고, 만기일 외국인 현물이 실제로 그쪽이었는지 채점해 쌓아요.
EXP_DAYS = 20          # 만기 전 며칠 누적을 볼지
EXP_MIN = 5000         # 선물·현물 누적이 각각 ±이 금액(억)을 넘어야 '차익형'으로 봐요
EXP_LOG = "expiry_log.json"


def expiry_day(year, month):
    """코스피200 선물 만기일 = 그 달 둘째 목요일."""
    d = datetime(year, month, 1)
    d += timedelta(days=(3 - d.weekday()) % 7 + 7)
    return d.strftime("%Y%m%d")


def next_quarter_expiry(after):
    """after(YYYYMMDD) 이후(같은 날 포함) 가장 가까운 분기 만기일(3·6·9·12월)."""
    y = int(after[:4])
    for yy in (y, y + 1):
        for m in (3, 6, 9, 12):
            e = expiry_day(yy, m)
            if e >= after:
                return e
    return None


def bdays_between(a, b):
    """a 다음 날부터 b까지 평일 수 (휴장일은 모르니 평일로만 셈)."""
    da, db = datetime.strptime(a, "%Y%m%d"), datetime.strptime(b, "%Y%m%d")
    n, d = 0, da
    while d < db:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


def exp_setup(hist, upto):
    """upto(포함)까지 EXP_DAYS 거래일의 외국인 선물·현물 누적과 모양."""
    keys = [k for k in sorted(hist) if k <= upto][-EXP_DAYS:]
    fut = round(sum((hist[k].get("fut_eok") or 0) for k in keys))
    spot = round(sum((hist[k].get("spot_foreign") or 0) for k in keys))
    if fut >= EXP_MIN and spot <= -EXP_MIN:
        kind, expect = "sell_arb", "buy"
    elif fut <= -EXP_MIN and spot >= EXP_MIN:
        kind, expect = "buy_arb", "sell"
    else:
        kind, expect = "none", None
    return {"from": keys[0] if keys else None, "to": upto, "n": len(keys), "fut": fut, "spot": spot,
            "kind": kind, "expect": expect}


def expiry_block(rows):
    """만기 전날엔 미리보기, 만기일엔 채점, 만기 뒤 5거래일까지는 지난 결과를 보여줘요."""
    try:
        hist = {}
        if os.path.exists("hedge_history.json"):
            with open("hedge_history.json", encoding="utf-8") as f:
                hist = json.load(f).get("days", {})
        for r in rows:                         # 오늘 막 받은 날도 넣어요 (hedge 는 이 스크립트 뒤에 돌아요)
            hist[r["date"]] = {**hist.get(r["date"], {}), "fut_eok": r["fut_foreign"], "spot_foreign": r["spot_foreign"]}
        log = []
        if os.path.exists(EXP_LOG):
            with open(EXP_LOG, encoding="utf-8") as f:
                log = json.load(f)
        today = rows[-1]["date"]
        exp = next_quarter_expiry(today)
        out = {"settings": {"days": EXP_DAYS, "min": EXP_MIN}}
        if exp == today:
            prev = [k for k in sorted(hist) if k < today]
            setup = exp_setup(hist, prev[-1]) if prev else None
            spot = rows[-1]["spot_foreign"]
            res = None
            if setup and setup["expect"] and spot is not None:
                want = 1 if setup["expect"] == "buy" else -1
                sd = side(spot, SPOT_FLAT)
                res = "hit" if sd == want else ("miss" if sd == -want else "flat")
            entry = {"date": today, "setup": setup, "spot": spot, "kospi_chg": rows[-1].get("kospi_chg"), "result": res}
            log = [x for x in log if x["date"] != today] + [entry]
            with open(EXP_LOG, "w", encoding="utf-8") as f:
                json.dump(log, f, ensure_ascii=False, indent=1)
            out.update({"mode": "today", **entry})
        elif exp and bdays_between(today, exp) == 1:
            out.update({"mode": "tomorrow", "date": exp, "setup": exp_setup(hist, today)})
        elif log and bdays_between(log[-1]["date"], today) <= 5:
            out.update({"mode": "after", **log[-1]})
        else:
            return None
        graded = [x for x in log if x.get("result") in ("hit", "miss", "flat")]
        out["record"] = {"n": len(graded), "hit": sum(x["result"] == "hit" for x in graded)}
        return out
    except Exception as e:
        print("  만기 체크 실패(나머지는 그대로 저장):", e)
        return None


# ── 4. 외국인 수급과 코스피는 얼마나 같이 움직이나 ──────────────────────
CORR_SINCE = "20261001"   # ① 누적 비교를 시작할 날 (블로그가 말한 '10월 이후')


def pearson(xs, ys):
    """상관계수: −1(정반대) ~ 0(무관) ~ +1(똑같이)"""
    n = len(xs)
    if n < 5:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    return round(sxy / (sxx * syy) ** 0.5, 2)


def hit_rate(xs, ys):
    """외국인이 산 날 오르고 판 날 내린 비율(%). 블로그의 '날마다 맞아떨어졌다'를 그대로 세요."""
    pairs = [(x, y) for x, y in zip(xs, ys) if x != 0 and y != 0]
    if not pairs:
        return None
    return round(sum((x > 0) == (y > 0) for x, y in pairs) / len(pairs) * 100)


def corr_block(end_day):
    try:
        from pykrx import stock
        start = (datetime.strptime(min(CORR_SINCE, end_day), "%Y%m%d") - timedelta(days=60)).strftime("%Y%m%d")
        flow = stock.get_market_trading_value_by_date(start, end_day, "KOSPI")
        idx = stock.get_index_ohlcv_by_date(start, end_day, "1001")
        closes = {d.strftime("%Y%m%d"): float(c) for d, c in zip(idx.index, idx["종가"])}
        foreign = {d.strftime("%Y%m%d"): float(v) / EOK for d, v in zip(flow.index, flow["외국인합계"])}
        days = sorted(d for d in closes if d in foreign)
        ret = {days[i]: (closes[days[i]] / closes[days[i - 1]] - 1) * 100 for i in range(1, len(days))}
        rdays = [d for d in days if d in ret]

        # ① 누적(수준) 비교: 10월 이후 외국인 누적 순매수 선 vs 코스피 지수 선
        lv = [d for d in days if d >= CORR_SINCE]
        cum, acc = [], 0.0
        for d in lv:
            acc += foreign[d]
            cum.append(acc)
        level = pearson(cum, [closes[d] for d in lv])

        def daily(n):
            ds = rdays[-n:]
            xs, ys = [foreign[d] for d in ds], [ret[d] for d in ds]
            return {"r": pearson(xs, ys), "hit": hit_rate(xs, ys), "n": len(ds)}

        # ③ 오늘 외국인 → 다음 날 코스피
        ds = rdays[-61:]
        lead_x = [foreign[ds[i]] for i in range(len(ds) - 1)]
        lead_y = [ret[ds[i + 1]] for i in range(len(ds) - 1)]
        lead = {"r": pearson(lead_x, lead_y), "hit": hit_rate(lead_x, lead_y), "n": len(lead_x)}

        d20, d60 = daily(20), daily(60)
        notes = []
        if level is not None and d20["r"] is not None:
            if level >= 0.8 and d20["r"] < 0.6:
                notes.append("큰 흐름(누적)은 거의 같이 갔지만, 하루하루는 그보다 덜 맞아요")
            elif d20["r"] >= 0.6:
                notes.append("하루 단위로도 외국인이 시장을 끌고 가는 장이에요")
            else:
                notes.append("외국인 말고 다른 힘(개인·기관·연기금 등)도 시장을 움직이고 있어요")
        if d20["r"] is not None and d60["r"] is not None and d20["r"] - d60["r"] >= 0.15:
            notes.append("최근 20일 들어 외국인 영향력이 더 세졌어요")
        elif d20["r"] is not None and d60["r"] is not None and d60["r"] - d20["r"] >= 0.15:
            notes.append("최근 20일 들어 외국인 영향력이 약해졌어요")
        if lead["r"] is not None and abs(lead["r"]) < 0.2:
            notes.append("오늘 외국인 수급으로 내일 코스피를 맞히기는 어려워요")

        return {"since": lv[0] if lv else None, "end": end_day, "level": level,
                "daily20": d20, "daily60": d60, "lead": lead, "notes": notes}
    except Exception as e:
        print("  상관계수 계산 실패(나머지는 그대로 저장):", e)
        return None


VK_LINES = [60, 50, 40, 30, 20]   # 통과를 지켜볼 기준선

# ── VKOSPI 장기 위치 ───────────────────────────────────────────────
# 1년 순위만 보면 '1년 내내 높았던 해'에는 높은 값도 중간처럼 보여요(2026년이 그래요).
# 그래서 고정된 10년(2016~2025) 분포와도 비교해요. 이 기간은 안 바뀌니까 처음 한 번만 받아 파일로 둬요.
LONG_FILE = "vkospi_longrun.json"
LONG_START, LONG_END = "20160101", "20251231"


def vkospi_longrun():
    """2016~2025년 VKOSPI 종가를 정렬해 둔 목록. 파일이 있으면 읽고, 없으면 1년씩 나눠 받아 저장해요."""
    if os.path.exists(LONG_FILE):
        try:
            with open(LONG_FILE, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("start") == LONG_START and d.get("end") == LONG_END and len(d.get("values", [])) > 1000:
                return d["values"]
        except (ValueError, OSError):
            pass
    vals = {}
    cur = datetime.strptime(LONG_START, "%Y%m%d")
    last = datetime.strptime(LONG_END, "%Y%m%d")
    while cur <= last:                        # KRX 화면은 한 번에 받는 기간이 제한될 수 있어서 1년씩
        stop = min(cur + timedelta(days=364), last)
        for d, v in vkospi_series(stop.strftime("%Y%m%d"), days=(stop - cur).days):
            vals[d] = v
        cur = stop + timedelta(days=1)
        time.sleep(1)
    out = sorted(round(v, 2) for v in vals.values())
    if len(out) < 1000:
        raise RuntimeError(f"10년 VKOSPI가 {len(out)}일치뿐이에요")
    with open(LONG_FILE, "w", encoding="utf-8") as f:
        json.dump({"start": LONG_START, "end": LONG_END, "values": out}, f, separators=(",", ":"))
    print(f"  VKOSPI 10년 분포 저장: {len(out)}일치")
    return out


def long_position(base, now, year_vals):
    """지금 값이 10년 분포에서 어디인지 + 최근 1년이 10년 기준으로 어떤 국면인지."""
    def q(p):
        return base[min(len(base) - 1, int(round(p / 100 * (len(base) - 1))))]
    return {"base": LONG_START[:4] + "~" + LONG_END[:4],
            "above_pct": round(sum(1 for v in base if v < now) / len(base) * 100, 1),   # 이 값보다 낮았던 날 비율
            "median": q(50), "p90": q(90), "max": base[-1],
            "year_median": round(statistics.median(year_vals), 2),
            "year_low": round(min(year_vals), 2)}


def vk_turn(vk):
    """VKOSPI가 고점에서 얼마나 꺾였는지, 최근 어떤 선을 위·아래로 통과했는지."""
    vals = [v for _, v in vk]
    dates = [d for d, _ in vk]
    now = vals[-1]
    win = vals[-20:]
    peak = max(win)
    peak_i = len(vals) - len(win) + win.index(peak)
    drop = round((now / peak - 1) * 100, 1)          # 20일 고점 대비 %
    days_since = len(vals) - 1 - peak_i
    if drop <= -20:
        code, label = "calm", "뚜렷한 진정 (고점 대비 20% 이상 하락)"
    elif drop <= -10:
        code, label = "turn", "꺾임 확인 (고점 대비 10% 이상 하락)"
    elif days_since <= 2:
        code, label = "rising", "고점 부근 (공포가 커지는 중)"
    else:
        code, label = "flat", "고점 아래서 머무는 중 (아직 꺾였다고 보기 일러요)"

    # 최근 10거래일 안에 기준선을 통과한 날
    crosses = []
    for i in range(max(1, len(vals) - 10), len(vals)):
        for line in VK_LINES:
            if vals[i - 1] >= line > vals[i]:
                crosses.append({"date": dates[i], "line": line, "dir": "down"})
            elif vals[i - 1] < line <= vals[i]:
                crosses.append({"date": dates[i], "line": line, "dir": "up"})
    below = max((line for line in VK_LINES if line < now), default=None)   # 아래로 내려가며 다음에 통과할 선
    return {"peak": peak, "peak_date": dates[peak_i], "drop": drop, "days_since": days_since,
            "code": code, "label": label, "crosses": crosses[-4:], "next_line": below}


def long_block(now, year_vals):
    try:
        return long_position(vkospi_longrun(), now, year_vals)
    except Exception as e:                    # 장기 위치는 '있으면 좋은' 정보라 실패해도 카드는 그대로
        print("  VKOSPI 장기 위치 건너뜀:", e)
        return None


def vkospi_block(rows):
    """VKOSPI 카드에 들어갈 숫자들. 실패해도 나머지 카드는 살아 있게 None 을 돌려줘요."""
    try:
        end = rows[-1]["date"]
        vk = [x for x in vkospi_series(end) if x[0] <= end]
        if len(vk) < 21:
            return None
        vals = [v for _, v in vk]
        now = vals[-1]
        zone, zone_label = vk_zone(now)
        kchg = kospi_change(rows[0]["date"], end)
        vk_by_day = dict(vk)
        for r in rows:                      # 선물 카드 표에도 날짜별 VKOSPI·코스피 등락을 붙여요
            r["vkospi"] = vk_by_day.get(r["date"])
            r["kospi_chg"] = kchg.get(r["date"])
        last_k = kchg.get(end)
        daily = round(now / 15.8, 2)        # 하루 예상 폭(1 표준편차) = VKOSPI ÷ √250
        spot5 = round(sum(r["spot_foreign"] or 0 for r in rows[-5:]), 1)
        vk5 = round(now - vals[-6], 2)
        note = vk_note(spot5, vk5)
        return {
            "date": vk[-1][0], "value": now, "zone": zone, "zone_label": zone_label,
            "chg1": round(now - vals[-2], 2), "chg5": vk5, "chg20": round(now - vals[-21], 2),
            "high52": max(vals[-250:]), "low52": min(vals[-250:]),
            "pct_rank": round(sum(v <= now for v in vals[-250:]) / len(vals[-250:]) * 100),
            "daily_range": daily, "month_range": round(now / 3.46, 1),
            "kospi_chg": last_k,
            "kospi_in_range": (abs(last_k) <= daily) if last_k is not None else None,
            # 변동성 타깃팅: 같은 손실 한도라면 투자 한도는 변동성에 반비례해요
            "cap_vs20": round(20 / now, 2), "cap_if30": round(now / 30, 2),
            "note": note,
            "turn": vk_turn(vk),
            "long": long_block(now, vals[-250:]),
            "series": [{"date": d, "v": v} for d, v in vk[-60:]],
        }
    except Exception as e:
        print("  VKOSPI 수집 실패(나머지는 그대로 저장):", e)
        return None


def main():
    days = recent_trading_days(DAYS + 1)   # 전날 비교용으로 하루 더
    print("거래일:", days[0], "~", days[-1])
    spot = spot_by_day(days)

    rows = []
    for d in days:
        f = futures_by_investor(d)
        if not f or f.get("합계", {}).get("total", 0) == 0:
            print("  선물 자료 없음, 건너뜀:", d)
            continue
        fo = f.get("외국인", {})
        s = spot.get(d, {})
        code, label, _ = quad(s.get("외국인"), fo.get("eok"))
        rows.append({
            "date": d,
            "fut_foreign": fo.get("eok"), "fut_foreign_qty": fo.get("qty"),
            "fut_inst": f.get("기관합계", {}).get("eok"), "fut_indiv": f.get("개인", {}).get("eok"),
            "spot_foreign": s.get("외국인"), "spot_inst": s.get("기관"), "spot_indiv": s.get("개인"),
            "quad": code, "label": label,
        })
        print(f"  {d}: 선물 외국인 {fo.get('eok')}억 / 현물 외국인 {s.get('외국인')}억 → {label}")
        time.sleep(0.5)

    if not rows:
        raise RuntimeError("선물 자료를 하나도 받지 못했어요.")

    last = rows[-1]
    prev = rows[-2] if len(rows) >= 2 else None
    _, label, meaning = quad(last["spot_foreign"], last["fut_foreign"])

    # 외국인 선물이 같은 방향으로 며칠째인지
    streak, sign = 0, side(last["fut_foreign"], 0)
    for r in reversed(rows):
        if sign != 0 and side(r["fut_foreign"], 0) == sign:
            streak += 1
        else:
            break

    # 어제 선물로 반등에 걸었다면, 오늘 현물이 따라왔는지
    follow = None
    if prev and side(prev["fut_foreign"], FUT_FLAT) == 1 and side(prev["spot_foreign"], SPOT_FLAT) <= 0:
        s = side(last["spot_foreign"], SPOT_FLAT)
        follow = {"prev_date": prev["date"],
                  "result": "followed" if s == 1 else ("not_yet" if s == 0 else "failed")}

    data = {
        "version": 1,
        "date": last["date"],
        "product": "코스피200 선물 (정규+야간)",
        "settings": {"fut_flat": FUT_FLAT, "spot_flat": SPOT_FLAT},
        "summary": {
            "quad": last["quad"], "label": label, "meaning": meaning,
            "fut_streak": streak * (1 if sign >= 0 else -1),
            "fut_5d": round(sum(r["fut_foreign"] or 0 for r in rows[-5:]), 1),
            "spot_5d": round(sum(r["spot_foreign"] or 0 for r in rows[-5:]), 1),
            "follow": follow,
        },
        "days": rows[-DAYS:],
        "vkospi": vkospi_block(rows),
        "corr": corr_block(rows[-1]["date"]),
    }
    data["expiry"] = expiry_block(rows)     # vkospi_block 이 kospi_chg 를 붙인 뒤에 불러요
    with open("futures.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("저장 완료:", data["date"], label)


if __name__ == "__main__":
    main()
