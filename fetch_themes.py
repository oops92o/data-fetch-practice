"""
테마 묶음 등락과 '고점 대비 반납'을 계산해 themes.json 으로 저장합니다.

KRX 공식 업종(예: 전기전자)은 반도체·전력기기·부품이 한데 섞여 있어서, 전력기기만 크게 오른 날을 잡기 어려워요.
그래서 theme_list.json 에 직접 고른 종목 묶음을 두고, 묶음 안 종목 등락의 '중앙값'을 씁니다.
중앙값은 한가운데 종목의 등락이라 한 종목 급등에 끌려가지 않아요.

고점 대비 반납 = 장중 고점 등락 − 종가 등락 (%p).
  예: 고점 +25.6% → 종가 +20.1% 이면 5.5%p 반납. 크게 반납할수록 '끝까지 사는 힘'이 약했다는 뜻이에요.

1년 위치 = 최근 1년(250거래일) 종가 최저~최고 사이에서 지금이 몇 %인지. 0이면 1년 최저, 100이면 1년 최고.
  묶음은 종목별 1년 위치의 중앙값. 주달의 '소외지수'와 같은 생각이지만, '고점 회복 시 기대수익률'은 쓰지 않아요.
  (사건이 끝난 테마일수록 그 숫자가 커져서 오해를 부르기 때문이에요.)
  종목별 1년치 종가는 theme_px.json 에 받아 두고 매일 하루치만 이어 붙여요. 액면분할 등으로 어제 종가가
  안 맞으면 그 종목만 수정주가로 1년치를 다시 받아요.

최근 며칠 모양 (1일·1주 탭 꼬리표) — 모두 '코스피 대비'(%p)로 판정해요. 시장 전체가 빠진 날 모든 묶음이
  '꺾임'으로 몰리지 않게요. 3일은 오늘 포함 3거래일, '그 전 3일'은 오늘을 뺀 직전 3거래일이에요.
  하루 급등: 오늘 +3%p 이상인데 그 전 3일은 +1.5%p 미만 (다음 날 이어지는지 확인)
            → 다음 거래일에 코스피 대비 +1.5%p 이상 '이어감', −1.5%p 이하 '되돌림', 사이 '지킴'으로 판정·누적 (spike)
            → 묶음 종목에 전 거래일 이후 공시(공시 알리미)가 있었나로 나눠 따로 집계 (by_disc):
              '자기 재료가 있는 급등은 이어지고, 테마로 같이 오른 급등은 되돌린다'는 가설을 우리 숫자로 확인
  하루 급락: 오늘 −3%p 이하인데 그 전 3일은 −1.5%p 초과
  꺾임:     1개월은 ＋인데 오늘과 3일이 −, 3일은 −1%p 이하
  이어짐:   오늘·3일·1주가 모두 ＋, 3일은 +1%p 이상
  폭: 3일 동안 코스피보다 강했던 종목 비율(꺾임·하루 급락은 약했던 종목) — 70% 이상 '넓음', 40% 이하 '좁음'(몇 종목만)

상대 강도 레이더 — '무엇을 볼지'(상대 강도)와 '언제 살지'(시장 환경)를 나눠 보여 줘요.
  시장 환경: 코스피 종가·20일선·50일선으로 조정 중 / 상승 시도 / 상승 추세 확인.
  RS 점수 = 0.6 × 1개월 코스피 대비 + 0.4 × 3개월 코스피 대비 (%p).
  주목 테마: 강세·유입 그룹 + 1개월 코스피 대비 +3%p 이상 + 1개월 자체 등락도 0 이상(덜 빠진 것 제외)
            중 RS 점수 상위 3개. 처음 주목에 오른 날부터 20거래일 동안 '편입 후 코스피 대비'를 추적하고,
            20거래일이 지나면 채점해요(코스피보다 강했나). 결과는 themes.json 의 rs 에 쌓여요.

원자료: pykrx 일봉(시가·고가·저가·종가·등락률). 저장소 Secrets 의 KRX_ID / KRX_PW 를 씁니다.
"""

import json
import os
import statistics
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

