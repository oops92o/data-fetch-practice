"""
480일선 돌파 후보 — 백테스트 (한 번씩 손으로 돌리는 분석)

'국내 주식 발굴 프롬프트'의 패턴 조건을 규칙으로 바꿔, 지난 약 2년간 실제로 어땠는지 봐요.

신호 (돌파일 B 기준)
  · B 종가가 480일선 위, 전날 종가는 480일선 아래 (새로 넘은 날)
  · B 거래량 ≥ 직전 20일 평균 × VOL_X (기본 5배 = 500%)
  · 같은 종목은 20거래일 안에 한 번만 셉니다 (선 근처에서 오르내리며 여러 번 걸리는 것 방지)
검색일 S = B부터 10거래일(약 2주) 안에서, 처음으로 아래를 만족한 날
  · 이격도: 종가가 480일선 대비 0 ~ +10%
  · 시가총액 500억 ~ 5,000억
  · 제외: 우선주(코드 끝자리 0 아님), 스팩, 코넥스, 상장 480일 미만,
          그 사이 액면분할·감자 등으로 가격이 끊긴 종목 (등락률과 종가 변화가 어긋나는 날이 있으면)
  · 관리·경고·위험 종목: 과거 기록을 구할 수 없어 백테스트에선 못 걸러요 (카드에선 확인)

결과 1) 검색일 종가에 샀다면: 5일·20일 뒤 수익률, 같은 날 전 종목 평균과의 차이
결과 2) 매매 계획대로 했다면 (시초·갭 추격 금지, 눌림 지정가)
  · 진입: S 다음 날부터 10거래일 안에 480일선 × 1.05 이하로 내려오면 그 값(시가가 더 낮으면 시가)에 매수
  · 손절: 480일선 × 0.97 (검색일 기준으로 고정)
  · 목표: 1차 = 진입 + 1.5R, 2차 = 진입 + 3R (R = 진입 − 손절)
    1차에서 절반 팔고, 나머지는 손절을 본전으로 올려 2차까지
  · 최대 40거래일 보유, 같은 날 손절·목표 둘 다 닿으면 손절로 봐요 (보수적으로)
  → 체결률, 1차 도달률, 손절률, 거래당 평균 R

결과는 study/breakout480.json (자세한 숫자) 과 study/breakout480.md (요약) 에 저장해요.
"""
import gzip
import json
import os
import pickle
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np

KST = timezone(timedelta(hours=9))
MA_N = 480
VOL_AVG_N = 20
WINDOW = 10            # 돌파 후 검색일로 인정하는 거래일 수 (약 2주)
DEDUP = 20             # 같은 종목 재신호 금지 기간
BAND = (0.0, 10.0)     # 이격도 %
CAP = (500e8, 5000e8)  # 시가총액
ENTRY_WAIT = 10        # 눌림 기다리는 최대 거래일
ENTRY_TOP = 1.05       # 480일선 × 1.05 이하에서만 매수
STOP_K = 0.97          # 손절 = 480일선 × 0.97
T1_R, T2_R = 1.5, 3.0
HOLD = 40
ADJ_TOL = 1.5          # 등락률과 종가 변화가 이만큼(%p) 어긋나면 가격이 끊긴 날로 봐요

TOTAL_DAYS = int(os.environ.get("TOTAL_DAYS", "1010"))   # 받을 거래일 수 (480 + 검증 기간 + 앞으로 볼 날)
CACHE = os.environ.get("CACHE_FILE", "study_cache/ohlcv.pkl.gz")
OUT_JSON = "study/breakout480.json"
OUT_MD = "study/breakout480.md"


# ── 1. 데이터 ─────────────────────────────────────────────────────
def trading_days(n):
    from pykrx import stock
    now = datetime.now(KST)
    end = now if now.hour >= 16 else now - timedelta(days=1)
    start = (end - timedelta(days=int(n * 1.6) + 30)).strftime("%Y%m%d")
    df = stock.get_index_ohlcv_by_date(start, end.strftime("%Y%m%d"), "1001")
    return [d.strftime("%Y%m%d") for d in df.index][-n:]


