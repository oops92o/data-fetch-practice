"""
외국인 매크로 역풍 카드용 자료를 모아 macro.json 으로 저장합니다.

외국인이 달러를 원화로 바꿔 한국 주식을 살 때 부담이 되는 바깥 변수 5개를 신호등으로 보여 주고,
실제 외국인 순매수와 나란히 놓아 "역풍인데 사는 중" 같은 엇갈림을 잡아내요.
같은 규칙을 지난 2년에 그대로 적용해서, 역풍이 높았던 날 뒤에 실제로 외국인 매수와 코스피가
약했는지도 채점해요(규칙이 맞는지 확인하는 용도).

원자료
  - 매크로 5개: 야후 파이낸스 일봉 (API 키 필요 없음)
      미 10년물 ^TNX · 달러인덱스 DX-Y.NYB · 원/달러 KRW=X · 엔/달러 JPY=X · WTI CL=F
  - 코스피 지수와 외국인 순매수: pykrx (저장소 Secrets 의 KRX_ID / KRX_PW, 다른 스크립트와 같아요)

── 이렇게 읽어요 ─────────────────────────────────────────────────
  역풍(빨강) 2점, 주의(노랑) 1점, 중립 0점, 순풍(초록) 0점으로 더해 0~10점 '역풍 점수'를 만들어요.
  0~2 낮음 · 3~5 중간 · 6 이상 높음.
  미국 지표는 한국 장이 열리기 전에 나오니까, 채점할 때는 그날 아침까지 알 수 있던 숫자만 써요.
"""

import json
import time
import urllib.parse
import urllib.request
from bisect import bisect_left
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
EOK = 1e8

# ── 내 입맛대로 바꾸는 설정 ─────────────────────────────────────────
LOOKBACK = 20          # '최근 변화'를 몇 거래일로 볼지
FLOW_FLAT = 3000       # 외국인 5일 순매수 ±이 금액(억) 안이면 '중립'
BACKTEST_YEARS = 2     # 채점에 쓸 기간
SPARK_DAYS = 60        # 카드 아래 작은 그래프 길이

# 지표마다 역풍/주의/순풍 기준. chg 는 LOOKBACK 일 변화(금리는 %p, 나머지는 %)
INDICATORS = [
    {"key": "us10y", "name": "미 10년물 금리", "sym": "^TNX", "unit": "%", "chg_kind": "pt",
     "head": {"chg": 0.25, "level": 5.0}, "caution": {"chg": 0.10, "level": 4.75}, "tail": {"chg": -0.25},
     "why_head": "안전한 미국 국채만 들고 있어도 이자가 높아 신흥국 주식의 매력이 줄어요",
     "why_tail": "금리가 내려 위험자산으로 돈이 돌기 쉬워요"},
    {"key": "dxy", "name": "달러인덱스", "sym": "DX-Y.NYB", "unit": "", "chg_kind": "pct",
     "head": {"chg": 2.0, "near_high": 1.0}, "caution": {"chg": 1.0}, "tail": {"chg": -2.0},
     "why_head": "달러가 전반적으로 강해 신흥국 통화가 눌리기 쉬워요",
     "why_tail": "달러가 약해져 신흥국으로 돈이 들어오기 쉬워요"},
    {"key": "usdkrw", "name": "원/달러", "sym": "KRW=X", "unit": "원", "chg_kind": "pct",
     "head": {"chg": 2.0}, "caution": {"chg": 1.0}, "tail": {"chg": -2.0},
     "why_head": "원화가 실제로 약해지는 중 — 외국인 환차손 논리가 작동하는 구간이에요",
     "why_tail": "원화가 강해지는 중 — 외국인은 환차익까지 기대할 수 있어요"},
    {"key": "usdjpy", "name": "엔/달러", "sym": "JPY=X", "unit": "엔", "chg_kind": "pct",
     "head": {"chg": 3.0, "level": 160.0}, "caution": {"chg": 1.5, "level": 155.0, "fall": -5.0},
     "tail": {"chg": -3.0},
     "why_head": "엔화 약세가 심해 일본과 경쟁하는 수출주에 부담, 아시아 통화도 같이 눌리기 쉬워요",
     "why_tail": "엔화가 강해져 수출 경쟁 부담이 줄어요",
     "why_fall": "엔화가 너무 빨리 강해짐 — 엔 캐리 청산(2024년 8월 같은 급락) 위험이 있어요"},
    {"key": "wti", "name": "WTI 유가", "sym": "CL=F", "unit": "$", "chg_kind": "pct",
     "head": {"chg": 10.0}, "caution": {"chg": 5.0}, "tail": {"chg": -10.0},
     "why_head": "유가 급등은 원자재 수입국인 한국 무역수지와 물가에 부담이에요",
     "why_tail": "유가가 내려 수입 부담이 줄어요"},
]

