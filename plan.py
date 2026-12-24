"""
오늘의 기준선 + 자동 채점 → plan.json

매일 저녁 '다음 거래일 질문'을 미리 정해 두고, 그날 장이 끝나면 저절로 채점합니다.
풀다 카드처럼 기준선을 세우되, 두 가지는 다르게 해요.
  1. 기준선은 공식으로만 정해요 (피벗). 장이 끝난 뒤 '6p 차로 지켰다' 같은 선을 새로 붙이지 않아요.
  2. 종가만 채점하지 않아요. 장중에 기준선을 넘었다가 되밀린 것도 기록해요.

── 기준선 (그날 고가 H · 저가 L · 종가 C) ─────────────────────────
  중심선 P  = (H + L + C) / 3
  위 기준선 R1 = 2P − L   : 넘어서 마감하면 '반등 확인'
  아래 기준선 S1 = 2P − H : 깨고 마감하면 '하락 연장'
  큰 기준   = 최근 20거래일 최저 종가

── 질문과 답 ──────────────────────────────────────────────────────
  질문: "다음 거래일에 코스피가 상승 마감할까?"
  답은 대시보드 판정 점수로 자동으로 정해요 (강 2점, 약 1점, '해석' 꼬리표는 빼요).
    시장 폭 판정(market.json) · 선물·공매도 요인(hedge.json) · 매크로 역풍(macro.json)
  한쪽이 2점 이상이고 반대쪽의 두 배 이상이면 그쪽으로 답하고, 아니면 '보류'.

── 잠금 ───────────────────────────────────────────────────────────
  다음 날 아침 9시(개장)가 지나면 그 질문은 더 이상 바뀌지 않아요.
  (아침 8시 10분 매크로 실행 때 밤사이 미국 장을 반영해 한 번 더 고칠 수는 있어요.)

── 과거 비슷한 날 ──────────────────────────────────────────────────
  코스피가 하루 ±3% 넘게 움직인 날이면, 2010년부터 같은 방향으로 3% 넘게 움직인 날들을 모아
  '다음 날 / 5거래일 뒤에 어땠나'를 plan.json 의 big_move 에 적어요 (저녁 텔레그램에 한 줄).
  긴 시세는 kospi_longrun.json 에 한 번 받아 두고, 그 뒤로는 새 날짜만 이어 붙여요.

인터넷은 코스피 지수 시세를 받을 때만 써요. 나머지는 저장소의 json 파일만 읽어요.
"""

import json
import os
import statistics
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
KEEP = 60              # 채점 기록을 며칠치 남길지
LOW_DAYS = 20          # '큰 기준' 최저 종가를 볼 기간
STAT_DAYS = 120        # 기준선 신뢰도를 볼 기간
LOCK_HOUR = 9          # 다음 날 이 시각(한국시간)부터 질문 잠금
MIN_PTS = 2            # 답을 내려면 한쪽 점수가 최소 이만큼
RATIO = 2.0            #   그리고 반대쪽의 이 배수 이상
BIG_MOVE = 3.0         # 하루 이만큼(%) 넘게 움직인 날은 '과거 비슷한 날'을 찾아봐요
LONG_FILE = "kospi_longrun.json"
LONG_START = "20100101"


# ── 1. 계산 (인터넷 없이 돌아가는 순수 계산) ─────────────────────────
def pivots(h, l, c):
    p = (h + l + c) / 3
    return {"p": round(p, 2), "r1": round(2 * p - l, 2), "s1": round(2 * p - h, 2)}