def get_day(d):
    from pykrx import stock
    for attempt in range(4):
        try:
            df = stock.get_market_ohlcv(d, market="ALL")
            if df is not None and len(df):
                return df
        except Exception as e:  # 네트워크 끊김 등
            print(f"  다시 시도 {attempt + 1}/4: {d} {e}")
        time.sleep(3 * (attempt + 1))
    return None


def load_cache():
    try:
        with gzip.open(CACHE, "rb") as f:
            return pickle.load(f)
    except (OSError, EOFError, pickle.UnpicklingError):
        return {}


def save_cache(c):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with gzip.open(CACHE, "wb") as f:
        pickle.dump(c, f)


def collect(days):
    """{날짜: {코드: (시가, 고가, 저가, 종가, 거래량, 등락률, 시가총액 or None)}}"""
    cache = load_cache()
    todo = [d for d in days if d not in cache]
    print(f"거래일 {len(days)}일 중 저장된 {len(days) - len(todo)}일, 새로 받을 {len(todo)}일")
    t0 = time.time()
    for i, d in enumerate(todo, 1):
        df = get_day(d)
        if df is None:
            print(f"  {d} 못 받음 (건너뜀)")
            continue
        has_cap = "시가총액" in df.columns
        cache[d] = {code: (float(r["시가"]), float(r["고가"]), float(r["저가"]), float(r["종가"]),
                           float(r["거래량"]), float(r["등락률"]),
                           float(r["시가총액"]) if has_cap else None)
                    for code, r in df.iterrows()}
        if i % 25 == 0 or i == len(todo):
            save_cache(cache)
            print(f"  {i}/{len(todo)} ({d}) {time.time() - t0:.0f}초")
    return cache


def fill_caps(cache, days_needed):
    """시가총액이 시세에 없으면, 필요한 날만 따로 받아요."""
    from pykrx import stock
    for d in days_needed:
        snap = cache.get(d)
        if not snap or next(iter(snap.values()))[6] is not None:
            continue
        try:
            cap = stock.get_market_cap(d, market="ALL")["시가총액"]
        except Exception as e:
            print(f"  시총 못 받음 {d}: {e}")
            continue
        cache[d] = {c: v[:6] + (float(cap.get(c, 0)) or None,) for c, v in snap.items()}
    save_cache(cache)


def excluded_codes(last_day):
    """우선주·스팩·코넥스 → 제외할 코드와 이름."""
    from pykrx import stock
    names, konex = {}, set()
    try:
        konex = set(stock.get_market_ticker_list(last_day, market="KONEX"))
    except Exception:
        pass
    return konex, names


_NAMES = {}


def name_of(code):
    from pykrx import stock
    if code not in _NAMES:
        try:
            _NAMES[code] = stock.get_market_ticker_name(code) or code
        except Exception:
            _NAMES[code] = code
    return _NAMES[code]


def drop_spac(sigs, codes):
    """스팩은 이름으로만 구분돼서, 신호가 난 종목만 이름을 확인해 빼요."""
    return [g for g in sigs if "스팩" not in name_of(codes[g["j"]])]


# ── 2. 배열로 ─────────────────────────────────────────────────────
def to_arrays(cache, days):
    codes = sorted({c for d in days if d in cache for c in cache[d]})
    idx = {c: i for i, c in enumerate(codes)}
    T, N = len(days), len(codes)
    O, H, L, C, V, R = (np.full((T, N), np.nan) for _ in range(6))
    CAPA = np.full((T, N), np.nan)
    for t, d in enumerate(days):
        for c, v in cache.get(d, {}).items():
            j = idx[c]
            if v[3] <= 0:
                continue
            O[t, j], H[t, j], L[t, j], C[t, j], V[t, j], R[t, j] = v[:6]
            if v[6]:
                CAPA[t, j] = v[6]
    return codes, O, H, L, C, V, R, CAPA


