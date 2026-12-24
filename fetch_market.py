"""
주요 지수(코스피, 코스닥, 코스피 200)와 코스피 업종별 등락률을 받아 market.json 으로 저장합니다.
업종마다 시가총액이 큰 구성 종목과 그 종목들의 등락률도 함께 담습니다 (대시보드에서 업종을 누르면 보여요).

등락률은 KRX가 주는 값을 그대로 쓰지 않고, 날짜별 종가를 받아서 직접 계산합니다.
  1일 등락 = 오늘 종가 ÷ 어제 종가 − 1
  1주 등락 = 오늘 종가 ÷ 5거래일 전 종가 − 1
"""

import json
import time
from datetime import datetime, timedelta

# ── 내 입맛대로 바꾸는 설정 ─────────────────────────────────────────
WEEK = 5   # '1주'를 몇 거래일로 볼지

# 맨 위에 보여 줄 지수. (화면 이름, 시장, KRX에서 쓰는 이름 후보들)
MAIN_INDICES = [
    ("코스피", "KOSPI", ["코스피"]),
    ("코스닥", "KOSDAQ", ["코스닥", "코스닥지수"]),
    ("코스피 200", "KOSPI", ["코스피 200", "코스피200"]),
]

MEMBERS_TOP = 15   # 업종마다 시가총액 상위 몇 종목까지 담을지

# 쏠림: 지수 등락 중 이 종목들이 차지한 몫 (삼성전자, SK하이닉스)
HEAVY = [("005930", "삼성전자"), ("000660", "SK하이닉스")]
MOVERS_TOP = 5     # 지수를 가장 많이 움직인 종목 몇 개를 보여 줄지

# 업종 목록에서 뺄 이름. 업종이 아니라 여러 업종을 묶은 큰 분류라서 뺍니다.
SKIP_SECTORS = {"제조업", "제조"}


# ── 1. KRX에서 가져오기 ─────────────────────────────────────────────
def fetch_all():
    """오늘 / 어제 / 1주 전, 세 날짜의 지수 종가표를 받아 돌려줍니다.

      days   : ["20261105", "20261112", "20261113"]   (1주 전, 어제, 오늘)
      tables : {"KOSPI": {날짜: {지수명: 종가}}, "KOSDAQ": {...}}
    """
    from pykrx import stock

    today = datetime.now()
    start = (today - timedelta(days=30)).strftime("%Y%m%d")
    idx = stock.get_index_ohlcv_by_date(start, today.strftime("%Y%m%d"), "1001")
    all_days = [d.strftime("%Y%m%d") for d, v in idx["종가"].items() if v > 0]
    if len(all_days) < WEEK + 1:
        raise RuntimeError(f"거래일이 {len(all_days)}일치뿐입니다. KRX 접속이 되는지 확인하세요.")
    days = [all_days[-1 - WEEK], all_days[-2], all_days[-1]]

    tables = {"KOSPI": {}, "KOSDAQ": {}}
    for market in tables:
        for d in days:
            df = stock.get_index_ohlcv_by_ticker(d, market)
            tables[market][d] = {str(name).strip(): float(v) for name, v in df["종가"].items() if v > 0}
            print("  받음:", market, d, len(tables[market][d]), "개 지수")
            time.sleep(0.7)
    return days, tables