# ── 내 입맛대로 바꾸는 설정 ─────────────────────────────────────────
LIST_FILE = "theme_list.json"   # 묶음 목록 (직접 고치는 파일)
OUT_FILE = "themes.json"
WEEK = 5                         # '1주'를 몇 거래일로 볼지
FADE_BIG = 2.0                   # 반납이 이 %p 이상이고
FADE_SHARE = 0.4                 # 고점 상승분의 이 비율 이상이면 '반납 큼'
INDEX_FADE_BIG = 1.0             # 지수는 움직임이 작아서 기준을 따로 둬요 (%p)
KEEP_DAYS = 20                   # 묶음별 지난 기록을 며칠치 남길지
INDICES = [("코스피", "1001"), ("코스닥", "2001")]
MONTH, QUARTER = 20, 60          # 추세: 1개월·3개월을 거래일로
# 추세 네 그룹 (1개월 코스피 대비 부호, 3개월 코스피 대비 부호) — 미국 섹터 로테이션 트래커와 같은 방식
GROUPS = {(1, 1): "강세", (1, -1): "유입", (-1, 1): "약화", (-1, -1): "약세"}
WATCH_DAYS = 5                   # '유입' 그룹을 이만큼 지키면 로테이션 후보로 표시
YEAR = 250                       # 1년 위치를 볼 거래일 수
YEAR_MIN = 200                   # 종가가 이만큼은 있어야 1년 위치를 계산 (최근 상장 종목은 빠져요)
PX_FILE = "theme_px.json"        # 묶음 종목 1년치 종가 보관
RS_W1, RS_W3 = 0.6, 0.4         # RS 점수 가중치 (1개월, 3개월 코스피 대비)
RS_MIN_REL1 = 3.0                # 주목 조건: 1개월 코스피 대비 이 %p 이상
RS_TOP = 3                       # 주목 테마 수
RS_TRACK_DAYS = 20               # 편입 후 이 거래일이 지나면 채점
SPIKE_NEXT = 1.5                 # 하루 급등 다음 날: 코스피 대비 이 %p 이상 이어감, 이하(−) 되돌림, 사이 지킴
SPIKE_KEEP = 60                  # 다음 날 판정 기록 보관 개수
RS_KEEP_CLOSED = 30              # 채점 끝난 기록 보관 개수
SPIKE = 3.0                      # 하루 급등·급락: 오늘 코스피 대비 이 %p 이상
SPIKE_PRIOR = 1.5                #   그 전 3일은 이만큼 안쪽 (조용했다가 하루만 튐)
TURN_3D = 1.0                    # 꺾임·이어짐: 3일 코스피 대비가 이 %p 이상
WIDE, NARROW = 0.7, 0.4          # 폭: 3일 코스피보다 강한 종목 비율


# ── 1. 받아 오기 ───────────────────────────────────────────────────
def trading_days(stock):
    """최근 거래일 목록 (코스피 지수에 종가가 있는 날)."""
    end = datetime.now(KST)
    start = (end - timedelta(days=380)).strftime("%Y%m%d")     # 1년(250거래일) 전까지
    idx = stock.get_index_ohlcv_by_date(start, end.strftime("%Y%m%d"), "1001")
    days = [d.strftime("%Y%m%d") for d, v in idx["종가"].items() if v > 0]
    if len(days) < WEEK + 2:
        raise RuntimeError(f"거래일이 {len(days)}일치뿐입니다. KRX 로그인을 확인하세요.")
    return days


def fetch_all():
    from pykrx import stock
    days = trading_days(stock)
    today, week_ago = days[-1], days[-1 - WEEK]

    now = stock.get_market_ohlcv_by_ticker(today, market="ALL")
    time.sleep(0.7)
    old = stock.get_market_ohlcv_by_ticker(week_ago, market="ALL")
    back = {}                                   # 1개월·3개월 전 종가 (추세용, 하루 2번 더 받아요)
    for key, n in (("close_m1", MONTH), ("close_m3", QUARTER)):
        if len(days) > n:
            time.sleep(0.7)
            try:
                df = stock.get_market_ohlcv_by_ticker(days[-1 - n], market="ALL")
                back[key] = {str(t): float(v) for t, v in df["종가"].items() if v > 0}
            except Exception as e:
                print("  추세용 시세 못 받음:", key, e)
    quotes = {}
    for t, r in now.iterrows():
        if r["거래량"] <= 0 or r["종가"] <= 0:
            continue                      # 거래정지
        quotes[str(t)] = {
            "close": float(r["종가"]), "high": float(r["고가"]), "chg": float(r["등락률"]),
            "close_w": float(old.loc[t, "종가"]) if t in old.index else 0.0,
        }
        for key, table in back.items():
            quotes[str(t)][key] = table.get(str(t), 0.0)
    print("  종목 시세:", len(quotes), "종목")

    idx = {}
    start = days[max(0, len(days) - YEAR - 2)]
    for name, code in INDICES:
        try:
            df = stock.get_index_ohlcv_by_date(start, today, code)
            idx[name] = [(d.strftime("%Y%m%d"), float(r["고가"]), float(r["종가"])) for d, r in df.iterrows() if r["종가"] > 0]
        except Exception as e:
            print("  지수 못 받음:", name, e)
        time.sleep(0.5)
    return today, week_ago, quotes, idx, stock, days