def lean(market=None, hedge=None, macro=None, base=None):
    """대시보드 판정을 점수로 모읍니다. 돌려주는 것: {"up", "down", "side", "reasons", "skipped"}
    base(기준일)를 주면 그날 자료인지 확인하고, 아직 어제 자료면 그 칸은 빼요.
    (GitHub 예약 실행이 늦어서 선물 자료가 아직 안 바뀐 채로 답이 잠기는 걸 막아요)"""
    reasons, skipped = [], []

    def add(side, strong, src, text):
        reasons.append({"side": side, "pts": 2 if strong else 1, "src": src, "text": text})

    def fresh(src, date):
        if base and date != base:
            skipped.append(f"{src}: 자료가 {date or '없음'} 기준이라 뺐어요")
            return False
        return True

    br = (market or {}).get("breadth") or {}
    br_days = br.get("days") or []
    if br_days and fresh("시장 폭", br_days[-1].get("date")):
        for j in (br.get("judge", {}).get("kospi") or []):
            add(j["side"], j["strong"], "시장 폭", j["text"])

    f = (hedge or {}).get("factors") or {}
    if f and fresh("선물·공매도", (hedge or {}).get("date")):
        for side, key in ((1, "up"), (-1, "down")):
            for x in f.get(key) or []:
                if x.get("kind") == "read":      # 짐작은 답에 섞지 않아요
                    continue
                add(side, x.get("strong"), "선물·공매도", x["text"])

    # 매크로: '오늘 한눈에'와 같은 규칙. 원화가 순풍이면 바깥 역풍이 외국인 지갑까지 안 닿은 거라 '강'으로 세지 않아요.
    p = (macro or {}).get("pressure")
    if p:
        krw = next((x for x in (macro.get("items") or []) if x.get("key") == "usdkrw" and not x.get("missing")), None)
        krw_head = bool(krw and krw.get("state") == "head")
        krw_tail = bool(krw and krw.get("state") == "tail")
        text = f"매크로 역풍 {p['score']}/{p['max']}점 ({p.get('label', '')})"
        if p.get("code") in ("high", "mid") or krw_head:
            add(-1, (p.get("code") == "high" and not krw_tail) or krw_head, "매크로", text)
        if krw_tail and p.get("code") != "low":
            add(1, False, "매크로", f"원/달러 {krw.get('value', 0):,.0f}원 · 원화 강세")
        elif p.get("tail", 0) >= 2:
            add(1, False, "매크로", text)

    up = sum(r["pts"] for r in reasons if r["side"] > 0)
    down = sum(r["pts"] for r in reasons if r["side"] < 0)
    side = 0
    if up >= MIN_PTS and up >= down * RATIO:
        side = 1
    elif down >= MIN_PTS and down >= up * RATIO:
        side = -1
    return {"up": up, "down": down, "side": side, "reasons": reasons, "skipped": skipped}


def make_plan(rows, i, lean_result):
    """rows[i] 날(기준일)의 시세로 다음 거래일 질문을 만듭니다."""
    d, o, h, l, c = rows[i]
    lows = [r[4] for r in rows[max(0, i - LOW_DAYS + 1):i + 1]]
    return {
        "base_date": d,
        "base_close": round(c, 2),
        "levels": {**pivots(h, l, c), "low20": round(min(lows), 2)},
        "lean": lean_result,
        "answer": {1: "up", -1: "down", 0: "pass"}[lean_result["side"]],
    }


def grade(plan, nxt, today_close):
    """다음 거래일 시세(nxt = (날짜, 시, 고, 저, 종))로 채점합니다."""
    d, o, h, l, c = nxt
    lv = plan["levels"]
    went = "up" if c > today_close else ("down" if c < today_close else "flat")
    d1 = round((c / today_close - 1) * 100, 2)

    events = []
    if h >= lv["r1"]:
        events.append("R1 돌파 후 마감 유지" if c >= lv["r1"] else
                      ("R1 넘었다가 P 아래로 되밀림" if c < lv["p"] else "R1 넘었다가 되밀림"))
    if l <= lv["s1"]:
        events.append("S1 이탈 후 마감도 아래" if c <= lv["s1"] else
                      ("S1 깼다가 P 위로 회복" if c > lv["p"] else "S1 깼다가 회복"))
    if c < lv["low20"]:
        events.append("20일 최저 종가 아래 마감")
    if not events:
        events.append("P 위 마감" if c >= lv["p"] else "P 아래 마감")

    if plan["answer"] == "pass" or went == "flat":
        mark = "pass"
    else:
        mark = "hit" if plan["answer"] == went else "miss"
    return {"date": d, "close": round(c, 2), "high": round(h, 2), "low": round(l, 2),
            "d1": d1, "went": went, "mark": mark, "events": events}


def scoreboard(plans):
    """적중률과 비교 기준 두 개(늘 상승 / 오늘 방향 따라가기)."""
    done = [p for p in plans if p.get("result")]
    called = [p for p in done if p["answer"] != "pass" and p["result"]["went"] != "flat"]
    hit = sum(1 for p in called if p["result"]["mark"] == "hit")
    moved = [p for p in done if p["result"]["went"] != "flat"]
    always_up = sum(1 for p in moved if p["result"]["went"] == "up")
    follow = [p for p in moved if p.get("base_d1") not in (None, 0)]
    follow_hit = sum(1 for p in follow if (p["base_d1"] > 0) == (p["result"]["went"] == "up"))
    rate = lambda a, b: round(a / b * 100) if b else None
    return {
        "scored": len(done), "called": len(called), "hit": hit, "rate": rate(hit, len(called)),
        "passed": len(done) - len(called),
        "always_up": rate(always_up, len(moved)), "follow": rate(follow_hit, len(follow)),
    }