def fetch_members(days, sector_names):
    """업종별 구성 종목과 종목별 시세를 받습니다.

      members : {"전기전자": ["005930", "000660", ...], ...}
      quotes  : {"005930": {"d1": -1.2, "close": 70000.0, "close_w": 72000.0, "cap": 4.1e14}, ...}
      names   : {"005930": "삼성전자", ...}
    """
    from pykrx import stock

    week_ago, _, today = days
    wanted = {squeeze(n) for n in sector_names}

    members = {}
    for t in stock.get_index_ticker_list(today, market="KOSPI"):
        name = squeeze(stock.get_index_ticker_name(t))
        if name not in wanted:
            continue
        try:
            tickers = list(stock.get_index_portfolio_deposit_file(t, today))
        except Exception as e:       # 한 업종이 실패해도 나머지는 계속 받아요
            print("  구성 종목을 받지 못한 업종:", name, e)
            continue
        if tickers:
            members[name] = tickers
        time.sleep(0.5)
    print("  업종 구성 종목:", len(members), "개 업종")

    cap = stock.get_market_cap_by_ticker(today, market="KOSPI")
    now = stock.get_market_ohlcv_by_ticker(today, market="KOSPI")
    time.sleep(0.5)
    old = stock.get_market_ohlcv_by_ticker(week_ago, market="KOSPI")

    quotes = {}
    for t, r in now.iterrows():
        quotes[t] = {
            "d1": float(r["등락률"]),
            "close": float(r["종가"]),
            "close_w": float(old.loc[t, "종가"]) if t in old.index else 0.0,
            "cap": float(cap.loc[t, "시가총액"]) if t in cap.index else 0.0,
        }

    # 종목명은 화면에 나갈 종목만 찾아요
    needed = set()
    for tickers in members.values():
        top = sorted(tickers, key=lambda t: quotes.get(t, {}).get("cap", 0), reverse=True)
        needed.update(top[:MEMBERS_TOP])
    names = {}
    for t in needed:
        try:
            names[t] = stock.get_market_ticker_name(t)
        except Exception:
            names[t] = t
    return members, quotes, names


# ── 2. 계산 (인터넷 없이도 돌아가는 순수 계산) ──────────────────────
def squeeze(name):
    """'음식료·담배'와 '음식료담배'를 같은 이름으로 보도록 띄어쓰기와 가운뎃점을 지웁니다."""
    for ch in (" ", "·", "ㆍ", "・"):
        name = name.replace(ch, "")
    return name


def attach_members(result, members, quotes, names):
    """업종마다 시가총액 상위 종목과 상승·하락 종목 수를 붙입니다.
    그리고 종목 → 업종 이름 전체 목록(sector_of)도 만들어요. 대시보드 '종목 조회'가 써요.
    한 종목이 두 업종에 들어 있으면(예: 금융과 보험) 종목 수가 적은, 더 좁은 업종을 골라요."""
    best = {}
    for sec in result["sectors"]:
        tickers = members.get(squeeze(sec["name"]), [])
        for t in tickers:
            if t not in best or len(tickers) < best[t][1]:
                best[t] = (sec["name"], len(tickers))
    result["sector_of"] = {t: v[0] for t, v in sorted(best.items())}

    for sec in result["sectors"]:
        tickers = [t for t in members.get(squeeze(sec["name"]), []) if t in quotes]
        if not tickers:
            continue
        sec["up"] = sum(1 for t in tickers if quotes[t]["d1"] > 0)
        sec["down"] = sum(1 for t in tickers if quotes[t]["d1"] < 0)
        sec["count"] = len(tickers)

        top = sorted(tickers, key=lambda t: quotes[t]["cap"], reverse=True)[:MEMBERS_TOP]
        rows = []
        for t in top:
            q = quotes[t]
            row = {
                "ticker": t,
                "name": names.get(t, t),
                "cap_eok": round(q["cap"] / 1e8),
                "d1": round(q["d1"], 2),
            }
            if q["close"] > 0 and q["close_w"] > 0:
                row["w1"] = pct(q["close"], q["close_w"])
            rows.append(row)
        sec["members"] = rows
    return result

def pct(now, before):
    return round((now / before - 1) * 100, 2)


def is_sector(name):
    """업종 지수인지 가려냅니다. '코스피 200'처럼 '코스피'로 시작하는 건 업종이 아닙니다."""
    return not name.startswith("코스피") and name not in SKIP_SECTORS