def rolling_mean(x, n):
    """열마다 n일 단순평균 (빈 값이 하나라도 있으면 nan)."""
    T, N = x.shape
    out = np.full((T, N), np.nan)
    ok = ~np.isnan(x)
    cs = np.vstack([np.zeros((1, N)), np.cumsum(np.where(ok, x, 0), axis=0)])
    cnt = np.vstack([np.zeros((1, N)), np.cumsum(ok, axis=0)])
    for t in range(n - 1, T):
        full = (cnt[t + 1] - cnt[t + 1 - n]) == n
        out[t] = np.where(full, (cs[t + 1] - cs[t + 1 - n]) / n, np.nan)
    return out


def adjust_breaks(C, R):
    """가격이 끊긴 날(액면분할·감자 등) 표시: 등락률과 종가 변화가 어긋나는 날."""
    prev = np.vstack([np.full((1, C.shape[1]), np.nan), C[:-1]])
    calc = (C / prev - 1) * 100
    bad = np.abs(calc - R) > ADJ_TOL
    bad &= ~np.isnan(calc) & ~np.isnan(R)
    return bad


# ── 3. 신호 찾기 ──────────────────────────────────────────────────
def scan(codes, O, H, L, C, V, R, CAPA, vol_x=5.0, band=BAND, cap=CAP, konex=(), start_t=None):
    T, N = C.shape
    ma = rolling_mean(C, MA_N)
    vavg = rolling_mean(V, VOL_AVG_N)
    vavg_prev = np.vstack([np.full((1, N), np.nan), vavg[:-1]])   # 직전 20일 (그날 제외)
    breaks = adjust_breaks(C, R)
    brk_cum = np.cumsum(breaks, axis=0)
    skip = np.array([(c[-1] != "0") or (c in konex) for c in codes])

    start_t = start_t or MA_N
    sigs = []
    last_sig = np.full(N, -10 ** 9)
    for b in range(start_t, T):
        above = C[b] > ma[b]
        was_below = C[b - 1] <= ma[b - 1]
        vx = V[b] / vavg_prev[b]
        hit = above & was_below & (vx >= vol_x) & ~skip & ((b - last_sig) > DEDUP)
        for j in np.where(hit)[0]:
            last_sig[j] = b
            # 검색일 S: B~B+9 중 처음으로 이격도·시총 조건 만족
            for s in range(b, min(b + WINDOW, T)):
                if np.isnan(C[s, j]) or np.isnan(ma[s, j]):
                    break
                gap = (C[s, j] / ma[s, j] - 1) * 100
                cp = CAPA[s, j]
                if band[0] <= gap <= band[1] and (np.isnan(cp) or cap[0] <= cp <= cap[1]):
                    # 480일 + 앞으로 볼 기간 안에 가격이 끊긴 날이 있으면 제외
                    lo, hi = max(0, s - MA_N), min(T - 1, s + ENTRY_WAIT + HOLD)
                    if brk_cum[hi, j] - brk_cum[lo, j] > 0:
                        break
                    sigs.append({"j": j, "b": b, "s": s, "vx": round(float(vx[j]), 1),
                                 "gap": round(float(gap), 1), "cap": None if np.isnan(cp) else float(cp)})
                    break
    return sigs, ma


def fwd(C, s, j, k):
    if s + k >= C.shape[0] or np.isnan(C[s + k, j]):
        return None
    return (C[s + k, j] / C[s, j] - 1) * 100


def market_fwd(C, s, k):
    if s + k >= C.shape[0]:
        return None
    r = C[s + k] / C[s] - 1
    r = r[np.isfinite(r)]
    return float(np.mean(r) * 100) if len(r) else None


