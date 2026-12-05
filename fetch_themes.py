"""
테마 묶음 등락과 '고점 대비 반납'을 계산해 themes.json 으로 저장합니다.

KRX 공식 업종(예: 전기전자)은 반도체·전력기기·부품이 한데 섞여 있어서, 전력기기만 크게 오른 날을 잡기 어려워요.
그래서 theme_list.json 에 직접 고른 종목 묶음을 두고, 묶음 안 종목 등락의 '중앙값'을 씁니다.
중앙값은 한가운데 종목의 등락이라 한 종목 급등에 끌려가지 않아요.

고점 대비 반납 = 장중 고점 등락 − 종가 등락 (%p).
  예: 고점 +25.6% → 종가 +20.1% 이면 5.5%p 반납. 크게 반납할수록 '끝까지 사는 힘'이 약했다는 뜻이에요.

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


# ── 1. 받아 오기 ───────────────────────────────────────────────────
def trading_days(stock):
    """최근 거래일 목록 (코스피 지수에 종가가 있는 날)."""
    end = datetime.now(KST)
    start = (end - timedelta(days=110)).strftime("%Y%m%d")     # 3개월(60거래일) 전까지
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
    start = days[max(0, len(days) - QUARTER - 2)]
    for name, code in INDICES:
        try:
            df = stock.get_index_ohlcv_by_date(start, today, code)
            idx[name] = [(d.strftime("%Y%m%d"), float(r["고가"]), float(r["종가"])) for d, r in df.iterrows() if r["종가"] > 0]
        except Exception as e:
            print("  지수 못 받음:", name, e)
        time.sleep(0.5)
    return today, week_ago, quotes, idx, stock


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


def build_themes(themes, quotes, names, old_hist, today, bench=None):
    out, missing = [], []
    for th in themes:
        rows = []
        for t in th["tickers"]:
            if t not in quotes:
                missing.append(f"{th['name']}:{t}")
                continue
            r = stock_row(quotes[t])
            r.update(ticker=t, name=names.get(t, t))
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
        out.append(item)
    return out


# ── 3. 실행 ─────────────────────────────────────────────────────────
def main():
    with open(LIST_FILE, encoding="utf-8") as f:
        themes = json.load(f)["themes"]
    old_hist = {}
    if os.path.exists(OUT_FILE):
        try:
            with open(OUT_FILE, encoding="utf-8") as f:
                old_hist = {m["name"]: m.get("history", []) for m in json.load(f).get("themes", [])}
        except (ValueError, OSError, KeyError):
            pass

    today, week_ago, quotes, idx, stock = fetch_all()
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
    result, missing = build_themes(themes, quotes, names, old_hist, today, bench)
    out = {"date": today, "week_ago": week_ago, "updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
           "settings": {"week": WEEK, "fade_big": FADE_BIG, "fade_share": FADE_SHARE, "index_fade_big": INDEX_FADE_BIG,
                        "month": MONTH, "quarter": QUARTER, "watch_days": WATCH_DAYS},
           "indices": indices, "themes": result, "missing": missing}
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("저장 완료:", today, "/ 묶음", len(result), "개")
    for m in result:
        print(f"  {m['name']:<10} 중앙값 {m['d1']:+.2f}%  고점 {m['high']:+.2f}%  반납 {m['fade']:.2f}%p"
              + ("  ← 반납 큼" if m["fade_big"] else "")
              + (f"  | 추세 {m['group']} {m['group_days']}일 (1개월 대비 {m['rel1']:+.1f} · 3개월 대비 {m['rel3']:+.1f})"
                 if m.get("group") else ""))
    if missing:
        print("  시세가 없는 종목(코드 확인 필요):", ", ".join(missing))


if __name__ == "__main__":
    main()