def build(days, tables):
    week_ago, yesterday, today = days

    indices = []
    for label, market, candidates in MAIN_INDICES:
        t = tables[market]
        name = next((c for c in candidates if c in t[today] and c in t[yesterday]), None)
        if name is None:
            print("  찾지 못한 지수:", label)
            continue
        indices.append({
            "name": label,
            "close": round(t[today][name], 2),
            "d1": pct(t[today][name], t[yesterday][name]),
        })

    sectors = []
    k = tables["KOSPI"]
    for name, close in k[today].items():
        if not is_sector(name) or name not in k[yesterday]:
            continue
        item = {"name": name, "d1": pct(close, k[yesterday][name])}
        if name in k[week_ago]:
            item["w1"] = pct(close, k[week_ago][name])
        sectors.append(item)
    sectors.sort(key=lambda s: s["d1"], reverse=True)

    return {"date": today, "indices": indices, "sectors": sectors}


# ── 3. 시장 폭: 오른 종목 수 vs 내린 종목 수 ─────────────────────────
# 지수는 삼성전자·하이닉스 몇 종목이 끌어도 오르지만, 폭은 '시장 전체가 같이 가는지'를 보여 줘요.
# 12/4처럼 지수가 오르는 동안 폭이 먼저 좁아지면, 그게 가장 이른 경고였어요.
BREADTH_KEEP = 20          # 며칠치를 쌓아 둘지
BREADTH_MARKETS = [("kospi", "KOSPI", "1001"), ("kosdaq", "KOSDAQ", "2001")]

NARROW_UP_D1 = 0.5         # 지수가 이만큼(%) 넘게 올랐는데
NARROW_UP_R = 0.45         #   오른 종목 비율이 이보다 낮으면 '좁은 상승'
BROAD_DOWN_R = 0.20        # 지수가 내렸고 오른 종목 비율이 이 이하면 '넓은 하락'
BROAD_UP_R = 0.75          # 지수가 올랐고 오른 종목 비율이 이 이상이면 '넓은 상승'
HOLD_UP_R = 0.55           # 지수가 내렸는데 오른 종목 비율이 이 이상이면 '하락 속 폭 버팀'
DIV_DAYS = 5               # 다이버전스를 볼 기간(거래일)
DIV_IDX = 1.0              # 그 기간 지수가 이만큼(%) 넘게 움직였는데
DIV_R_LOW, DIV_R_HIGH = 0.45, 0.55   #   평균 비율이 반대쪽이면 다이버전스


def count_breadth(df):
    """종목별 시세표에서 상승·하락·보합 종목 수를 셉니다. 거래정지(거래량 0)는 뺍니다."""
    df = df[df["거래량"] > 0]
    chg = df["등락률"]
    return {"up": int((chg > 0).sum()), "down": int((chg < 0).sum()), "flat": int((chg == 0).sum())}


def fetch_breadth(old_days):
    """최근 BREADTH_KEEP 거래일의 시장 폭을 돌려줍니다. 이미 받아 둔 날짜는 다시 받지 않아요.
    (첫 실행 때만 20일치를 한꺼번에 채워서 조금 오래 걸려요.)"""
    from pykrx import stock

    today = datetime.now()
    start = (today - timedelta(days=45)).strftime("%Y%m%d")
    end = today.strftime("%Y%m%d")

    closes = {}
    for key, _, code in BREADTH_MARKETS:
        idx = stock.get_index_ohlcv_by_date(start, end, code)
        closes[key] = [(d.strftime("%Y%m%d"), float(v)) for d, v in idx["종가"].items() if v > 0]
        time.sleep(0.5)

    dates = [d for d, _ in closes["kospi"]][-(BREADTH_KEEP + 1):]   # 등락 계산용으로 하루 더
    have = {x["date"]: x for x in old_days}
    out = []
    for i, d in enumerate(dates):
        if i == 0:
            continue
        row = {"date": d}
        for key, market, _ in BREADTH_MARKETS:
            c = dict(closes[key])
            prev = dates[i - 1]
            old = have.get(d, {}).get(key)
            if old and "up" in old:
                cnt = {k: old[k] for k in ("up", "down", "flat")}
            else:
                df = stock.get_market_ohlcv_by_ticker(d, market=market)
                if df.empty or df["거래대금"].sum() == 0:
                    print("  폭 건너뜀 (아직 데이터 없음):", market, d)
                    continue
                cnt = count_breadth(df)
                print("  폭 받음:", market, d, cnt)
                time.sleep(0.7)
            if d in c and prev in c:
                cnt["d1"] = pct(c[d], c[prev])
            row[key] = cnt
        if "kospi" in row:
            out.append(row)
    return out


