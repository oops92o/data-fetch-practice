"""
외국인의 코스피200 선물 매수·매도가 '새 베팅'인지 '헤지(보험) 정리'인지 자동으로 판별해서
hedge.json 으로 저장하고, 큰 움직임이 있던 날은 텔레그램으로도 알려 줍니다.
대시보드의 '외국인 선물, 새 베팅인가 헤지 정리인가' 카드가 이 파일을 씁니다.

── 왜 이런 판별이 필요한가 ──────────────────────────────────────────
외국인은 주식을 공매도하면서 동시에 선물을 사 두는 경우가 많아요(롱숏·매도차익거래).
  공매도(주가↑면 손해) + 선물 매수(지수↑면 이익) = 시장이 어느 쪽으로 가도 손익이 상쇄되는 '짝'
이 짝을 풀 때는 공매도한 주식을 되사고(숏커버 = 현물 매수), 선물 매수분은 팔아요(= 선물 매도).
그래서 '외국인 선물 매도'가 나와도 새로 하락에 거는 게 아니라 짝을 푸는 것일 수 있어요.

── 무엇으로 가려내나 ──────────────────────────────────────────────
① 미결제약정(아직 청산 안 된 선물 계약 수)
     선물 매도 + 미결제약정 감소 → 기존 매수 포지션을 '정리'한 쪽
     선물 매도 + 미결제약정 증가 → 새 매도 포지션이 '생긴' 쪽
   (미결제약정은 시장 전체 숫자라 외국인 몫만 따로 알 수는 없어요. 정황 증거예요.)
② 외국인 현물 순매수: 숏커버라면 현물 매수가 같이 나와요
③ 공매도 잔고(코스피): 짝을 풀었다면 줄어야 해요. 보통 2영업일 뒤에 확정돼요
④ 대차잔고(추적 종목 합계): 공매도 대기 물량. 하루 뒤에 나와요
⑤ 쌓아 둔 양: 최근 40거래일 외국인 선물 누적에서 '쌓은 구간'을 찾아, 그중 몇 %를 덜어냈는지

원자료: 한국거래소 정보데이터시스템 (선물 투자자별 거래실적, 선물 전종목 시세, 공매도 통계)
로그인: 저장소 Secrets 의 KRX_ID / KRX_PW, 텔레그램: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (없으면 알림만 건너뜀)
"""

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

from fetch_futures import futures_by_investor, recent_trading_days, side, spot_by_day

# ── 내 입맛대로 바꾸는 설정 ─────────────────────────────────────────
HIST_FILE = "hedge_history.json"   # 날짜별 원자료를 쌓아 두는 파일 (다음 실행 때 다시 받지 않으려고)
OUT_FILE = "hedge.json"            # 대시보드가 읽는 파일
HIST_DAYS = 60          # 몇 거래일치를 쌓아 둘지
REFRESH = 3             # 최근 며칠은 매번 다시 받아요 (야간장·공매도 잔고가 늦게 확정돼서)
BUILD_WINDOW = 40       # '쌓은 구간'을 찾을 기간(거래일)
FUT_QTY_FLAT = 1000     # 외국인 선물 순매수가 ±이 계약 수 안이면 '중립'
OI_FLAT = 1500          # 미결제약정 변화가 ±이 계약 수 안이면 '변화 작음'
SPOT_FLAT = 300         # 외국인 현물 순매수가 ±이 금액(억) 안이면 '중립'
NOTIFY_QTY = 3000       # 외국인 선물이 ±이 계약 수 이상 움직인 날만 텔레그램으로 알려요
# 규칙으로 못 찾는 지수 변경일은 여기에 적어요. 예: {"20261218": "FTSE 정기 변경"}
INDEX_EVENTS = {}
IDX_FLAT = 0.3          # 코스피200 등락이 ±이 %(퍼센트) 안이면 '보합'으로 보고 힘을 따지지 않아요
EXPIRY_WEEK = 3         # 만기일 며칠 전부터를 '만기 주간'으로 볼지 (3이면 월~목)
PAIR_SHARE = 0.5        # 쌓은 선물 금액의 이 비율 이상을 공매도(또는 현물 매도)가 받쳐야 그쪽을 '짝'으로 봐요
PROD = "KRDRVFUK2I"     # 코스피200 선물 (전종목 시세 화면의 상품 코드)
DASHBOARD = "https://oops92o.github.io/data-fetch-practice/"
EOK = 1e8


# ── 1. 받아 오기 ───────────────────────────────────────────────────
def num(v):
    """'1,234' '-' '' 같은 글자를 숫자로. 숫자가 아니면 None."""
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def futures_board(day):
    """하루치 코스피200 선물 시세판: 전체 미결제약정, 근월물 종가, 코스피200 현물 지수."""
    from pykrx.website.krx.future.core import 전종목시세

    df = 전종목시세().fetch(day, PROD)
    contracts = {}
    front = None
    spot = None
    for _, r in df.iterrows():
        name = str(r.get("ISU_NM", ""))
        if " F " not in name or " SP " in name:     # 스프레드(SP)는 빼고 선물 월물만
            continue
        oi = num(r.get("ACC_OPNINT_QTY")) or 0
        vol = num(r.get("ACC_TRDVOL")) or 0
        close = num(r.get("TDD_CLSPRC"))
        code = str(r.get("ISU_SRT_CD", ""))
        contracts[code] = int(oi)
        spot = num(r.get("SPOT_PRC")) or spot
        if close and (front is None or vol > front["vol"]):
            front = {"code": code, "name": name, "close": close, "vol": vol}
    if not contracts:
        return None
    return {
        "oi_total": sum(contracts.values()),
        "contracts": contracts,
        "front_name": front["name"] if front else None,
        "front_close": front["close"] if front else None,
        "spot_k200": spot,
    }


def short_balance_kospi(day):
    """그날 코스피 공매도 잔고: (합계 억, {종목: [잔고 주식 수, 주가]}). 보통 2영업일 뒤에 나와서, 아직 없으면 None."""
    from pykrx import stock

    df = stock.get_shorting_balance_by_ticker(day, "KOSPI")
    if df is None or df.empty or "공매도금액" not in df:
        return None
    total = float(df["공매도금액"].sum())
    if total <= 0:
        return None
    m = {}
    for t, r in df.iterrows():
        q, amt = float(r.get("공매도잔고", 0) or 0), float(r.get("공매도금액", 0) or 0)
        if q > 0:
            m[str(t)] = [int(q), round(amt / q, 1)]
    return round(total / EOK, 1), m