def update_px(stock, tickers, days, quotes, path=PX_FILE):
    """묶음 종목의 1년치 종가 {종목: [종가...]} (오래된 것 → 최근). 보관본에 오늘 치만 이어 붙이고,
    어제 날짜가 아니거나 어제 종가가 안 맞으면(액면분할 등) 그 종목만 1년치를 수정주가로 다시 받아요."""
    try:
        with open(path, encoding="utf-8") as f:
            px = json.load(f).get("tickers", {})
    except (OSError, ValueError):
        px = {}
    today, prev_day = days[-1], days[-2]
    start = days[max(0, len(days) - YEAR - 1)]
    out, refetched = {}, 0
    for t in tickers:
        q, old = quotes.get(t), px.get(t)
        if q and old and old.get("c"):
            c = list(old["c"])
            if old.get("last") == today and len(c) >= 2:      # 같은 날 다시 돌면 마지막 값만 바꿔요
                c, base_last = c[:-1], prev_day
            else:
                base_last = old.get("last")
            prev = q["close"] / (1 + q["chg"] / 100)         # 오늘 등락률로 되돌린 어제 종가
            if base_last == prev_day and c and abs(c[-1] / prev - 1) < 0.02:
                out[t] = {"last": today, "c": (c + [q["close"]])[-(YEAR + 1):]}
                continue
        try:                                                  # 처음이거나, 빠진 날이 있거나, 분할 등으로 안 맞을 때
            df = stock.get_market_ohlcv_by_date(start, today, t, adjusted=True)
            c = [float(v) for v in df["종가"] if v > 0]
            if c:
                out[t] = {"last": df.index[-1].strftime("%Y%m%d"), "c": c[-(YEAR + 1):]}
            refetched += 1
            time.sleep(0.3)
        except Exception as e:
            print("  1년 종가 못 받음:", t, e)
            if old:
                out[t] = old
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"updated": today, "tickers": out}, f, separators=(",", ":"))
    print(f"  1년 종가: {len(out)}종목 (새로 받은 종목 {refetched})")
    return {t: v["c"] for t, v in out.items()}


def ret(c, a, b):
    """종가 목록 c 에서 뒤에서 a번째 → b번째까지 등락(%). 예: ret(c, 4, 1) = 3일 등락."""
    if not c or len(c) < a or c[-a] <= 0:
        return None
    return (c[-b] / c[-a] - 1) * 100


def shape_tag(r1, r3, rp3, rw, rm):
    """코스피 대비(%p) 숫자들로 최근 며칠 모양을 고릅니다. 해당 없으면 None."""
    if r1 is None or r3 is None or rp3 is None:
        return None
    if r1 >= SPIKE and rp3 < SPIKE_PRIOR:
        return "하루 급등"
    if r1 <= -SPIKE and rp3 > -SPIKE_PRIOR:
        return "하루 급락"
    if rm is not None and rm > 0 and r1 < 0 and r3 <= -TURN_3D:
        return "꺾임"
    if rw is not None and r1 > 0 and r3 >= TURN_3D and rw > 0:
        return "이어짐"
    return None


def year_pos(closes):
    """1년 종가 범위 안 위치(0~100)와 1년 최고 대비(%). 자료가 모자라면 (None, None)."""
    c = (closes or [])[-YEAR:]
    if len(c) < YEAR_MIN:
        return None, None
    hi, lo, now = max(c), min(c), c[-1]
    pos = 50.0 if hi == lo else (now - lo) / (hi - lo) * 100
    return round(pos, 1), round((now / hi - 1) * 100, 1)