def ratio(x):
    n = x["up"] + x["down"]
    return x["up"] / n if n else 0.5


def judge_breadth(days, key="kospi"):
    """쌓아 둔 폭 기록으로 판정 문장을 만듭니다. (인터넷 없이 돌아가는 순수 계산)
    돌려주는 것: [{"side": 1 또는 -1, "strong": bool, "text": ..., "why": ..., "span": "day"/"week"}]"""
    rows = [x[key] for x in days if key in x and "d1" in x[key]]
    if not rows:
        return []
    t = rows[-1]
    r, d1 = ratio(t), t["d1"]
    pct_r = round(r * 100)
    out = []

    def add(side, strong, text, why, span="day"):
        out.append({"side": side, "strong": strong, "text": text, "why": why, "span": span})

    if d1 >= NARROW_UP_D1 and r < NARROW_UP_R:
        add(-1, d1 >= 1 and r < 0.35, f"좁은 상승 — 지수 {d1:+.2f}%인데 오른 종목 {pct_r}%",
            "몇몇 대형주만 끌어올린 날이에요. 이런 날 뒤에 지수가 쉽게 뒤집혀요")
    elif d1 < 0 and r <= BROAD_DOWN_R:
        add(-1, r <= 0.15, f"넓은 하락 — 오른 종목 {pct_r}%뿐",
            "대부분 종목이 같이 빠진 날이에요. 특정 종목 문제가 아니라 시장 전체 매도예요")
    elif d1 < 0 and r >= HOLD_UP_R:
        add(1, False, f"하락 속 폭 버팀 — 지수 {d1:+.2f}%인데 오른 종목 {pct_r}%",
            "지수를 끌어내린 건 소수 대형주이고 나머지는 버텼어요")
    elif d1 > 0 and r >= BROAD_UP_R:
        add(1, r >= 0.85, f"넓은 상승 — 오른 종목 {pct_r}%",
            "대부분 종목이 같이 오른 날이에요")

    if len(rows) >= DIV_DAYS:
        w = rows[-DIV_DAYS:]
        idx5 = 1.0
        for x in w:
            idx5 *= 1 + x["d1"] / 100
        idx5 = (idx5 - 1) * 100
        avg = sum(ratio(x) for x in w) / len(w)
        if idx5 > DIV_IDX and avg < DIV_R_LOW:
            add(-1, idx5 > 3, f"{DIV_DAYS}일 다이버전스 — 지수 {idx5:+.1f}%인데 평균 폭 {avg*100:.0f}%",
                "지수는 오르는데 따라 오르는 종목이 줄고 있어요. 상승이 좁아지는 중이에요", "week")
        elif idx5 < -DIV_IDX and avg > DIV_R_HIGH:
            add(1, idx5 < -3, f"{DIV_DAYS}일 다이버전스 — 지수 {idx5:+.1f}%인데 평균 폭 {avg*100:.0f}%",
                "지수는 빠졌지만 대부분 종목은 버티고 있어요", "week")
    return out