def qty_change(prev, cur):
    """주가 변화는 빼고 '주식 수 변화 × 전날 주가'로 잔고 변화(억)를 재요.
    금액 그대로 비교하면 주가가 6% 오른 날 잔고도 6% 는 것처럼 보여서예요."""
    tot = 0.0
    for t in set(prev) | set(cur):
        q0, p0 = prev.get(t, [0, None])
        q1, p1 = cur.get(t, [0, None])
        price = p0 or p1
        if price:
            tot += (q1 - q0) * price
    return round(tot / EOK, 1)


def short_trading(days):
    """날짜별 코스피 공매도 거래대금(억): {"20261130": {"foreign": 1234.5, "total": 2345.6}}"""
    from pykrx import stock

    df = stock.get_shorting_investor_value_by_date(days[0], days[-1], "KOSPI")
    out = {}
    for idx, r in df.iterrows():
        out[idx.strftime("%Y%m%d")] = {
            "foreign": round(float(r.get("외국인", 0)) / EOK, 1),
            "total": round(float(r.get("합계", 0)) / EOK, 1),
        }
    return out


def lending_by_day():
    """lending_history.json(대차 워크플로가 만든 파일)으로 날짜별 대차잔고 합계(억)를 계산해요.
    추적 종목(잔고 100억 이상 경험)만의 합계라 시장 전체 숫자와 같지는 않아요. 방향을 보는 용도예요."""
    if not os.path.exists("lending_history.json"):
        return {}
    with open("lending_history.json", encoding="utf-8") as f:
        h = json.load(f)
    out = {}
    for i, d in enumerate(h.get("dates", [])):
        tot, chg, n = 0.0, 0.0, 0
        for t, bals in h.get("bal", {}).items():
            pxs = h.get("px", {}).get(t, [])
            b = bals[i] if i < len(bals) else None
            p = pxs[i] if i < len(pxs) else None
            if b and p:
                tot += b * p
                n += 1
                b0 = bals[i - 1] if i >= 1 else None
                p0 = pxs[i - 1] if i >= 1 else None
                if b0 and p0:
                    chg += (b - b0) * p0     # 주가 변화는 빼고 빌린 주식 수 변화만
        if n:
            out[d] = {"lend": round(tot / EOK, 1), "d_lend": round(chg / EOK, 1) if i >= 1 else None}
    return out


def safe(label, fn, *args):
    """한 가지 자료가 실패해도 나머지는 계속 받도록 감싸요."""
    try:
        return fn(*args)
    except Exception as e:
        print(f"  {label} 실패(건너뜀): {e}")
        return None


def update_history():
    hist = {"version": 1, "days": {}, "notified": {}}
    if os.path.exists(HIST_FILE):
        with open(HIST_FILE, encoding="utf-8") as f:
            hist = json.load(f)
    days = recent_trading_days(HIST_DAYS)
    print("거래일:", days[0], "~", days[-1])

    old = hist["days"]
    recent = set(days[-REFRESH:])
    short_recent = set(days[-6:])
    todo = [d for d in days
            if d not in old or d in recent
            or (d in short_recent and old[d].get("short_bal") is None)]
    print("받을 날짜:", len(todo), "일")

    spot = safe("현물 수급", spot_by_day, days) or {}
    strade = safe("공매도 거래대금", short_trading, days) or {}
    lend = lending_by_day()

    for d in todo:
        rec = dict(old.get(d, {}))
        if d not in old or d in recent:
            f = safe(f"{d} 선물 투자자별", futures_by_investor, d) or {}
            fo = f.get("외국인")
            if fo:
                rec["fut_qty"], rec["fut_eok"] = fo["qty"], fo["eok"]
            b = safe(f"{d} 선물 시세판", futures_board, d)
            if b:
                rec.update(b)
            time.sleep(0.4)
        sb = safe(f"{d} 공매도 잔고", short_balance_kospi, d)
        rec["short_bal"] = sb[0] if sb else None
        if sb:
            hist.setdefault("short_map", {})[d] = sb[1]
        time.sleep(0.4)
        old[d] = rec
        print(f"  {d}: 선물 {rec.get('fut_qty')}계약 · 미결제 {rec.get('oi_total')} · 공매도잔고 {rec.get('short_bal')}억")

    # 범위로 한 번에 받는 자료는 날짜마다 덮어써요
    for d in days:
        rec = old.setdefault(d, {})
        if d in spot:
            rec["spot_foreign"] = spot[d].get("외국인")
        if d in strade:
            rec["short_foreign"] = strade[d]["foreign"]
            rec["short_total"] = strade[d]["total"]
        if d in lend:
            rec.update(lend[d])

    # 공매도 잔고 변화(주식 수 기준). 전날 종목별 잔고가 있어야 계산돼요.
    smap = hist.setdefault("short_map", {})
    for i in range(1, len(days)):
        d, p = days[i], days[i - 1]
        if d in smap and p in smap and (old[d].get("d_short") is None or d in todo):
            old[d]["d_short"] = qty_change(smap[p], smap[d])
    hist["short_map"] = {d: smap[d] for d in sorted(smap) if d in days[-8:]}   # 파일 크기 때문에 최근 8일만

    hist["days"] = {d: old[d] for d in days}
    keep = set(days[-10:])
    hist["notified"] = {d: v for d, v in hist.get("notified", {}).items() if d in keep}
    return hist


# ── 2. 해석 ────────────────────────────────────────────────────────
def second_thursday(y, m):
    d = date(y, m, 1)
    first_thu = d + timedelta(days=(3 - d.weekday()) % 7)
    return first_thu + timedelta(days=7)


def expiry_of(front_name):
    """'코스피200 F 202612 (주간)' → 2026-12-10 (만기 = 그 달 둘째 목요일)"""
    try:
        ym = [t for t in front_name.split() if t.isdigit() and len(t) == 6][0]
        return second_thursday(int(ym[:4]), int(ym[4:]))
    except (AttributeError, IndexError, ValueError):
        return None