def simulate(O, H, L, C, ma, s, j):
    """매매 계획대로: 눌림 지정가 진입 → 손절/1차/2차."""
    T = C.shape[0]
    m = ma[s, j]
    top, stop = m * ENTRY_TOP, m * STOP_K
    entry, e_t = None, None
    for t in range(s + 1, min(s + 1 + ENTRY_WAIT, T)):
        if np.isnan(L[t, j]):
            continue
        if L[t, j] <= top:
            entry = min(O[t, j], top) if not np.isnan(O[t, j]) else top
            e_t = t
            break
    if entry is None:
        return {"filled": False}
    if entry <= stop:
        return {"filled": True, "r": -1.0, "first": "손절", "days": 0}
    risk = entry - stop
    t1, t2 = entry + T1_R * risk, entry + T2_R * risk
    half_done, res = False, 0.0
    for t in range(e_t, min(e_t + HOLD, T)):
        lo, hi = L[t, j], H[t, j]
        if np.isnan(lo):
            continue
        cur_stop = entry if half_done else stop
        # 진입한 날도 그날 저가가 손절 아래면 손절로 봐요 (진입 뒤인지 알 수 없어 보수적으로)
        if lo <= cur_stop:
            if half_done:
                return {"filled": True, "r": res, "first": "1차", "days": t - e_t}
            return {"filled": True, "r": -1.0, "first": "손절", "days": t - e_t}
        if not half_done and hi >= t1:
            half_done, res = True, 0.5 * T1_R
        if half_done and hi >= t2:
            return {"filled": True, "r": res + 0.5 * T2_R, "first": "1차", "second": True, "days": t - e_t}
    last = min(e_t + HOLD, T) - 1
    while last > e_t and np.isnan(C[last, j]):
        last -= 1
    move = (C[last, j] - entry) / risk
    if half_done:
        return {"filled": True, "r": res + 0.5 * max(move, 0.0), "first": "1차", "days": last - e_t}
    return {"filled": True, "r": float(move), "first": "기간 끝", "days": last - e_t,
            "open": last - e_t < HOLD - 1}


def summarize(sigs, O, H, L, C, ma, T):
    rows = []
    for g in sigs:
        s, j = g["s"], g["j"]
        r5, r20 = fwd(C, s, j, 5), fwd(C, s, j, 20)
        m5, m20 = market_fwd(C, s, 5), market_fwd(C, s, 20)
        sim = simulate(O, H, L, C, ma, s, j)
        rows.append({**g, "r5": r5, "r20": r20, "m5": m5, "m20": m20, "sim": sim})

    def avg(xs):
        xs = [x for x in xs if x is not None]
        return (round(float(np.mean(xs)), 2), round(float(np.median(xs)), 2), len(xs)) if xs else (None, None, 0)

    a5 = avg([r["r5"] for r in rows]); a20 = avg([r["r20"] for r in rows])
    ex5 = avg([r["r5"] - r["m5"] for r in rows if r["r5"] is not None and r["m5"] is not None])
    ex20 = avg([r["r20"] - r["m20"] for r in rows if r["r20"] is not None and r["m20"] is not None])
    win20 = [r["r20"] > 0 for r in rows if r["r20"] is not None]
    done = [r["sim"] for r in rows if r["sim"]["filled"] and not r["sim"].get("open")]
    filled = [r["sim"] for r in rows if r["sim"]["filled"]]
    first = {k: sum(x["first"] == k for x in done) for k in ("1차", "손절", "기간 끝")}
    return {
        "n": len(rows),
        "r5": {"avg": a5[0], "med": a5[1], "n": a5[2]},
        "r20": {"avg": a20[0], "med": a20[1], "n": a20[2], "win_pct": round(100 * np.mean(win20)) if win20 else None},
        "excess5": {"avg": ex5[0], "med": ex5[1]},
        "excess20": {"avg": ex20[0], "med": ex20[1]},
        "plan": {
            "filled_pct": round(100 * len(filled) / len(rows)) if rows else None,
            "n_done": len(done),
            "first": first,
            "t1_pct": round(100 * first["1차"] / len(done)) if done else None,
            "stop_pct": round(100 * first["손절"] / len(done)) if done else None,
            "t2_pct": round(100 * sum(1 for x in done if x.get("second")) / len(done)) if done else None,
            "avg_r": round(float(np.mean([x["r"] for x in done])), 2) if done else None,
        },
    }, rows