# ── 2. 계산 (인터넷 없이도 돌아가는 순수 계산) ──────────────────────
def stock_row(q):
    """종목 하나: 등락, 고점 등락, 반납, 1주 등락."""
    prev = q["close"] / (1 + q["chg"] / 100)          # 등락률로 어제 종가를 되돌려 구해요
    high = (q["high"] / prev - 1) * 100
    row = {"d1": round(q["chg"], 2), "high": round(high, 2), "fade": round(max(0.0, high - q["chg"]), 2)}
    if q["close_w"] > 0:
        row["w1"] = round((q["close"] / q["close_w"] - 1) * 100, 2)
    for key, out in (("close_m1", "m1"), ("close_m3", "m3")):
        if q.get(key, 0) > 0:
            row[out] = round((q["close"] / q[key] - 1) * 100, 2)
    return row


def fade_flag(high, fade, big=FADE_BIG):
    """고점까지 꽤 올랐다가 그중 상당 부분을 내줬으면 True."""
    return high > 0 and fade >= big and fade >= high * FADE_SHARE


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 2) if xs else None


def trend_group(rel1, rel3):
    if rel1 is None or rel3 is None:
        return None
    return GROUPS[(1 if rel1 >= 0 else -1, 1 if rel3 >= 0 else -1)]


def build_themes(themes, quotes, names, old_hist, today, bench=None, year_px=None):
    out, missing = [], []
    for th in themes:
        rows = []
        for t in th["tickers"]:
            if t not in quotes:
                missing.append(f"{th['name']}:{t}")
                continue
            r = stock_row(quotes[t])
            r.update(ticker=t, name=names.get(t, t))
            c = (year_px or {}).get(t)
            r["y_pos"], r["y_off"] = year_pos(c)
            r["d3"], r["p3"] = ret(c, 4, 1), ret(c, 5, 2)       # 3일(오늘 포함) · 그 전 3일
            rows.append(r)
        if not rows:
            continue
        m = {"name": th["name"], "n": len(rows),
             "d1": med(r["d1"] for r in rows), "w1": med(r.get("w1") for r in rows),
             "high": med(r["high"] for r in rows), "fade": med(r["fade"] for r in rows),
             "up": sum(1 for r in rows if r["d1"] > 0), "down": sum(1 for r in rows if r["d1"] < 0)}
        m["fade_big"] = fade_flag(m["high"], m["fade"])
        m["members"] = sorted(rows, key=lambda r: r["d1"], reverse=True)

        # 추세: 1개월·3개월 중앙값 등락과 코스피 대비, 네 그룹
        m["m1"], m["m3"] = med(r.get("m1") for r in rows), med(r.get("m3") for r in rows)
        b = bench or {}
        m["rel1"] = round(m["m1"] - b["m1"], 2) if m["m1"] is not None and b.get("m1") is not None else None
        m["rel3"] = round(m["m3"] - b["m3"], 2) if m["m3"] is not None and b.get("m3") is not None else None
        m["group"] = trend_group(m["rel1"], m["rel3"])
        # 1년 위치: 종목별 1년 범위 안 위치의 중앙값 (0 = 1년 바닥, 100 = 1년 꼭대기)
        m["y_pos"], m["y_off"] = med(r["y_pos"] for r in rows), med(r["y_off"] for r in rows)

        # 최근 며칠 모양: 코스피 대비로 이어짐 / 하루 급등·급락 / 꺾임
        m["d3"], m["p3"] = med(r["d3"] for r in rows), med(r["p3"] for r in rows)
        rel = lambda a, k: round(a - b[k], 2) if a is not None and b.get(k) is not None else None
        sh = {"r1": rel(m["d1"], "d1"), "r3": rel(m["d3"], "d3"), "rp3": rel(m["p3"], "p3"),
              "rw": rel(m["w1"], "w1"), "rm": m["rel1"]}
        sh["tag"] = shape_tag(sh["r1"], sh["r3"], sh["rp3"], sh["rw"], sh["rm"])
        k3 = [r["d3"] for r in rows if r["d3"] is not None]
        if sh["tag"] and k3 and b.get("d3") is not None:
            down = sh["tag"] in ("꺾임", "하루 급락")      # 약해지는 꼬리표는 '코스피보다 약했던 종목' 비율
            beat = sum(1 for x in k3 if (x < b["d3"] if down else x > b["d3"]))
            sh["beat"], sh["n"] = beat, len(k3)
            share = beat / len(k3)
            sh["breadth"] = "넓음" if share >= WIDE else "좁음" if share <= NARROW else None
        m["shape"] = sh

        # 지난 기록: 같은 날이면 바꾸고 아니면 덧붙여요
        h = [x for x in old_hist.get(th["name"], []) if x["date"] != today]
        h.append({"date": today, "d1": m["d1"], "fade": m["fade"], "big": m["fade_big"], "g": m["group"]})
        h = sorted(h, key=lambda x: x["date"])[-KEEP_DAYS:]
        m["history"] = h
        gd = 0                                  # 며칠째 같은 그룹인지 (기록을 시작한 날부터 셈)
        for x in reversed(h):
            if not m["group"] or x.get("g") != m["group"]:
                break
            gd += 1
            m["group_since"] = x["date"]
        m["group_days"] = gd
        m["watch"] = m["group"] == "유입" and gd >= WATCH_DAYS
        run = 0
        for x in reversed(h):
            if not x.get("big"):
                break
            run += 1
        m["fade_run"] = run                 # 며칠 연속 '반납 큼'인지
        streak = 0
        sign = 1 if (m["d1"] or 0) > 0 else -1 if (m["d1"] or 0) < 0 else 0
        for x in reversed(h):
            if sign == 0 or (x["d1"] or 0) * sign <= 0:
                break
            streak += 1
        m["streak"] = streak * sign         # +3 = 3일 연속 상승, −2 = 2일 연속 하락
        out.append(m)
    out.sort(key=lambda m: m["d1"] if m["d1"] is not None else -999, reverse=True)
    return out, missing