def index_event(d, next_day=None):
    """그날이 지수 정기 변경 반영일이면 이름을 돌려줘요. 이런 날은 장 마감 동시호가에 지수 추종(패시브) 자금이
    몰려서 외국인 현물 숫자가 크게 튀어요.
      · MSCI: 2·5·8·11월 마지막 거래일 장 마감 기준으로 반영
      · 코스피200·코스닥150 정기 변경: 6·12월 선물·옵션 동시 만기일 장 마감 기준으로 반영
    next_day 는 기록상 다음 거래일이에요. 없으면(오늘이 마지막 기록이면) 달력상 남은 평일로 판단해요."""
    if d in INDEX_EVENTS:
        return INDEX_EVENTS[d]
    day = datetime.strptime(d, "%Y%m%d").date()
    if day.month in (6, 12) and day == second_thursday(day.year, day.month):
        return "코스피200 정기 변경"
    if day.month in (2, 5, 8, 11):
        if next_day is not None:
            last = next_day[:6] != d[:6]
        else:
            nxt = day + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            last = nxt.month != day.month
        if last:
            return "MSCI 정기 변경"
    return None


def qty_text(q):
    return f"{abs(int(q)):,}계약"


def eok_text(v):
    a = abs(v)
    return f"{a / 10000:.1f}조" if a >= 10000 else f"{a:,.0f}억"


def md(d):
    return f"{int(d[4:6])}/{int(d[6:])}"


CLASSES = {
    # (선물, 미결제, 현물): (코드, 짧은 이름, 색, 풀이)
    (-1, -1, 1): ("unwind_pair", "짝 풀기(헤지 정리)", "good",
                  "선물 매수분을 정리하면서 현물은 샀어요. 공매도+선물 매수 짝을 함께 푸는 모양이에요"),
    (-1, -1, 0): ("unwind_long", "선물 매수분 정리", "",
                  "새로 판 것보다 갖고 있던 선물 매수를 정리한 쪽이에요"),
    (-1, -1, -1): ("exit_long", "상승 베팅 철수", "bad",
                   "선물 매수분도 정리하고 현물도 팔았어요. 상승 쪽 베팅을 거둬들이는 모양이에요"),
    (-1, 1, 1): ("new_hedge", "새 헤지", "",
                 "현물은 사면서 선물은 새로 팔았어요. 종목은 담고 지수 하락만 막아 두는 모양이에요"),
    (-1, 1, 0): ("new_short", "새 선물 매도", "bad",
                 "새 매도 포지션이 생겼어요. 하락 베팅이거나 다른 곳의 헤지예요"),
    (-1, 1, -1): ("bear", "새 하락 베팅", "bad",
                  "현물을 팔면서 선물도 새로 팔았어요. 하락 쪽 확신이 커 보여요"),
    (1, 1, -1): ("build_pair", "짝 쌓기(현물 매도+선물 매수)", "",
                 "현물은 팔고 선물은 새로 샀어요. 롱숏·매도차익처럼 짝을 쌓는 모양이에요"),
    (1, 1, 0): ("new_long", "새 선물 매수", "good", "새 매수 포지션이 생겼어요. 반등 베팅이거나 헤지 쌓기예요"),
    (1, 1, 1): ("bull", "새 상승 베팅", "good", "현물·선물 모두 새로 샀어요. 상승 쪽 확신이 커 보여요"),
    (1, -1, 1): ("cover_short", "선물 숏커버 + 현물 매수", "good",
                 "선물 매도분을 되사면서 현물도 샀어요. 하락 베팅을 거둬들이는 모양이에요"),
    (1, -1, 0): ("cover_short", "선물 숏커버", "good", "갖고 있던 선물 매도를 되산 쪽이에요"),
    (1, -1, -1): ("cover_short", "선물 숏커버(현물은 매도)", "",
                  "선물 매도분은 되샀지만 현물은 팔았어요. 헤지 정리 성격이 강해요"),
}


def classify(fq, doi, spot, expiry_day):
    fs = side(fq, FUT_QTY_FLAT)
    ss = side(spot, SPOT_FLAT)
    if fs == 0:
        return ("flat", "선물 중립", "", "외국인 선물 움직임이 작아 판별할 게 없어요")
    if expiry_day:
        return ("expiry", "만기 영향", "",
                "만기·월물 교체 날이라 미결제약정이 크게 바뀌어 새 포지션인지 정리인지 가리기 어려워요")
    os_ = side(doi, OI_FLAT)
    if os_ == 0:
        direction = "매도" if fs < 0 else "매수"
        return ("unclear", f"선물 {direction}(판별 보류)", "",
                "미결제약정 변화가 작아 새 포지션인지 정리인지 가리기 어려워요")
    return CLASSES[(fs, os_, ss)]


QUADS = {
    # (지수, 미결제약정): (코드, 짧은 이름, 색, 풀이)
    # 미결제약정은 시장 전체 숫자라 방향이 없어요. 이름에 '누가' 샀고 팔았는지는 넣지 않고, 화면에서 투자자별 선물 매매를 따로 붙여요.
    (1, 1): ("new_up", "새 포지션 늘며 상승", "good",
             "시장 전체에서 새 포지션이 늘면서 올랐어요. 새 돈이 실린 상승이라 힘이 이어질 수 있어요"),
    (1, -1): ("cover_rally", "포지션 줄며 상승 (숏커버 가능성)", "",
              "포지션을 정리하면서 올랐어요. 되살 물량이 떨어지면 힘이 빠질 수 있어요"),
    (-1, 1): ("new_down", "새 포지션 늘며 하락", "bad",
              "시장 전체에서 새 포지션이 늘면서 내렸어요. 새로 판 쪽이 있다는 뜻이라 하락 힘이 이어질 수 있어요"),
    (-1, -1): ("liquidation", "포지션 줄며 하락 (정리 가능성)", "",
               "포지션을 정리하면서 내렸어요. 정리가 끝나면 하락이 멈출 수 있어요"),
}


def oi_quad(r):
    """지수 방향 × 미결제약정 증감으로 오늘 움직임의 '힘'을 네 칸 중 하나로 나눠요.
    방향은 지수가, 그 방향에 새 돈이 실렸는지(판이 커졌는지)는 미결제약정이 알려 줘요.
    미결제약정은 시장 전체 숫자라 누가 들어오고 나갔는지는 따로 봐야 해요."""
    chg, doi = r.get("k200_chg"), r.get("doi")
    if chg is None or doi is None:
        return None
    base = {"k200_chg": chg, "doi": doi, "expiry_week": bool(r.get("expiry_week"))}
    if r.get("expiry_day"):
        return dict(base, code="expiry", label="만기일", tone="",
                    note="만기로 근월물 계약이 사라져 미결제약정이 크게 줄어요. 이날은 힘을 따지지 않아요")
    is_, os_ = side(chg, IDX_FLAT), side(doi, OI_FLAT)
    if is_ == 0:
        return dict(base, code="idx_flat", label="지수 보합", tone="", note="지수 움직임이 작아 힘을 따질 게 없어요")
    if os_ == 0:
        return dict(base, code="oi_flat", label=f"{'상승' if is_ > 0 else '하락'} · 판 그대로", tone="",
                    note="미결제약정 변화가 작아 새 돈인지 정리인지 가리기 어려워요")
    code, label, tone, note = QUADS[(is_, os_)]
    q = dict(base, code=code, label=label, tone=tone, note=note)
    if r.get("expiry_week"):
        q["caution"] = ("만기 주간이라 미결제약정이 원래 줄어드는 때예요. 감소는 만기 앞 정리일 수 있어 약하게 봐요"
                        if os_ < 0 else "만기 주간인데도 늘었어요. 새 포지션 신호가 오히려 또렷한 편이에요")
    return q