def level_stats(rows):
    """지난 STAT_DAYS일 동안 피벗 기준선이 다음 날 어땠는지."""
    rows = rows[-(STAT_DAYS + 1):]
    n = inside = t_r1 = t_s1 = fail_r1 = save_s1 = 0
    for (d, o, h, l, c), (d2, o2, h2, l2, c2) in zip(rows, rows[1:]):
        lv = pivots(h, l, c)
        n += 1
        inside += lv["s1"] <= c2 <= lv["r1"]
        if h2 >= lv["r1"]:
            t_r1 += 1
            fail_r1 += c2 < lv["r1"]
        if l2 <= lv["s1"]:
            t_s1 += 1
            save_s1 += c2 > lv["s1"]
    rate = lambda a, b: round(a / b * 100) if b else None
    return {"days": n, "inside": rate(inside, n), "touch_r1": rate(t_r1, n), "touch_s1": rate(t_s1, n),
            "r1_fail": rate(fail_r1, t_r1), "s1_save": rate(save_s1, t_s1)}


def big_move_stat(series, thr=BIG_MOVE):
    """마지막 날이 ±thr% 넘게 움직였으면, 과거에 같은 방향으로 그만큼 움직인 날들의 '그 뒤'를 모아요.
    series: [(날짜, 종가), ...] 날짜순. 해당 없으면 None."""
    if len(series) < 3:
        return None
    dates = [d for d, _ in series]
    c = [v for _, v in series]
    d1 = [None] + [(c[i] / c[i - 1] - 1) * 100 for i in range(1, len(c))]
    today = d1[-1]
    if abs(today) < thr:
        return None
    sign = 1 if today > 0 else -1
    last = len(c) - 1
    one_year_ago = (datetime.strptime(dates[-1], "%Y%m%d") - timedelta(days=365)).strftime("%Y%m%d")

    def after(i, k):
        return (c[i + k] / c[i] - 1) * 100

    ev = [i for i in range(1, last) if d1[i] * sign >= thr]
    n1 = [after(i, 1) for i in ev]
    n5 = [after(i, 5) for i in ev if i + 5 <= last]
    recent = [after(i, 1) for i in ev if dates[i] >= one_year_ago]
    base = [after(i, 1) for i in range(1, last)]
    pct = lambda xs: round(sum(x > 0 for x in xs) / len(xs) * 100) if xs else None
    med = lambda xs: round(statistics.median(xs), 2) if xs else None
    return {
        "date": dates[-1], "d1": round(today, 2), "side": "up" if sign > 0 else "down", "thr": thr,
        "since": dates[0], "n": len(n1),
        "up1": sum(x > 0 for x in n1), "up1_pct": pct(n1), "med1": med(n1),
        "n5": len(n5), "up5_pct": pct(n5), "med5": med(n5),
        "recent_n": len(recent), "recent_up": sum(x > 0 for x in recent),
        "base_up_pct": pct(base),
    }


def update(old, rows, lean_result, now, long_series=None):
    """지난 기록에 채점을 붙이고, 마지막 거래일의 질문을 새로 만들거나(잠기기 전이면) 고칩니다."""
    plans = [p for p in (old or {}).get("plans", [])]
    idx = {r[0]: k for k, r in enumerate(rows)}

    # ① 채점: 기준일 다음 거래일 시세가 있으면 붙여요
    for p in plans:
        k = idx.get(p["base_date"])
        if p.get("result") or k is None or k + 1 >= len(rows):
            continue
        p["result"] = grade(p, rows[k + 1], rows[k][4])

    # ② 마지막 거래일의 질문: 다음 날 9시 전이면 새로 만들거나 고쳐요
    last = len(rows) - 1
    base = rows[last][0]
    lock_at = datetime.strptime(base, "%Y%m%d").replace(tzinfo=KST) + timedelta(days=1, hours=LOCK_HOUR)
    while lock_at.weekday() >= 5:          # 금요일 질문은 토·일을 건너뛰고 월요일 9시에 잠가요
        lock_at += timedelta(days=1)
    cur = next((p for p in plans if p["base_date"] == base), None)
    if cur is None or (not cur.get("result") and now < lock_at):
        fresh = make_plan(rows, last, lean_result)
        fresh["base_d1"] = round((rows[last][4] / rows[last - 1][4] - 1) * 100, 2) if last else None
        fresh["made"] = now.strftime("%Y-%m-%d %H:%M")
        fresh["lock_at"] = lock_at.strftime("%Y-%m-%d %H:%M")
        if cur is None:
            plans.append(fresh)
        else:
            plans[plans.index(cur)] = fresh

    plans = sorted(plans, key=lambda p: p["base_date"])[-KEEP:]
    return {
        "updated": now.strftime("%Y-%m-%d %H:%M"),
        "plans": plans,
        "score": scoreboard(plans),
        "levels_stat": level_stats(rows),
        "big_move": big_move_stat(long_series) if long_series else None,
        "settings": {"min_pts": MIN_PTS, "ratio": RATIO, "low_days": LOW_DAYS,
                     "stat_days": STAT_DAYS, "lock_hour": LOCK_HOUR},
    }