def market_regime(closes):
    """코스피 종가 목록으로 시장 환경 한 줄. 자료가 모자라면 None."""
    if len(closes) < 61:
        return None
    ma = lambda n, end=None: sum(closes[-n:] if end is None else closes[-n - end:-end]) / n
    c, ma20, ma50, ma50_old = closes[-1], ma(20), ma(50), ma(50, 10)
    up50 = ma50 > ma50_old
    if c > ma50 and ma20 > ma50 and up50:
        label = "상승 추세 확인"
    elif c > ma20 or c > ma50:
        label = "상승 시도"
    else:
        label = "조정 중"
    return {"label": label, "close": round(c, 2), "ma20": round(ma20, 2), "ma50": round(ma50, 2),
            "ma50_up": up50, "vs_ma50": round((c / ma50 - 1) * 100, 2)}


def rs_score(m):
    if m.get("rel1") is None or m.get("rel3") is None:
        return None
    return round(RS_W1 * m["rel1"] + RS_W3 * m["rel3"], 1)


def rs_badges(m, kospi):
    """주목 테마 옆에 붙일 짧은 표시."""
    b = []
    if (kospi.get("m3") or 0) < 0 and (m.get("m1") or 0) > 0:
        b.append("조정장에서 상승")
    y = m.get("y_pos")
    if y is not None and y >= 80:
        b.append("1년 고점권")
    elif y is not None and y <= 20 and m.get("group") == "유입":
        b.append("바닥권에서 유입")
    tag = (m.get("shape") or {}).get("tag")
    if tag:
        b.append(tag)
    return b


def since_entry(entry_px, quotes):
    """편입일 종가 대비 지금 종가 등락(%)의 중앙값. 분할 등으로 튄 종목(×0.4~×2.5 밖)은 빼요."""
    xs = []
    for t, c0 in (entry_px or {}).items():
        q = quotes.get(t)
        if not q or c0 <= 0:
            continue
        r = q["close"] / c0
        if 0.4 <= r <= 2.5:
            xs.append((r - 1) * 100)
    return round(statistics.median(xs), 2) if xs else None