def rows_from(hist):
    days = sorted(hist["days"])
    rows, prev = [], None
    for d in days:
        r = dict(hist["days"][d], date=d)
        r["doi"] = None
        r["expiry_day"] = False
        if prev and r.get("oi_total") is not None and prev.get("oi_total") is not None:
            r["doi"] = r["oi_total"] - prev["oi_total"]
            gone = [c for c, oi in (prev.get("contracts") or {}).items()
                    if oi >= 1000 and c not in (r.get("contracts") or {})]
            exp = expiry_of(prev.get("front_name"))
            r["expiry_day"] = bool(gone) or (exp is not None and exp.strftime("%Y%m%d") == d)
        r["d_short_bal"] = r.get("d_short")        # 주식 수 기준 변화(억)
        if r.get("front_close") is not None and r.get("spot_k200") is not None:
            r["basis"] = round(r["front_close"] - r["spot_k200"], 2)
        r["k200_chg"] = None
        if prev and r.get("spot_k200") and prev.get("spot_k200"):
            r["k200_chg"] = round((r["spot_k200"] / prev["spot_k200"] - 1) * 100, 2)
        exp_d = expiry_of(r.get("front_name"))
        left = (exp_d - datetime.strptime(d, "%Y%m%d").date()).days if exp_d else None
        r["expiry_week"] = left is not None and 0 <= left <= EXPIRY_WEEK
        r["cls"] = classify(r.get("fut_qty"), r["doi"], r.get("spot_foreign"), r["expiry_day"])
        r["quad"] = oi_quad(r)
        rows.append(r)
        prev = r
    for i, r in enumerate(rows):
        r["index_event"] = index_event(r["date"], rows[i + 1]["date"] if i + 1 < len(rows) else None)
    return rows


def buildup(rows):
    """최근 BUILD_WINDOW 거래일 외국인 선물 누적에서 '쌓은 구간'과 '그 뒤 덜어낸 양'을 찾아요."""
    w = [r for r in rows if r.get("fut_qty") is not None][-BUILD_WINDOW:]
    if len(w) < 5:
        return None
    cum, acc = [], 0
    for r in w:
        acc += r["fut_qty"]
        cum.append(acc)

    p = max(range(len(cum)), key=lambda i: cum[i])            # 매수 쪽 꼭대기
    t = min(range(p + 1), key=lambda i: cum[i])               # 그 전 바닥
    long_b = cum[p] - cum[t]
    p2 = min(range(len(cum)), key=lambda i: cum[i])           # 매도 쪽 바닥
    t2 = max(range(p2 + 1), key=lambda i: cum[i])
    short_b = cum[t2] - cum[p2]

    if long_b >= short_b:
        kind, s, e, built, undone = "long", t, p, long_b, cum[p] - cum[-1]
    else:
        kind, s, e, built, undone = "short", t2, p2, short_b, cum[-1] - cum[p2]

    def change(i, j):
        """i 다음 날부터 j 날까지 공매도 잔고 변화(주식 수 기준, 억)를 더해요. 빠진 날이 있으면 None."""
        vals = [w[k].get("d_short") for k in range(i + 1, j + 1)]
        return round(sum(vals), 1) if vals and all(v is not None for v in vals) else None

    # 쌓는 동안 선물 금액, 외국인 현물, 공매도 잔고를 같은 기간으로 더해 '짝의 상대'를 가려요.
    def total(key):
        vals = [w[k].get(key) for k in range(s + 1, e + 1) if w[k].get(key) is not None]
        return round(sum(vals), 1) if vals else None
    fut_eok = total("fut_eok")
    spot_build = total("spot_foreign")
    sb_build = change(s, e)
    partner, short_pct, spot_pct = pair_partner(kind, fut_eok, spot_build, sb_build)

    # 쌓는 동안·덜어내는 동안 공매도 잔고는 어떻게 움직였나 (최신 공매도 잔고가 있는 날까지)
    last_sb = max((i for i, r in enumerate(w) if r.get("d_short") is not None), default=None)
    sf = [r.get("short_foreign") for r in w if r.get("short_foreign") is not None]
    sf_build = [w[i].get("short_foreign") for i in range(s + 1, e + 1) if w[i].get("short_foreign") is not None]
    return {
        "kind": kind,
        "start": w[s]["date"], "peak": w[e]["date"],
        "built": int(built), "undone": int(undone),
        "undone_pct": round(undone / built * 100) if built else None,
        "short_bal_build": sb_build,
        "fut_eok_build": fut_eok,          # 쌓은 선물의 금액(억). 1계약 ≈ 코스피200 × 25만 원
        "spot_build": spot_build,          # 같은 기간 외국인 현물 순매수 합계(억)
        "partner": partner,                # short(공매도) · spot(현물) · none(짝 없음, 선물 자체 베팅)
        "short_pct": short_pct,            # 공매도 잔고 증가가 선물 금액의 몇 %인지
        "spot_pct": spot_pct,              # 현물 순매도(매수)가 선물 금액의 몇 %인지
        "short_bal_after": change(e, last_sb) if last_sb is not None and last_sb > e else None,
        "short_bal_after_to": w[last_sb]["date"] if last_sb is not None else None,
        "short_foreign_build_avg": round(sum(sf_build) / len(sf_build), 1) if sf_build else None,
        "short_foreign_avg": round(sum(sf) / len(sf), 1) if sf else None,
        "series": [{"date": r["date"], "cum": c, "short_bal": r.get("short_bal")} for r, c in zip(w, cum)],
    }