STATE_LABEL = {"head": "역풍", "caution": "주의", "neutral": "중립", "tail": "순풍"}
STATE_POINT = {"head": 2, "caution": 1, "neutral": 0, "tail": 0}


# ── 1. 받아 오기 ───────────────────────────────────────────────────
def yahoo_daily(sym, years):
    """야후 파이낸스 일봉 종가. [("20261202", 5.08), ...] 날짜 오름차순."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(sym) +
           "?range=" + str(years + 1) + "y&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    last_err = None
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                data = json.load(res)
            r = data["chart"]["result"][0]
            tz = r.get("meta", {}).get("gmtoffset", 0)
            closes = r["indicators"]["quote"][0]["close"]
            out = {}
            for ts, c in zip(r["timestamp"], closes):
                if c is None:
                    continue
                d = datetime.fromtimestamp(ts + tz, timezone.utc).strftime("%Y%m%d")
                out[d] = float(c)          # 같은 날짜가 두 번 오면 나중 값(최신)으로
            rows = sorted(out.items())
            if sym == "^TNX" and rows and rows[-1][1] > 20:   # 예전 형식(×10)이면 %로 바꿔요
                rows = [(d, v / 10) for d, v in rows]
            return rows
        except Exception as e:
            last_err = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(sym + " 받기 실패: " + str(last_err))


def krx_daily(start, end):
    """코스피 종가와 외국인 순매수(억). 기간이 길면 1년씩 나눠 받아요."""
    from pykrx import stock
    closes, foreign = {}, {}
    s = datetime.strptime(start, "%Y%m%d")
    e = datetime.strptime(end, "%Y%m%d")
    while s <= e:
        chunk_end = min(s + timedelta(days=364), e)
        a, b = s.strftime("%Y%m%d"), chunk_end.strftime("%Y%m%d")
        idx = stock.get_index_ohlcv_by_date(a, b, "1001")
        for d, c in zip(idx.index, idx["종가"]):
            closes[d.strftime("%Y%m%d")] = float(c)
        flow = stock.get_market_trading_value_by_date(a, b, "KOSPI")
        for d, v in zip(flow.index, flow["외국인합계"]):
            foreign[d.strftime("%Y%m%d")] = round(float(v) / EOK, 1)
        s = chunk_end + timedelta(days=1)
        time.sleep(1)
    days = sorted(d for d in closes if d in foreign)
    return days, closes, foreign


def last_closed_day():
    """수급 확정치가 나오는 저녁 6시 전이면 오늘은 빼요 (다른 스크립트와 같은 규칙)."""
    now = datetime.now(KST)
    if now.hour < 18:
        now -= timedelta(days=1)
    return now.strftime("%Y%m%d")


# ── 2. 판정 ────────────────────────────────────────────────────────
def change(vals, i, kind):
    """i 번째 값의 LOOKBACK 일 변화. 자료가 모자라면 None."""
    j = i - LOOKBACK
    if j < 0:
        return None
    if kind == "pt":
        return vals[i] - vals[j]
    return (vals[i] / vals[j] - 1) * 100


def judge(ind, level, chg, high52):
    """한 지표의 상태와 이유. ('head', 이유) 처럼 돌려줘요."""
    h, c, t = ind["head"], ind["caution"], ind["tail"]
    if chg is None:
        return "neutral", "자료가 모자라요"
    if chg >= h["chg"] or ("level" in h and level >= h["level"]):
        return "head", ind["why_head"]
    if "near_high" in h and high52 and level >= high52 * (1 - h["near_high"] / 100):
        return "head", "52주 최고치 부근이에요 — " + ind["why_head"]
    if "fall" in c and chg <= c["fall"]:
        return "caution", ind["why_fall"]
    if chg >= c["chg"] or ("level" in c and level >= c["level"]):
        return "caution", "역풍 기준엔 못 미치지만 부담 쪽으로 움직이는 중이에요"
    if chg <= t["chg"]:
        return "tail", ind["why_tail"]
    return "neutral", "크게 움직이지 않았어요"


def pressure_word(score):
    if score >= 6:
        return "high", "높음"
    if score >= 3:
        return "mid", "중간"
    return "low", "낮음"


def flow_word(v):
    if v >= FLOW_FLAT:
        return "buy"
    if v <= -FLOW_FLAT:
        return "sell"
    return "flat"


VERDICT = {
    ("high", "buy"): ("diverge", "엇갈림: 바깥 역풍에도 외국인은 사는 중",
                      "업종·실적 요인이 매크로를 이기는 구간이에요. 매수가 꺾이는 날이 진짜 신호라, 외국인 5일 합계가 중립 아래로 내려오는지 지켜보세요."),
    ("high", "sell"): ("aligned", "같은 방향: 역풍과 외국인 매도가 겹침",
                       "금리·달러가 외국인을 밀어내는 논리대로 움직이는 구간이에요. 역풍 칸이 줄어들기 전까지는 반등이 나와도 짧을 수 있어요."),
    ("high", "flat"): ("watch", "역풍은 높은데 외국인은 관망",
                       "아직 방향을 정하지 않았어요. 원/달러 칸이 빨강으로 바뀌면 매도 쪽으로 기울기 쉬워요."),
    ("mid", "buy"): ("ok", "부담은 있지만 외국인 매수가 이기는 중",
                     "역풍 칸이 더 늘어나는지만 확인하면 돼요."),
    ("mid", "sell"): ("watch", "부담 중간 + 외국인 매도",
                      "매크로가 매도 이유 중 하나일 수 있어요. 업종별 매도(반도체 등)와 같이 보세요."),
    ("mid", "flat"): ("neutral", "부담 중간, 외국인 관망", "뚜렷한 신호는 없어요."),
    ("low", "buy"): ("tail", "순풍: 바깥 환경도 수급도 우호적", "매크로가 외국인 매수를 돕는 구간이에요."),
    ("low", "sell"): ("other", "매크로 탓은 아닌 매도",
                      "바깥 변수는 조용한데 외국인이 팔아요. 차익실현·업종 이슈·지수 리밸런싱 같은 다른 이유를 찾아보세요."),
    ("low", "flat"): ("neutral", "조용함", "바깥 부담도 외국인 움직임도 작아요."),
}


# ── 3. 지금 상태 ───────────────────────────────────────────────────
def current_items(series):
    items, score = [], 0
    for ind in INDICATORS:
        rows = series.get(ind["key"])
        if not rows or len(rows) <= LOOKBACK:
            items.append({"key": ind["key"], "name": ind["name"], "state": "neutral",
                          "label": "자료 없음", "why": "이번에는 받아 오지 못했어요", "missing": True})
            continue
        dates = [d for d, _ in rows]
        vals = [v for _, v in rows]
        i = len(vals) - 1
        chg = change(vals, i, ind["chg_kind"])
        chg5 = (vals[i] - vals[i - 5]) if ind["chg_kind"] == "pt" else (vals[i] / vals[i - 5] - 1) * 100
        high52 = max(vals[-252:])
        state, why = judge(ind, vals[i], chg, high52)
        score += STATE_POINT[state]
        items.append({
            "key": ind["key"], "name": ind["name"], "unit": ind["unit"], "chg_kind": ind["chg_kind"],
            "date": dates[i], "value": round(vals[i], 3 if ind["key"] == "us10y" else 2),
            "chg5": round(chg5, 2), "chg20": round(chg, 2), "high52": round(high52, 2),
            "low52": round(min(vals[-252:]), 2),
            "state": state, "label": STATE_LABEL[state], "why": why,
            "spark": [round(v, 3) for v in vals[-SPARK_DAYS:]],
        })
    return items, score


# ── 4. 지난 2년 채점 ───────────────────────────────────────────────
def state_on(series, kday):
    """한국 거래일 kday 아침까지 알 수 있던 숫자로 계산한 역풍 점수와 지표별 상태."""
    score, states = 0, {}
    for ind in INDICATORS:
        rows = series.get(ind["key"])
        if not rows:
            states[ind["key"]] = None
            continue
        dates = [d for d, _ in rows]
        i = bisect_left(dates, kday) - 1          # kday 보다 앞선 마지막 날
        if i < LOOKBACK:
            return None, None
        vals = [v for _, v in rows[: i + 1]]
        lo = max(0, i - 251)
        st, _ = judge(ind, vals[i], change(vals, i, ind["chg_kind"]), max(vals[lo: i + 1]))
        states[ind["key"]] = st
        score += STATE_POINT[st]
    return score, states


def summarize(rows, name):
    rows = [r for r in rows if r["f5"] is not None]
    if not rows:
        return {"name": name, "n": 0}
    n = len(rows)

    def avg(k):
        xs = [r[k] for r in rows if r[k] is not None]
        return round(sum(xs) / len(xs), 2) if xs else None

    def pos(k):
        xs = [r[k] for r in rows if r[k] is not None]
        return round(sum(1 for x in xs if x > 0) / len(xs) * 100) if xs else None

    return {"name": name, "n": n,
            "ret5": avg("r5"), "ret10": avg("r10"), "up5": pos("r5"),
            "flow5": round(sum(r["f5"] for r in rows) / n), "buy5": pos("f5")}


def backtest(series, kdays, closes, foreign):
    recs = []
    for i in range(1, len(kdays)):
        d = kdays[i]
        score, states = state_on(series, d)
        if score is None:
            continue
        prev_close = closes[kdays[i - 1]]

        def fwd_ret(n):
            j = i - 1 + n
            return round((closes[kdays[j]] / prev_close - 1) * 100, 2) if j < len(kdays) else None

        f5 = round(sum(foreign[x] for x in kdays[i: i + 5]), 1) if i + 5 <= len(kdays) else None
        past5 = sum(foreign[x] for x in kdays[max(0, i - 5): i])   # 그날 아침까지 지난 5일
        upto5 = sum(foreign[x] for x in kdays[max(0, i - 4): i + 1])  # 그날 마감까지 5일 (그래프용)
        recs.append({"date": d, "score": score, "states": states, "r5": fwd_ret(5), "r10": fwd_ret(10),
                     "f5": f5, "past5": round(past5, 1), "upto5": round(upto5, 1)})

    groups = [summarize(recs, "전체")]
    for code, word in [("low", "낮음 (0~2)"), ("mid", "중간 (3~5)"), ("high", "높음 (6+)")]:
        groups.append(summarize([r for r in recs if pressure_word(r["score"])[0] == code], "역풍 " + word))
    groups.append(summarize([r for r in recs if r["states"].get("usdkrw") == "head"], "원/달러 칸 역풍"))
    groups.append(summarize([r for r in recs if pressure_word(r["score"])[0] == "high" and r["past5"] >= FLOW_FLAT],
                            "역풍 높음 + 외국인 매수 중"))
    return recs, groups


# ── 5. 묶기 ────────────────────────────────────────────────────────
def build():
    end = last_closed_day()
    start = (datetime.strptime(end, "%Y%m%d") - timedelta(days=365 * BACKTEST_YEARS + 60)).strftime("%Y%m%d")

    series, failed = {}, []
    for ind in INDICATORS:
        try:
            series[ind["key"]] = yahoo_daily(ind["sym"], BACKTEST_YEARS)
            print(" ", ind["name"], "받음:", len(series[ind["key"]]), "일, 마지막", series[ind["key"]][-1])
        except Exception as e:
            print(" ", ind["name"], "실패:", e)
            failed.append(ind["name"])
    if len(failed) == len(INDICATORS):
        raise RuntimeError("매크로 자료를 하나도 못 받았어요")

    items, score = current_items(series)
    pcode, pword = pressure_word(score)

    out = {"version": 1, "updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
           "settings": {"lookback": LOOKBACK, "flow_flat": FLOW_FLAT},
           "items": items, "failed": failed,
           "pressure": {"score": score, "max": 2 * len(INDICATORS), "code": pcode, "label": pword,
                        "head": sum(1 for x in items if x["state"] == "head"),
                        "caution": sum(1 for x in items if x["state"] == "caution"),
                        "tail": sum(1 for x in items if x["state"] == "tail")}}

    try:
        kdays, closes, foreign = krx_daily(start, end)
        f5 = round(sum(foreign[d] for d in kdays[-5:]), 1)
        f20 = round(sum(foreign[d] for d in kdays[-20:]), 1)
        fw = flow_word(f5)
        code, title, text = VERDICT[(pcode, fw)]
        out["flow"] = {"date": kdays[-1], "today": foreign[kdays[-1]], "sum5": f5, "sum20": f20, "word": fw}
        recs, groups = backtest(series, kdays, closes, foreign)
        out["backtest"] = {"since": recs[0]["date"] if recs else None, "until": recs[-1]["date"] if recs else None,
                           "groups": groups}

        # 지금 조합과 같은 과거 날들: 다음 5일 외국인 매수가 이어졌나
        same = [r for r in recs if r["f5"] is not None and pressure_word(r["score"])[0] == pcode
                and flow_word(r["past5"]) == fw]
        if len(same) >= 15:
            keep = sum(1 for r in same if r["f5"] > 0)
            text += " 지난 2년 같은 조합 {}일 중 다음 5일 외국인 순매수가 플러스였던 날 {}%, 코스피 5일 평균 {:+.2f}%.".format(
                len(same), round(keep / len(same) * 100),
                sum(r["r5"] for r in same if r["r5"] is not None) / max(1, len([r for r in same if r["r5"] is not None])))
        out["verdict"] = {"code": code, "title": title, "text": text}

        # 최근 60거래일 역풍 점수와 외국인 5일 합계 (그래프용)
        tail = recs[-SPARK_DAYS:]
        out["history"] = [{"date": r["date"], "score": r["score"], "flow5": r["upto5"]} for r in tail]
    except Exception as e:
        print("  외국인 수급·채점 실패(매크로 칸은 그대로 저장):", e)
        out["verdict"] = {"code": "neutral", "title": "역풍 " + pword + " (" + str(score) + "점)",
                          "text": "외국인 수급을 받아 오지 못해서 엇갈림 판정은 건너뛰었어요."}

    with open("macro.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("저장: macro.json · 역풍", score, "점(" + pword + ") ·", out["verdict"]["title"])


if __name__ == "__main__":
    build()