def build_rs(themes_out, theme_list, quotes, indices, old_rs, today):
    """상대 강도 레이더: 시장 환경, 주목 테마, 편입 후 추적과 20거래일 채점."""
    kospi = next((i for i in indices if i["name"] == "코스피"), {})
    old_rs = old_rs or {}
    tickers = {th["name"]: th["tickers"] for th in theme_list}
    by_name = {m["name"]: m for m in themes_out}

    cands = []
    for m in themes_out:
        m["rs"] = rs_score(m)
        ok = (m["rs"] is not None and m.get("group") in ("강세", "유입")
              and (m.get("rel1") or 0) >= RS_MIN_REL1 and (m.get("m1") or -1) >= 0)
        if ok:
            cands.append(m)
    cands.sort(key=lambda m: m["rs"], reverse=True)
    top = cands[:RS_TOP]
    prev_top = {x["name"]: x for x in old_rs.get("leaders", [])}
    leaders = []
    for m in top:
        p = prev_top.get(m["name"])
        if p and old_rs.get("date") == today:                # 같은 날 다시 돌면 날짜 수 유지
            days = p.get("days", 1)
        elif p:
            days = p.get("days", 1) + 1
        else:
            days = 1
        leaders.append({"name": m["name"], "rs": m["rs"], "group": m.get("group"), "group_days": m.get("group_days"),
                        "rel1": m.get("rel1"), "rel3": m.get("rel3"), "m1": m.get("m1"), "m3": m.get("m3"),
                        "y_pos": m.get("y_pos"), "badges": rs_badges(m, kospi), "days": days})

    # 추적: 새로 주목에 오른 테마는 편입 기록을 만들고, 열린 기록은 하루씩 늘려요
    tracks = [dict(t) for t in old_rs.get("tracks", [])]
    closed = list(old_rs.get("closed", []))
    score = dict(old_rs.get("score") or {"n": 0, "beat": 0, "sum_rel": 0.0})
    new_day = old_rs.get("date") != today
    new_today, graded_today = [], []
    k_close = kospi.get("close")
    for t in tracks:
        if new_day and t.get("last") != today:
            t["days"] = t.get("days", 0) + 1
            t["last"] = today
        t["since"] = since_entry(t.get("px"), quotes)
        if k_close and t.get("k_close"):
            t["k_since"] = round((k_close / t["k_close"] - 1) * 100, 2)
        t["rel_since"] = round(t["since"] - t["k_since"], 2) if t.get("since") is not None and t.get("k_since") is not None else None
        t["still"] = any(x["name"] == t["theme"] for x in leaders)
    still_open = []
    for t in tracks:
        if t.get("days", 0) >= RS_TRACK_DAYS:
            t["status"] = "채점 완료"
            t["result"] = "강함" if (t.get("rel_since") or 0) > 0 else "약함"
            t["closed"] = today
            if t.get("rel_since") is not None:
                score["n"] += 1
                score["beat"] += 1 if t["rel_since"] > 0 else 0
                score["sum_rel"] = round(score["sum_rel"] + t["rel_since"], 2)
            graded_today.append({k: t.get(k) for k in ("theme", "entered", "rel_since", "result")})
            closed.append({k: v for k, v in t.items() if k != "px"})
        else:
            still_open.append(t)
    tracks = still_open
    open_names = {t["theme"] for t in tracks}
    for x in leaders:
        if x["name"] in open_names:
            continue
        px = {t: quotes[t]["close"] for t in tickers.get(x["name"], []) if t in quotes}
        tracks.append({"theme": x["name"], "entered": today, "last": today, "days": 0,
                       "k_close": k_close, "px": px, "rs_at": x["rs"], "rel1_at": x["rel1"],
                       "since": 0.0, "k_since": 0.0, "rel_since": 0.0, "still": True, "status": "추적 중"})
        new_today.append(x["name"])
    score["rate"] = round(score["beat"] / score["n"] * 100) if score["n"] else None
    score["avg_rel"] = round(score["sum_rel"] / score["n"], 2) if score["n"] else None
    return {"date": today, "regime": kospi.get("regime"),
            "leaders": leaders, "candidates": len(cands),
            "tracks": sorted(tracks, key=lambda t: t["entered"]),
            "closed": closed[-RS_KEEP_CLOSED:], "score": score,
            "new_today": new_today, "graded_today": graded_today,
            "settings": {"w1": RS_W1, "w3": RS_W3, "min_rel1": RS_MIN_REL1, "top": RS_TOP, "track_days": RS_TRACK_DAYS}}


def spike_disclosures(m, disc, since):
    """묶음 종목의 공시(공시 알리미 disclosures.json) 중 since(전 거래일) 이후 것. 정정 공시는 빼요."""
    codes = {r["ticker"] for r in m.get("members", [])}
    out = [{"corp": x.get("corp"), "title": " ".join((x.get("title") or "").split())[:40], "tag": x.get("tag"),
            "url": x.get("url")}
           for x in disc if x.get("code") in codes and (x.get("date") or "") >= since and not x.get("fix")]
    return out[:3]