def pair_partner(kind, fut_eok, spot, sb):
    """쌓은 선물 금액을 무엇이 받쳐 줬는지 규모로 가려요.
    선물 매수를 쌓았다면: 같은 기간 새 공매도(공매도 잔고 증가)나 현물 순매도가 그 짝이에요.
    선물 매도를 쌓았다면: 같은 기간 현물 순매수가 그 짝이에요(종목은 담고 지수 하락만 막기).
    선물 금액의 PAIR_SHARE 이상이 되는 쪽을 짝으로 보고, 둘 다 크면 더 큰 쪽이에요."""
    if not fut_eok:
        return None, None, None
    size = abs(fut_eok)
    pct = lambda v: round(v / size * 100) if v is not None else None
    if kind == "long":
        short_pct = pct(max(sb, 0)) if sb is not None else None
        spot_pct = pct(max(-spot, 0)) if spot is not None else None
    else:
        short_pct = None                        # 선물 매도의 짝으로 공매도는 맞지 않아요
        spot_pct = pct(max(spot, 0)) if spot is not None else None
    cands = [(v, name) for v, name in ((short_pct, "short"), (spot_pct, "spot")) if v is not None]
    if not cands:
        return None, short_pct, spot_pct
    best_v, best = max(cands)
    return (best if best_v >= PAIR_SHARE * 100 else "none"), short_pct, spot_pct


# 짝의 상대별로 '짝 풀기'와 '짝 쌓기'를 풀어 말해요
PAIR_MEANING = {
    ("unwind_pair", "short"): "선물 매수분을 정리하면서 현물은 샀어요. 공매도+선물 매수 짝을 함께 푸는 모양이에요",
    ("unwind_pair", "spot"): "선물 매수분을 정리하면서 현물은 샀어요. 그동안 판 현물을 선물로 대신 들고 있다가, "
                             "선물을 팔고 현물을 되사는 모양이에요(현물 매도+선물 매수 짝 되돌리기)",
    ("unwind_pair", "none"): "선물 매수분을 정리하면서 현물은 샀어요. 다만 쌓을 때 짝이 될 만한 공매도·현물 매도가 작아서, "
                             "선물 상승 베팅을 현물로 갈아타는 쪽에 가까워요",
    ("build_pair", "short"): "현물은 팔고 선물은 새로 샀어요. 쌓는 동안 공매도도 크게 늘어 공매도+선물 매수 짝으로 보여요",
    ("build_pair", "spot"): "현물은 팔고 선물은 새로 샀어요. 현물 대신 선물로 들고 있거나 매도차익처럼 짝을 쌓는 모양이에요",
}


def monthly(rows):
    """월별 외국인 선물 순매수 합계(계약). 기록이 그 달 중간부터 시작했으면 partial 표시."""
    out = {}
    for r in rows:
        if r.get("fut_qty") is None:
            continue
        m = r["date"][:6]
        out.setdefault(m, {"month": m, "qty": 0, "days": 0, "first": r["date"]})
        out[m]["qty"] += r["fut_qty"]
        out[m]["days"] += 1
    first_day = rows[0]["date"] if rows else ""
    res = []
    for m in sorted(out)[-3:]:
        x = out[m]
        x["partial"] = x["first"] == first_day and int(first_day[6:]) > 3
        res.append(x)
    return res


def confirm(rows, i, partner=None):
    """i번째 날의 판별을 공매도 잔고(2영업일 뒤 확정)로 확인해요.
    쌓을 때 짝의 상대가 공매도가 아니었다면(partner 가 spot/none), 공매도 잔고는 판별을 뒤집을 근거가 못 돼서
    늘었어도 '엇갈림' 대신 참고(note)로만 적어요."""
    r = rows[i]
    code = r["cls"][0]
    d_sb = r.get("d_short_bal")
    if code not in ("unwind_pair", "unwind_long", "exit_long", "build_pair", "new_hedge"):
        return None
    if d_sb is None:
        if partner in ("spot", "none") and code in ("unwind_pair", "build_pair"):
            return {"state": "pending", "text": "짝의 상대가 주로 현물이라 같은 날 현물 매매가 핵심 근거예요. "
                                                "공매도 잔고는 2영업일 뒤 참고로 확인해요"}
        return {"state": "pending", "text": "공매도 잔고는 보통 2영업일 뒤 확정돼요. 그때 다시 확인해요"}
    if partner in ("spot", "none") and code in ("unwind_pair", "build_pair"):
        if (code == "unwind_pair" and d_sb < 0) or (code == "build_pair" and d_sb > 0):
            return {"state": "ok", "text": f"공매도 잔고도 {eok_text(d_sb)} {'줄어' if d_sb < 0 else '늘어'} 같은 방향이에요"}
        return {"state": "note", "text": f"공매도 잔고는 {eok_text(d_sb)} {'늘었' if d_sb > 0 else '줄었'}지만, "
                                         "이번 짝의 상대는 주로 현물이라 판별을 바꿀 정도는 아니에요"}
    if code in ("unwind_pair", "unwind_long", "exit_long"):
        if d_sb < 0:
            return {"state": "ok", "text": f"같은 날 공매도 잔고도 {eok_text(d_sb)} 줄어 짝 청산이 확인돼요"}
        return {"state": "warn",
                "text": f"공매도 잔고는 오히려 {eok_text(d_sb)} 늘었어요. 선물 보험만 벗겨진 상태라 하락에 더 노출돼요"}
    if code in ("build_pair", "new_hedge"):
        if d_sb > 0:
            return {"state": "ok", "text": f"같은 날 공매도 잔고도 {eok_text(d_sb)} 늘어 짝 쌓기가 확인돼요"}
        return {"state": "warn", "text": f"공매도 잔고는 {eok_text(d_sb)} 줄었어요. 공매도 짝이 아닌 다른 헤지일 수 있어요"}
    return None


def share_text(pct):
    """선물 금액 대비 비율을 사람 말로: 150% 안쪽은 %, 넘으면 '2.9배'처럼."""
    if pct is None:
        return "-"
    return f"{pct}%" if pct < 150 else f"{pct / 100:.1f}배"