# ── 2. 가져오기 ─────────────────────────────────────────────────────
def fetch_rows(now):
    """코스피 일봉 [(날짜, 시가, 고가, 저가, 종가), ...]. 장중(16시 전)엔 오늘 줄을 빼요."""
    from pykrx import stock
    start = (now - timedelta(days=STAT_DAYS * 2)).strftime("%Y%m%d")
    df = stock.get_index_ohlcv_by_date(start, now.strftime("%Y%m%d"), "1001")
    rows = [(d.strftime("%Y%m%d"), float(r["시가"]), float(r["고가"]), float(r["저가"]), float(r["종가"]))
            for d, r in df.iterrows() if r["종가"] > 0]
    today = now.strftime("%Y%m%d")
    if rows and rows[-1][0] == today and now.hour < 16:
        rows = rows[:-1]           # 장이 덜 끝난 숫자로 채점·출제하지 않게
    return rows


def merge_series(old, rows):
    """긴 종가 목록에 최근 일봉을 이어 붙여요 (같은 날짜는 최근 것으로)."""
    m = dict(old or [])
    for r in rows:
        m[r[0]] = r[4]
    return sorted(m.items())


def kospi_longrun(rows):
    """2010년부터의 코스피 종가 [(날짜, 종가), ...]. 처음 한 번만 1년씩 나눠 받아 kospi_longrun.json 에 저장하고,
    그 뒤로는 저장된 것에 최근 일봉을 이어 붙여요. 실패하면 None (다른 결과에는 영향 없음)."""
    try:
        old = []
        if os.path.exists(LONG_FILE):
            with open(LONG_FILE, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("start") == LONG_START:
                old = list(zip(d["dates"], d["close"]))
        need_from = old[-1][0] if old else LONG_START
        if rows and need_from < rows[0][0]:        # 저장본과 최근 일봉 사이에 빈 곳이 있으면 채워요
            from pykrx import stock
            cur = datetime.strptime(need_from, "%Y%m%d")
            stop_all = datetime.strptime(rows[0][0], "%Y%m%d")
            got = {}
            while cur <= stop_all:                  # KRX 화면은 한 번에 받는 기간이 제한될 수 있어서 1년씩
                stop = min(cur + timedelta(days=364), stop_all)
                df = stock.get_index_ohlcv_by_date(cur.strftime("%Y%m%d"), stop.strftime("%Y%m%d"), "1001")
                for dt, r in df.iterrows():
                    if r["종가"] > 0:
                        got[dt.strftime("%Y%m%d")] = float(r["종가"])
                cur = stop + timedelta(days=1)
                time.sleep(1)
            old = merge_series(old, [(k, 0, 0, 0, v) for k, v in got.items()])
        series = merge_series(old, rows)
        if len(series) < 2000:
            raise RuntimeError(f"코스피 긴 시세가 {len(series)}일치뿐이에요")
        with open(LONG_FILE, "w", encoding="utf-8") as f:
            json.dump({"start": LONG_START, "dates": [d for d, _ in series],
                       "close": [round(v, 2) for _, v in series]}, f, separators=(",", ":"))
        return series
    except Exception as e:                          # 과거 비슷한 날은 덤이라, 실패해도 출제·채점은 계속해요
        print("  과거 비슷한 날 계산을 건너뛰어요:", e)
        return None


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


if __name__ == "__main__":
    now = datetime.now(KST)
    rows = fetch_rows(now)
    if len(rows) < LOW_DAYS + 1:
        raise RuntimeError(f"코스피 시세가 {len(rows)}일치뿐입니다. KRX 접속이 되는지 확인하세요.")
    result = update(load("plan.json"), rows,
                    lean(load("market.json"), load("hedge.json"), load("macro.json"), base=rows[-1][0]), now,
                    long_series=kospi_longrun(rows))
    with open("plan.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    cur = result["plans"][-1]
    print("기준일", cur["base_date"], "· 답", cur["answer"], "· 점수", cur["lean"]["up"], "/", cur["lean"]["down"],
          "· 기준선", cur["levels"])
    if result.get("big_move"):
        print("과거 비슷한 날", result["big_move"])
    for s in cur["lean"].get("skipped") or []:
        print("  뺀 자료:", s)
    print("채점", result["score"], "\n기준선 신뢰도", result["levels_stat"])