def build_spike_check(themes_out, indices, old_sp, today, disc=None, prev_day=None):
    """어제 '하루 급등' 꼬리표가 붙은 묶음이 오늘(다음 거래일) 이어갔나·지켰나·되돌렸나 (코스피 대비)."""
    old_sp = old_sp or {}
    kd1 = next((i.get("d1") for i in indices if i["name"] == "코스피"), None)
    by = {m["name"]: m for m in themes_out}
    results = list(old_sp.get("results", []))
    stats = dict(old_sp.get("stats") or {"n": 0, "이어감": 0, "지킴": 0, "되돌림": 0})
    # 풀다 가설 채점용: 자기 재료(공시)가 있던 급등 vs 공시 없이 테마로 같이 오른 급등
    empty = {"n": 0, "이어감": 0, "지킴": 0, "되돌림": 0}
    by_disc = {k: dict((old_sp.get("by_disc") or {}).get(k) or empty) for k in ("공시 있음", "공시 없음")}
    today_res = []
    if old_sp.get("date") == today:                     # 같은 날 다시 돌면 판정을 되풀이하지 않아요
        pending = old_sp.get("pending", [])
        today_res = old_sp.get("today", [])
    else:
        for e in old_sp.get("pending", []):
            m = by.get(e["theme"])
            if not m or m.get("d1") is None or kd1 is None:
                continue
            rel = round(m["d1"] - kd1, 2)
            res = "이어감" if rel >= SPIKE_NEXT else "되돌림" if rel <= -SPIKE_NEXT else "지킴"
            r = {"theme": e["theme"], "date": e["date"], "r1": e.get("r1"), "next": today, "next_rel": rel, "result": res,
                 "disc": e.get("disc", [])}
            g = by_disc["공시 있음" if e.get("disc") else "공시 없음"]
            g["n"] += 1
            g[res] += 1
            results.append(r)
            today_res.append(r)
            stats["n"] += 1
            stats[res] += 1
        pending = [{"theme": m["name"], "date": today, "r1": (m.get("shape") or {}).get("r1"),
                    "disc": spike_disclosures(m, disc or [], prev_day or today)}
                   for m in themes_out if (m.get("shape") or {}).get("tag") == "하루 급등"]
    stats["back_pct"] = round(stats["되돌림"] / stats["n"] * 100) if stats["n"] else None
    for g in by_disc.values():
        g["go_pct"] = round(g["이어감"] / g["n"] * 100) if g["n"] else None
        g["back_pct"] = round(g["되돌림"] / g["n"] * 100) if g["n"] else None
    return {"date": today, "pending": pending, "today": today_res, "results": results[-SPIKE_KEEP:], "stats": stats, "by_disc": by_disc,
            "settings": {"next": SPIKE_NEXT}}


def build_indices(idx):
    out = []
    for name, rows in idx.items():
        if len(rows) < 2:
            continue
        (_, _, prev), (d, high, close) = rows[-2], rows[-1]
        chg = (close / prev - 1) * 100
        hi = (high / prev - 1) * 100
        fade = max(0.0, hi - chg)
        item = {"name": name, "date": d, "close": round(close, 2), "d1": round(chg, 2),
                "high": round(hi, 2), "fade": round(fade, 2),
                "fade_big": fade_flag(hi, fade, INDEX_FADE_BIG)}
        for key, n in (("w1", WEEK), ("m1", MONTH), ("m3", QUARTER)):   # 테마의 '시장 대비'를 재는 기준
            if len(rows) > n:
                item[key] = round((close / rows[-1 - n][2] - 1) * 100, 2)
        closes = [r[2] for r in rows]
        item["y_pos"], item["y_off"] = year_pos(closes)
        item["regime"] = market_regime(closes)
        d3, p3 = ret(closes, 4, 1), ret(closes, 5, 2)
        item["d3"] = round(d3, 2) if d3 is not None else None
        item["p3"] = round(p3, 2) if p3 is not None else None
        out.append(item)
    return out