def pair_lines(bu):
    """쌓은 선물을 무엇이 받쳐 줬는지 숫자 세 개를 나란히 보여 주고 결론을 붙여요."""
    fe, sp, sb = bu.get("fut_eok_build"), bu.get("spot_build"), bu.get("short_bal_build")
    if fe is None:
        return []
    sgn = lambda v: "+" if v > 0 else "−"
    parts = [f"선물 {sgn(fe)}{eok_text(fe)}"]
    if sp is not None:
        parts.append(f"외국인 현물 {sgn(sp)}{eok_text(sp)}")
    if sb is not None:
        parts.append(f"공매도 잔고 {sgn(sb)}{eok_text(sb)}(주식 수 기준)")
    out = ["쌓는 동안 " + " · ".join(parts) + "."]
    p, sp_pct, sh_pct = bu.get("partner"), bu.get("spot_pct"), bu.get("short_pct")
    if bu["kind"] == "long":
        if p == "short":
            out.append(f"→ 새 공매도가 선물 금액의 {share_text(sh_pct)}라 '공매도+선물 매수' 짝으로 볼 만해요.")
        elif p == "spot":
            out.append(f"→ 공매도 증가는 선물 금액의 {share_text(sh_pct)}뿐이고, 현물 순매도는 선물 금액의 {share_text(sp_pct)}예요. "
                       "'공매도' 짝보다 '현물 매도+선물 매수' 짝(현물 대신 선물로 들고 있기)에 가까워요.")
        elif p == "none":
            out.append("→ 짝이 될 만한 공매도·현물 매도가 선물 금액보다 훨씬 작아요. 선물 자체로 상승에 건 쪽에 가까워요.")
        if sb is None:
            out.append("(쌓은 기간 중 공매도 잔고가 빠진 날이 있어 공매도 쪽 비교는 빼고 봤어요.)")
    else:
        if p == "spot":
            out.append(f"→ 같은 기간 현물 순매수가 선물 금액의 {share_text(sp_pct)}예요. 종목은 담고 지수 하락만 막아 둔 짝에 가까워요.")
        elif p == "none":
            out.append("→ 짝이 될 만한 현물 매수가 작아요. 선물 자체로 하락에 건 쪽에 가까워요.")
    return out


def factors(rows, bu, months):
    """오늘 읽을거리를 코스피에 '상승 요인 / 하락 요인 / 참고'로 나눠요.
    strong=True 는 규모가 커서 눈여겨볼 것, note 는 왜 그쪽으로 분류했는지 한 줄이에요.
    h 는 그 항목이 보는 기간이에요: day(오늘 하루의 변화) · weeks(몇 주에 걸친 흐름) · trend(몇 달 추세).
    대시보드 '오늘 한눈에'가 기간별로 나눠 보여 줄 때 써요.
    날짜가 다른 자료(공매도 잔고는 2영업일, 대차는 1영업일 늦음)는 문장에 날짜를 붙여요."""
    r = rows[-1]
    up, down, info = [], [], []

    # kind: 출처 꼬리표. data = KRX·공공기관 숫자 그대로, calc = 우리 규칙으로 낸 계산,
    #       read = 원인·속내 해석(틀릴 수 있어요). venue="KRX" 는 넥스트레이드(NXT)가 빠진 KRX 기준 숫자.
    def add(lst, text, strong=False, note=None, h="day", span=None, kind="data", venue=None):
        item = {"text": text, "strong": bool(strong), "h": h, "kind": kind}
        if venue:
            item["venue"] = venue
        if note:
            item["note"] = note
        if span:
            item["span"] = span
        lst.append(item)

    d = md(r["date"])
    fq, doi, sp, ev = r.get("fut_qty"), r.get("doi"), r.get("spot_foreign"), r.get("index_event")

    # ① 외국인 현물
    if sp is not None and abs(sp) >= SPOT_FLAT:
        note = f"{ev} 반영일이라 일부는 지수 추종 매매예요" if ev else None
        add(up if sp > 0 else down, f"외국인 현물 {eok_text(sp)} 순{'매수' if sp > 0 else '매도'} ({d})",
            abs(sp) >= 5000, note, venue="KRX")

    # ② 외국인 선물: 미결제약정으로 '새로 생긴 것'인지 '정리'인지 나눠서
    if fq is not None and abs(fq) >= FUT_QTY_FLAT:
        what = f"{qty_text(fq)}(약 {eok_text(r.get('fut_eok') or 0)})"
        big = abs(fq) >= NOTIFY_QTY
        if r.get("expiry_day") or doi is None or abs(doi) < OI_FLAT:
            add(info, f"외국인 선물 {what} 순{'매수' if fq > 0 else '매도'} ({d})",
                note="만기이거나 미결제약정 변화가 작아 새 포지션인지 정리인지 가리기 어려워요")
        elif fq > 0 and doi > 0:
            add(up, f"외국인 선물 새 매수 {what} ({d})", big, "미결제약정이 늘어 새로 산 거예요", kind="read")
        elif fq > 0:
            add(up, f"외국인 선물 매도분 되사기 {what} ({d})", big, "하락 쪽 포지션을 거둬들이는 거예요", kind="read")
        elif doi > 0:
            add(down, f"외국인 선물 새 매도 {what} ({d})", big, "미결제약정이 늘어 새로 판 거예요. 하락 베팅이거나 새 헤지예요", kind="read")
        else:
            add(down, f"외국인 선물 매수분 정리 {what} ({d})", False,
                "미결제약정이 줄어 새 하락 베팅은 아니에요. 걱정은 작은 쪽이에요", kind="read")

    # ③ 쌓아 둔 선물 중 남은 양 (해석)
    if bu and bu["built"] >= FUT_QTY_FLAT * 3 and bu["undone"] > 0:
        left = bu["built"] - bu["undone"]
        left_pct = 100 - (bu["undone_pct"] or 0)
        dates = [x["date"] for x in bu["series"]]
        n_days = dates.index(bu["peak"]) - dates.index(bu["start"]) if bu["peak"] in dates and bu["start"] in dates else BUILD_WINDOW
        span = f"{md(bu['start'])}~{md(bu['peak'])}"
        if bu["kind"] == "long" and bu.get("partner") == "spot":
            add(up, f"아직 남은 짝: {span}에 쌓은 선물 매수 중 {left:,}계약({left_pct}%)", False,
                "짝의 상대가 현물 매도였다면, 마저 풀 때 현물을 다시 사요", h="weeks", span=f"{n_days}거래일", kind="read")
        elif bu["kind"] == "long" and bu.get("partner") == "short":
            add(up, f"아직 남은 짝: {span}에 쌓은 선물 매수 중 {left:,}계약({left_pct}%)", False,
                "짝의 상대가 공매도였다면, 마저 풀 때 숏커버(현물 되사기)가 나와요", h="weeks", span=f"{n_days}거래일", kind="read")
        elif bu["kind"] == "short":
            add(down, f"아직 남은 선물 매도: {span}에 쌓은 것 중 {left:,}계약({left_pct}%)", False,
                "하락 쪽 포지션이 아직 남아 있어요", h="weeks", span=f"{n_days}거래일", kind="calc")

    # ④ 공매도 잔고 (2영업일 늦게 나와요)
    last_sb = next((x for x in reversed(rows) if x.get("d_short_bal") is not None), None)
    if last_sb:
        v = last_sb["d_short_bal"]
        if abs(v) >= 100:
            add(up if v < 0 else down, f"공매도 잔고 {eok_text(v)} {'감소' if v < 0 else '증가'} ({md(last_sb['date'])})",
                abs(v) >= 3000, "공매도를 되사서 줄었어요" if v < 0 else "새로 공매도한 물량이 늘었어요")

    # ⑤ 대차잔고 (공매도 대기 물량, 1영업일 늦게 나와요)
    last_ld = next((x for x in reversed(rows) if x.get("d_lend") is not None), None)
    if last_ld:
        v = last_ld["d_lend"]
        if abs(v) >= 100:
            add(up if v < 0 else down, f"대차잔고 {eok_text(v)} {'감소' if v < 0 else '증가'} ({md(last_ld['date'])})",
                abs(v) >= 3000, "공매도 대기 물량이 줄었어요" if v < 0 else "공매도 대기 물량이 늘었어요")

    # ⑥ 외국인 공매도 거래대금 (평소 대비)
    sf = r.get("short_foreign")
    if sf is not None and bu and bu.get("short_foreign_avg"):
        ratio = round(sf / bu["short_foreign_avg"] * 100)
        if ratio > 105:
            add(down, f"외국인 공매도 거래대금 {eok_text(sf)}, 평소의 {ratio}% ({d})", ratio > 130, "새 공매도가 평소보다 많아요")
        elif ratio < 80:
            add(up, f"외국인 공매도 거래대금 {eok_text(sf)}, 평소의 {ratio}% ({d})", ratio < 60, "새 공매도가 줄고 있어요")

    # 참고: 지수 변경일, 짝 분석, 월별 합계
    if ev:
        add(info, f"오늘은 {ev} 반영일이에요",
            note="장 마감 동시호가에 지수 추종 자금이 몰려 외국인 현물 숫자가 커져요")
    if bu and bu["built"] >= FUT_QTY_FLAT * 3:
        pl = pair_lines(bu)
        if pl:
            add(info, pl[0], note=" ".join(pl[1:]).lstrip("→ ").strip() or None)
    if months:
        add(info, "월별 외국인 선물: " + " · ".join(
            f"{int(m['month'][4:])}월 {'+' if m['qty'] >= 0 else '−'}{qty_text(m['qty'])}" for m in months[-3:]))
    return {"up": up, "down": down, "info": info}