# ── 4. 실행 ───────────────────────────────────────────────────────
def main():
    days = trading_days(TOTAL_DAYS)
    print("기간:", days[0], "~", days[-1], f"({len(days)}거래일)")
    cache = collect(days)
    days = [d for d in days if d in cache]
    konex, _ = excluded_codes(days[-1])

    codes, O, H, L, C, V, R, CAPA = to_arrays(cache, days)
    T = len(days)
    # 시가총액이 시세에 없으면, 신호 후보가 있는 날만 따로 받아요
    if np.isnan(CAPA).all():
        cand, _ = scan(codes, O, H, L, C, V, R, CAPA, vol_x=3.0, cap=(0, 1e30), konex=konex)
        need = sorted({days[s] for g in cand for s in range(g["b"], min(g["b"] + WINDOW, T))})
        print(f"시가총액: 후보가 있는 {len(need)}일만 받아요")
        fill_caps(cache, need)
        codes, O, H, L, C, V, R, CAPA = to_arrays(cache, days)

    variants = [("기본 (거래량 5배)", 5.0), ("거래량 3배", 3.0), ("거래량 10배", 10.0)]
    out = {"period": [days[MA_N], days[-1]], "test_days": T - MA_N,
           "settings": {"ma": MA_N, "window": WINDOW, "band": BAND, "cap_eok": [CAP[0] / 1e8, CAP[1] / 1e8],
                        "entry_top": ENTRY_TOP, "stop": STOP_K, "t1_r": T1_R, "t2_r": T2_R, "hold": HOLD},
           "variants": {}}
    main_rows = None
    for label, vx in variants:
        sigs, ma = scan(codes, O, H, L, C, V, R, CAPA, vol_x=vx, konex=konex)
        sigs = drop_spac(sigs, codes)
        summ, rows = summarize(sigs, O, H, L, C, ma, T)
        out["variants"][label] = summ
        print(label, json.dumps(summ, ensure_ascii=False))
        if main_rows is None:
            main_rows = rows

    # 기본 조건 신호 목록 (최근 것부터)
    lst = []
    for r in sorted(main_rows, key=lambda x: -x["s"]):
        code = codes[r["j"]]
        lst.append({"code": code, "name": name_of(code),
                    "b": days[r["b"]], "s": days[r["s"]], "vx": r["vx"], "gap": r["gap"],
                    "cap_eok": round(r["cap"] / 1e8) if r["cap"] else None,
                    "r5": None if r["r5"] is None else round(r["r5"], 1),
                    "r20": None if r["r20"] is None else round(r["r20"], 1),
                    "plan": r["sim"]})
    out["signals"] = lst
    # 연도별 (시기에 따라 다른지)
    by_year = {}
    for r in main_rows:
        y = days[r["s"]][:4]
        by_year.setdefault(y, []).append(r)
    out["by_year"] = {y: {"n": len(v),
                          "r20_avg": round(float(np.mean([x["r20"] for x in v if x["r20"] is not None])), 2)
                          if any(x["r20"] is not None for x in v) else None,
                          "avg_r": round(float(np.mean([x["sim"]["r"] for x in v
                                                        if x["sim"]["filled"] and not x["sim"].get("open")])), 2)
                          if any(x["sim"]["filled"] and not x["sim"].get("open") for x in v) else None}
                      for y, v in sorted(by_year.items())}

    os.makedirs("study", exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=float)
    write_md(out)
    print("저장:", OUT_JSON, OUT_MD)


def write_md(out):
    L = [f"# 480일선 돌파 후보 백테스트", "",
         f"기간: {out['period'][0]} ~ {out['period'][1]} ({out['test_days']}거래일)", "",
         "| 조건 | 신호 | 5일 평균 | 20일 평균(중앙) | 20일 상승 비율 | 20일 초과(전 종목 대비) | 계획 체결률 | 1차 도달 | 손절 | 거래당 평균 R |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in out["variants"].items():
        p = v["plan"]
        L.append(f"| {k} | {v['n']} | {v['r5']['avg']}% | {v['r20']['avg']}% ({v['r20']['med']}%) | "
                 f"{v['r20']['win_pct']}% | {v['excess20']['avg']}% | {p['filled_pct']}% | {p['t1_pct']}% | "
                 f"{p['stop_pct']}% | {p['avg_r']} |")
    L += ["", "연도별 (기본 조건): " + ", ".join(f"{y} {v['n']}건 20일 {v['r20_avg']}% R {v['avg_r']}"
                                          for y, v in out["by_year"].items())]
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