# ── 3. 실행 ─────────────────────────────────────────────────────────
def main():
    with open(LIST_FILE, encoding="utf-8") as f:
        themes = json.load(f)["themes"]
    old_hist, old_rs, old_sp = {}, {}, {}
    if os.path.exists(OUT_FILE):
        try:
            with open(OUT_FILE, encoding="utf-8") as f:
                old = json.load(f)
            old_hist = {m["name"]: m.get("history", []) for m in old.get("themes", [])}
            old_rs = old.get("rs") or {}
            old_sp = old.get("spike") or {}
            # 같은 날짜인데 장중(16시 전)에 만든 파일이면 그날 편입·판정은 덜 끝난 가격이라 버리고 다시 해요
            if old.get("date") == datetime.now(KST).strftime("%Y%m%d") and (old.get("updated") or "")[11:16] < "16:00":
                print("  같은 날 장중에 만든 결과라 오늘 편입·판정을 다시 해요")
                today_s = old.get("date")
                if old_rs:
                    old_rs["tracks"] = [t for t in old_rs.get("tracks", []) if t.get("entered") != today_s]
                    old_rs["leaders"], old_rs["date"] = [], None
                if old_sp.get("date") == today_s:
                    old_sp = {}
        except (ValueError, OSError, KeyError):
            pass

    today, week_ago, quotes, idx, stock, days = fetch_all()
    tickers = list(dict.fromkeys(t for th in themes for t in th["tickers"]))
    try:
        year_px = update_px(stock, tickers, days, quotes)
    except Exception as e:                       # 1년 위치는 덤이라 실패해도 나머지는 저장해요
        print("  1년 위치를 건너뛰어요:", e)
        year_px = {}
    names = {}
    for th in themes:
        for t in th["tickers"]:
            if t in quotes and t not in names:
                try:
                    names[t] = stock.get_market_ticker_name(t)
                except Exception:
                    names[t] = t
    indices = build_indices(idx)
    bench = next((i for i in indices if i["name"] == "코스피"), {})
    result, missing = build_themes(themes, quotes, names, old_hist, today, bench, year_px)
    try:
        rs = build_rs(result, themes, quotes, indices, old_rs, today)
    except Exception as e:                       # 레이더는 덤이라 실패해도 나머지는 저장해요
        print("  상대 강도 레이더를 건너뛰어요:", e)
        rs = old_rs or None
    try:
        disc = []
        if os.path.exists("disclosures.json"):          # 공시 알리미 결과 (없으면 '공시 없음'으로만 집계)
            with open("disclosures.json", encoding="utf-8") as f:
                disc = json.load(f).get("items", [])
        spike = build_spike_check(result, indices, old_sp, today, disc, days[-2] if len(days) > 1 else None)
    except Exception as e:
        print("  하루 급등 다음 날 판정을 건너뛰어요:", e)
        spike = old_sp or None
    out = {"date": today, "week_ago": week_ago, "updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
           "settings": {"week": WEEK, "fade_big": FADE_BIG, "fade_share": FADE_SHARE, "index_fade_big": INDEX_FADE_BIG,
                        "month": MONTH, "quarter": QUARTER, "watch_days": WATCH_DAYS, "year": YEAR,
                        "spike": SPIKE, "spike_prior": SPIKE_PRIOR, "turn_3d": TURN_3D, "wide": WIDE, "narrow": NARROW},
           "indices": indices, "themes": result, "missing": missing, "rs": rs, "spike": spike}
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("저장 완료:", today, "/ 묶음", len(result), "개")
    for m in result:
        print(f"  {m['name']:<10} 중앙값 {m['d1']:+.2f}%  고점 {m['high']:+.2f}%  반납 {m['fade']:.2f}%p"
              + ("  ← 반납 큼" if m["fade_big"] else "")
              + (f"  | 추세 {m['group']} {m['group_days']}일 (1개월 대비 {m['rel1']:+.1f} · 3개월 대비 {m['rel3']:+.1f})"
                 if m.get("group") else "")
              + (f"  | 1년 위치 {m['y_pos']:.0f}%" if m.get("y_pos") is not None else "")
              + (f"  | {m['shape']['tag']}" + (f"·폭 {m['shape']['breadth']}" if m['shape'].get('breadth') else "")
                 if (m.get("shape") or {}).get("tag") else ""))
    if rs:
        print("시장 환경:", (rs.get("regime") or {}).get("label"), "| 주목:",
              ", ".join(f"{x['name']}(RS {x['rs']})" for x in rs["leaders"]) or "없음",
              "| 새로 편입:", ", ".join(rs["new_today"]) or "없음", "| 채점:", rs["score"])
    if missing:
        print("  시세가 없는 종목(코드 확인 필요):", ", ".join(missing))


if __name__ == "__main__":
    main()