def story(rows, bu, months):
    """가장 최근 날을 사람 말로 풀어요."""
    r = rows[-1]
    code, label, tone, meaning = r["cls"]
    lines = []
    fq = r.get("fut_qty")
    if fq is not None:
        lines.append(f"{md(r['date'])} 외국인은 코스피200 선물 {qty_text(fq)}"
                     f"(약 {eok_text(r.get('fut_eok') or 0)}) 순{'매수' if fq > 0 else '매도'}했어요.")
    if r.get("expiry_day"):
        lines.append("만기·월물 교체가 있던 날이라 미결제약정 비교는 빼고 봐요.")
    elif r.get("quad") and r["quad"]["code"] in {v[0] for v in QUADS.values()}:
        q = r["quad"]
        lines.append(f"같은 날 전체 미결제약정은 {qty_text(q['doi'])} {'늘었' if q['doi'] > 0 else '줄었'}고 "
                     f"코스피200은 {q['k200_chg']:+.2f}% 움직였어요 → {q['label']}. {q['note']}."
                     + (f" ({q['caution']}.)" if q.get("caution") else ""))
    elif r.get("doi") is not None:
        lines.append(f"같은 날 전체 미결제약정은 {qty_text(r['doi'])} {'늘었' if r['doi'] > 0 else '줄었'}어요"
                     + (" → 새 포지션이 생긴 쪽이에요." if r["doi"] > OI_FLAT else
                        " → 있던 포지션을 정리한 쪽이에요." if r["doi"] < -OI_FLAT else " → 변화가 작아요."))
    if r.get("spot_foreign") is not None:
        s = r["spot_foreign"]
        lines.append(f"현물은 {eok_text(s)} 순{'매수' if s > 0 else '매도'}했어요.")
    if r.get("index_event"):
        lines.append(f"오늘은 {r['index_event']} 반영일이에요. 장 마감 동시호가에 지수 추종 자금이 몰리는 날이라, "
                     "외국인 현물 숫자 중 일부는 방향 베팅이 아닌 기계적 매매예요.")
    if bu and bu["built"] >= FUT_QTY_FLAT * 3:
        word = "순매수" if bu["kind"] == "long" else "순매도"
        txt = f"{md(bu['start'])}~{md(bu['peak'])}에 선물 {word} {bu['built']:,}계약을 쌓았고, 그 뒤 "
        if bu["undone"] > 0:
            txt += f"{bu['undone']:,}계약({bu['undone_pct']}%)을 덜어냈어요."
        else:
            txt += "아직 덜어내지 않았어요(꼭대기가 오늘이에요)." if bu["peak"] == r["date"] else "더 쌓았어요."
        lines.append(txt)
        lines.extend(pair_lines(bu))
    for m in months[-2:]:
        q = m["qty"]
        lines.append(f"{int(m['month'][4:])}월{'(기록 시작 이후)' if m['partial'] else ''} 외국인 선물 순{'매수' if q >= 0 else '매도'} "
                     f"합계는 {qty_text(q)}이에요({m['days']}거래일).")
    sf = r.get("short_foreign")
    if sf is not None and bu and bu.get("short_foreign_avg"):
        ratio = round(sf / bu["short_foreign_avg"] * 100)
        lines.append(f"외국인 공매도 거래대금은 {eok_text(sf)} 원(최근 {BUILD_WINDOW}거래일 평균의 {ratio}%)이에요"
                     + (" → 새 공매도는 줄어드는 중." if ratio < 80 else " → 새 공매도가 많아요." if ratio > 120 else "."))
    last_sb = next((x for x in reversed(rows) if x.get("d_short_bal") is not None), None)
    if last_sb:
        lines.append(f"공매도 잔고 최신치({md(last_sb['date'])})는 전날보다 {eok_text(last_sb['d_short_bal'])} "
                     f"{'늘었' if last_sb['d_short_bal'] > 0 else '줄었'}어요.")
    last_ld = next((x for x in reversed(rows) if x.get("d_lend") is not None), None)
    if last_ld:
        lines.append(f"대차잔고(추적 종목 합계) 최신치({md(last_ld['date'])})는 전날보다 {eok_text(last_ld['d_lend'])} "
                     f"{'늘었' if last_ld['d_lend'] > 0 else '줄었'}어요.")
    return lines