def concentration(quotes):
    """지수 등락을 종목별 '기여'로 나눠요. 기여 = 어제 시가총액 × 오늘 등락률.
    코스피는 실제로는 유동주식 기준이라 이 계산은 시가총액으로 낸 어림값이에요.
    돌려주는 것: 추정 지수 등락, 무거운 두 종목의 기여(%p)와 몫(%), 두 종목을 뺀 나머지 등락, 기여 상위 종목."""
    prev = {}
    for t, q in quotes.items():
        if q.get("cap", 0) > 0 and q.get("d1") is not None and q["d1"] > -100:
            prev[t] = q["cap"] / (1 + q["d1"] / 100)          # 어제 시가총액
    total = sum(prev.values())
    if total <= 0:
        return None
    contrib = {t: prev[t] * quotes[t]["d1"] / 100 for t in prev}    # 원 단위 기여
    est = sum(contrib.values()) / total * 100
    heavy = [t for t, _ in HEAVY if t in prev]
    h_pp = sum(contrib[t] for t in heavy) / total * 100
    rest_prev = total - sum(prev[t] for t in heavy)
    ex = (sum(contrib.values()) - sum(contrib[t] for t in heavy)) / rest_prev * 100 if rest_prev > 0 else None
    movers = sorted(contrib, key=lambda t: abs(contrib[t]), reverse=True)[:MOVERS_TOP]
    return {
        "est_d1": round(est, 2),
        "heavy": [{"ticker": t, "name": n, "d1": round(quotes[t]["d1"], 2),
                   "pp": round(contrib[t] / total * 100, 2)} for t, n in HEAVY if t in prev],
        "heavy_pp": round(h_pp, 2),
        "heavy_share": round(h_pp / est * 100) if abs(est) >= 0.1 else None,   # 지수 등락 중 두 종목 몫(%)
        "ex_heavy_d1": round(ex, 2) if ex is not None else None,              # 두 종목을 뺀 나머지의 등락
        "weight": round(sum(prev[t] for t in heavy) / total * 100, 1),       # 두 종목의 시가총액 비중
        "movers": [{"ticker": t, "d1": round(quotes[t]["d1"], 2),
                    "pp": round(contrib[t] / total * 100, 2)} for t in movers],
    }


def attach_breadth(result, days):
    result["breadth"] = {
        "days": days,
        "judge": {key: judge_breadth(days, key) for key, _, _ in BREADTH_MARKETS},
        "settings": {"narrow_up_d1": NARROW_UP_D1, "narrow_up_r": NARROW_UP_R,
                     "broad_down_r": BROAD_DOWN_R, "broad_up_r": BROAD_UP_R, "div_days": DIV_DAYS},
    }
    return result


def load_old_breadth():
    try:
        with open("market.json", encoding="utf-8") as f:
            return json.load(f).get("breadth", {}).get("days", [])
    except Exception:
        return []


# ── 4. 실행 ─────────────────────────────────────────────────────────
if __name__ == "__main__":
    old_breadth = load_old_breadth()       # 덮어쓰기 전에 지난 기록부터 읽어 둬요
    days, tables = fetch_all()
    result = build(days, tables)
    if not result["indices"] and not result["sectors"]:
        raise RuntimeError("지수도 업종도 찾지 못했습니다. KRX 응답 형식이 바뀌었을 수 있습니다.")

    # 시장 폭도 '있으면 좋은' 정보예요. 실패하면 지난 기록이라도 남겨 둬요.
    try:
        attach_breadth(result, fetch_breadth(old_breadth))
    except Exception as e:
        print("  시장 폭 단계를 건너뜁니다:", e)
        if old_breadth:
            attach_breadth(result, old_breadth)

    # 구성 종목은 '있으면 좋은' 정보라, 실패해도 지수·업종 등락은 그대로 저장해요.
    try:
        members, quotes, names = fetch_members(days, [s["name"] for s in result["sectors"]])
        attach_members(result, members, quotes, names)
        conc = concentration(quotes)
        if conc:
            from pykrx import stock
            for m in conc["movers"]:
                if m["ticker"] not in names:
                    try:
                        names[m["ticker"]] = stock.get_market_ticker_name(m["ticker"])
                    except Exception:
                        names[m["ticker"]] = m["ticker"]
                m["name"] = names[m["ticker"]]
            conc["date"] = result["date"]
            result["concentration"] = conc
            print("  쏠림: 추정 등락", conc["est_d1"], "· 두 종목", conc["heavy_pp"], "%p · 나머지", conc["ex_heavy_d1"])
    except Exception as e:
        print("  구성 종목 단계를 건너뜁니다:", e)

    with open("market.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("저장 완료:", result["date"], "/ 지수", len(result["indices"]), "개, 업종", len(result["sectors"]), "개")
    print("  업종:", ", ".join(s["name"] for s in result["sectors"]))