def verdict(rows, conf):
    code, label, tone, meaning = rows[-1]["cls"]
    if conf and conf["state"] == "ok":
        return label + " · 확인됨", tone, meaning
    if conf and conf["state"] == "warn":
        return label + " · 엇갈림", "bad", meaning
    if conf and conf["state"] == "pending":
        return label + " · 잠정", tone, meaning
    return label, tone, meaning


# ── 3. 텔레그램 ─────────────────────────────────────────────────────
def send(text):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("  텔레그램 설정이 없어 알림은 건너뛰어요")
        return False
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode("utf-8")
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=30) as res:
        ok = json.loads(res.read().decode("utf-8")).get("ok")
    print("  텔레그램 전송:", ok)
    return bool(ok)


def notify(hist, rows, out):
    sent = hist.setdefault("notified", {})
    last = rows[-1]
    # ① 오늘 큰 움직임 → 잠정 판별 알림 (하루 한 번)
    if last.get("fut_qty") is not None and abs(last["fut_qty"]) >= NOTIFY_QTY and last["date"] not in sent:
        text = (f"<b>외국인 선물 판별 · {md(last['date'])}</b>\n<b>{out['verdict']['label']}</b>\n"
                + "\n".join("· " + s for s in out["story"]) + f"\n\n{DASHBOARD}")
        if send(text):
            sent[last["date"]] = "final" if out["verdict"].get("confirm_state") in ("ok", "warn") else "prelim"
    # ② 잠정으로 보냈던 날이 공매도 잔고로 확정되면 한 줄 더
    partner = (out.get("buildup") or {}).get("partner")
    for i, r in enumerate(rows):
        if sent.get(r["date"]) == "prelim":
            c = confirm(rows, i, partner)
            if c and c["state"] in ("ok", "warn"):
                mark = "✅ 확인" if c["state"] == "ok" else "⚠️ 엇갈림"
                if send(f"<b>{md(r['date'])} 외국인 선물 판별 {mark}</b>\n{r['cls'][1]} → {c['text']}"):
                    sent[r["date"]] = "final"


# ── 4. 실행 ────────────────────────────────────────────────────────
def main():
    hist = update_history()
    out, rows = build(hist)

    try:
        notify(hist, rows, out)
    except Exception as e:
        print("  텔레그램 알림 실패(저장은 계속):", e)

    with open(HIST_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False)
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("저장 완료:", out["date"], out["verdict"]["label"])
    for s in out["story"]:
        print("  ·", s)


def build(hist):
    """쌓아 둔 기록(hist)만으로 hedge.json 내용을 만들어요. 인터넷이 필요 없어요."""
    rows = rows_from(hist)
    rows = [r for r in rows if r.get("fut_qty") is not None or r.get("oi_total") is not None]
    if not rows:
        raise RuntimeError("선물 자료를 하나도 받지 못했어요.")

    bu = buildup(rows)
    partner = bu.get("partner") if bu else None
    months = monthly(rows)
    conf = confirm(rows, len(rows) - 1, partner)
    label, tone, meaning = verdict(rows, conf)
    meaning = PAIR_MEANING.get((rows[-1]["cls"][0], partner), meaning)
    last = rows[-1]
    exp = expiry_of(last.get("front_name"))
    basis = last.get("basis")
    bases = [r["basis"] for r in rows[-20:] if r.get("basis") is not None]

    quad = last.get("quad")
    if quad:
        run = 0
        for r in reversed(rows):
            if (r.get("quad") or {}).get("code") != quad["code"]:
                break
            run += 1
        quad = dict(quad, run=run, expiry=exp.strftime("%Y%m%d") if exp else None)

    table = []
    for i in range(max(0, len(rows) - 8), len(rows)):
        r = rows[i]
        c = confirm(rows, i, partner)
        table.append({
            "date": r["date"], "fut_qty": r.get("fut_qty"), "doi": None if r["expiry_day"] else r.get("doi"),
            "spot": r.get("spot_foreign"), "d_short_bal": r.get("d_short_bal"),
            "code": r["cls"][0], "label": r["cls"][1], "tone": r["cls"][2],
            "event": r.get("index_event"),
            "k200_chg": r.get("k200_chg"), "quad": (r.get("quad") or {}).get("code"),
            "expiry_week": bool(r.get("expiry_week")),
            "confirm": c["state"] if c else None,
        })

    out = {
        "version": 1,
        "date": last["date"],
        "verdict": {"label": label, "tone": tone, "meaning": meaning, "code": last["cls"][0],
                    "confirm_state": conf["state"] if conf else None,
                    "confirm_text": conf["text"] if conf else None},
        "story": story(rows, bu, months),
        "factors": factors(rows, bu, months),
        "today": {
            "fut_qty": last.get("fut_qty"), "fut_eok": last.get("fut_eok"),
            "doi": last.get("doi"), "oi_total": last.get("oi_total"), "expiry_day": last["expiry_day"],
            "spot_foreign": last.get("spot_foreign"),
            "short_foreign": last.get("short_foreign"),
            "basis": basis, "basis_avg20": round(sum(bases) / len(bases), 2) if bases else None,
            "front_name": last.get("front_name"),
            "expiry": exp.strftime("%Y%m%d") if exp else None,
            "index_event": last.get("index_event"),
            "quad": quad,
        },
        "buildup": bu,
        "months": months,
        "days": table,
        "settings": {"fut_qty_flat": FUT_QTY_FLAT, "oi_flat": OI_FLAT, "spot_flat": SPOT_FLAT,
                     "notify_qty": NOTIFY_QTY, "window": BUILD_WINDOW,
                     "idx_flat": IDX_FLAT, "expiry_week": EXPIRY_WEEK},
        "updated": datetime.utcnow().strftime("%Y-%m-%dT%H:%MZ"),
    }
    return out, rows


if __name__ == "__main__":
    main()
