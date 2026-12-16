"""
외국인 '조용한 매집' 백테스트 — 외국인이 꾸준히 사는데 아직 안 오른 종목은 시장보다 나을까?

기간: 최근 약 2년. 1주(5거래일)마다 그날 알 수 있던 정보만으로 종목을 골라 20일·60일 뒤 성과를 봐요.

그날(t) 기준 지표 (모두 t 이전·당일 자료만)
  F20  = 최근 20거래일 외국인 순매수 합 ÷ 시가총액
  매수일 = 20일 중 외국인이 순매수한 날 수
  P20  = 20일 주가 변화
  지분율 변화 = 외국인 지분율(t) − 지분율(20일 전)

묶음
  · 조용한 매집:       F20 ≥ +1%, 매수일 ≥ 12, |P20| ≤ 5%
  · 조용한 매집 + 지분율 +0.5%p 이상
  · 오르면서 매집:     F20 ≥ +1%, 매수일 ≥ 12, P20 > +10%  (따라 사는 경우)
  · 외국인 매도:       F20 ≤ −1%, 매수일 ≤ 8
  · 전체 (비교 기준)
시총 구간: 대형 1조↑ / 중형 3천억~1조 / 소형 3백억~3천억
성과: 20일·60일 수익률, 같은 날 같은 구간 전 종목 평균 대비 초과수익, 시장을 이긴 비율
같은 종목이 여러 주 연속 걸리면 겹쳐 세는 셈이라, 서로 다른 종목 수도 함께 적어요.

시세는 study_breakout480.py 가 받아 둔 캐시를 다시 써요. 새로 받는 것:
  외국인 일별 순매수 (전 종목, 날마다) · 외국인 지분율 (표본 날짜만)
결과: study/foreign_accum.json · .md
"""
import gzip
import json
import os
import pickle
import time

import numpy as np

import study_breakout480 as B

TEST_DAYS = int(os.environ.get("TEST_DAYS", "520"))   # 표본을 뽑는 기간 (거래일)
STEP = 5
LOOK = 20
HORIZONS = (20, 60)
MIN_CAP = 300e8
FLOW_CACHE = "study_cache/foreign_daily.pkl.gz"
OWN_CACHE = "study_cache/foreign_own.pkl.gz"
OUT_JSON = "study/foreign_accum.json"
OUT_MD = "study/foreign_accum.md"


def load(path):
    try:
        with gzip.open(path, "rb") as f:
            return pickle.load(f)
    except (OSError, EOFError, pickle.UnpicklingError):
        return {}


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wb") as f:
        pickle.dump(obj, f)


def retry(fn, what):
    """pykrx 는 오류가 나면 빈 표를 돌려주기도 해요. 빈 표도 실패로 보고 다시 시도해요."""
    for attempt in range(5):
        try:
            df = fn()
            if df is not None and len(df) and len(df.columns):
                return df
            print(f"  빈 응답, 다시 시도 {attempt + 1}/5: {what}")
        except Exception as e:
            print(f"  다시 시도 {attempt + 1}/5: {what} {e}")
        time.sleep(5 * (attempt + 1))
    print(f"  건너뜀: {what}")
    return None


def fetch_flows(days):
    """{날짜: {코드: 외국인 순매수 금액(원)}}"""
    from pykrx import stock
    c = load(FLOW_CACHE)
    todo = [d for d in days if d not in c]
    print(f"외국인 순매수: {len(days)}일 중 새로 받을 {len(todo)}일")
    t0 = time.time()
    for i, d in enumerate(todo, 1):
        snap = {}
        ok = True
        for m in ("KOSPI", "KOSDAQ"):
            df = retry(lambda: stock.get_market_net_purchases_of_equities(d, d, m, "외국인"), f"{d} {m}")
            if df is None:
                ok = False
                continue
            if "순매수거래대금" not in df.columns:
                print(f"  열이 달라요 {d} {m}: {list(df.columns)}")
                ok = False
                continue
            col = "순매수거래대금"
            snap.update({k: float(v) for k, v in df[col].items()})
        if ok:
            c[d] = snap
        if i % 25 == 0 or i == len(todo):
            save(FLOW_CACHE, c)
            print(f"  {i}/{len(todo)} {time.time() - t0:.0f}초")
    return c


def fetch_own(days):
    """{날짜: {코드: 외국인 지분율 %}}"""
    from pykrx import stock
    c = load(OWN_CACHE)
    todo = [d for d in days if d not in c]
    print(f"외국인 지분율: {len(days)}일 중 새로 받을 {len(todo)}일")
    for i, d in enumerate(todo, 1):
        snap = {}
        for m in ("KOSPI", "KOSDAQ"):
            df = retry(lambda: stock.get_exhaustion_rates_of_foreign_investment(d, m), f"지분율 {d} {m}")
            if df is not None and "지분율" in df.columns:
                snap.update({k: float(v) for k, v in df["지분율"].items()})
        c[d] = snap
        if i % 25 == 0 or i == len(todo):
            save(OWN_CACHE, c)
            print(f"  {i}/{len(todo)}")
    return c


def stats(rows, h):
    r = [x[f"r{h}"] for x in rows if x.get(f"r{h}") is not None]
    ex = [x[f"ex{h}"] for x in rows if x.get(f"ex{h}") is not None]
    if not r:
        return None
    return {"n": len(r), "stocks": len({x["code"] for x in rows}),
            "avg": round(float(np.mean(r)), 2), "med": round(float(np.median(r)), 2),
            "up": round(100 * float(np.mean([v > 0 for v in r]))),
            "ex_avg": round(float(np.mean(ex)), 2), "ex_med": round(float(np.median(ex)), 2),
            "beat": round(100 * float(np.mean([v > 0 for v in ex])))}


def main():
    days = B.trading_days(B.TOTAL_DAYS)
    cache = B.load_cache()
    days = [d for d in days if d in cache]
    codes, O, H, L, C, V, R, CAPA = B.to_arrays(cache, days)
    T, N = C.shape
    konex, _ = B.excluded_codes(days[-1])
    skip = np.array([(c[-1] != "0") or (c in konex) for c in codes])
    brk = np.cumsum(B.adjust_breaks(C, R), axis=0)

    first = max(LOOK, T - TEST_DAYS)
    samples = list(range(first, T, STEP))
    flow_days = days[first - LOOK + 1:]
    flows = fetch_flows(flow_days)
    own_days = sorted({days[t] for t in samples} | {days[t - LOOK] for t in samples})
    own = fetch_own(own_days)

    idx = {c: j for j, c in enumerate(codes)}
    F = np.full((T, N), np.nan)
    for t, d in enumerate(days):
        for c, v in flows.get(d, {}).items():
            if c in idx:
                F[t, idx[c]] = v

    def band(cap):
        return "대형 (1조↑)" if cap >= 1e12 else ("중형 (3천억~1조)" if cap >= 3e11 else "소형 (3백억~3천억)")

    rows = []
    for t in samples:
        cap = CAPA[t]
        f20 = np.nansum(F[t - LOOK + 1:t + 1], axis=0)
        have = (~np.isnan(F[t - LOOK + 1:t + 1])).sum(axis=0) >= LOOK - 2
        pos = (F[t - LOOK + 1:t + 1] > 0).sum(axis=0)
        p20 = (C[t] / C[t - LOOK] - 1) * 100
        fut = {h: ((C[t + h] / C[t] - 1) * 100 if t + h < T else np.full(N, np.nan)) for h in HORIZONS}
        o_now, o_then = own.get(days[t], {}), own.get(days[t - LOOK], {})
        ok = (~skip) & have & np.isfinite(cap) & (cap >= MIN_CAP) & np.isfinite(p20)
        # 앞뒤로 가격이 끊긴 날(분할·감자)이 있으면 빼요
        lo, hi = t - LOOK, min(T - 1, t + max(HORIZONS))
        ok &= (brk[hi] - brk[lo]) == 0
        js = np.where(ok)[0]
        # 같은 날·같은 시총 구간의 평균 (시장 기준)
        bands = {j: band(cap[j]) for j in js}
        base = {}
        for h in HORIZONS:
            for b in set(bands.values()):
                v = [fut[h][j] for j in js if bands[j] == b and np.isfinite(fut[h][j])]
                base[(h, b)] = float(np.mean(v)) if v else None
        for j in js:
            c = codes[j]
            dz = (o_now[c] - o_then[c]) if (c in o_now and c in o_then) else None
            row = {"t": days[t], "code": c, "band": bands[j], "f20": float(f20[j] / cap[j] * 100),
                   "pos": int(pos[j]), "p20": float(p20[j]), "own": dz}
            for h in HORIZONS:
                r = fut[h][j]
                if np.isfinite(r) and base[(h, bands[j])] is not None:
                    row[f"r{h}"], row[f"ex{h}"] = float(r), float(r - base[(h, bands[j])])
            rows.append(row)
    print("표본:", len(rows), "건,", len(samples), "주")

    groups = {
        "전체 (비교 기준)": lambda x: True,
        "조용한 매집": lambda x: x["f20"] >= 1 and x["pos"] >= 12 and abs(x["p20"]) <= 5,
        "조용한 매집 + 지분율 +0.5%p": lambda x: x["f20"] >= 1 and x["pos"] >= 12 and abs(x["p20"]) <= 5
                                         and x["own"] is not None and x["own"] >= 0.5,
        "오르면서 매집 (20일 +10%↑)": lambda x: x["f20"] >= 1 and x["pos"] >= 12 and x["p20"] > 10,
        "외국인 매도": lambda x: x["f20"] <= -1 and x["pos"] <= 8,
    }
    bands_all = ["전체 시총", "대형 (1조↑)", "중형 (3천억~1조)", "소형 (3백억~3천억)"]
    out = {"period": [days[first], days[-1]], "samples": len(samples), "results": {}, "by_year": {}}
    for g, fn in groups.items():
        sel = [x for x in rows if fn(x)]
        out["results"][g] = {}
        for b in bands_all:
            s = sel if b == "전체 시총" else [x for x in sel if x["band"] == b]
            out["results"][g][b] = {f"{h}일": stats(s, h) for h in HORIZONS}
        out["by_year"][g] = {y: stats([x for x in sel if x["t"][:4] == y], 60)
                             for y in sorted({x["t"][:4] for x in sel})}
    # 가장 최근 표본에 걸린 '조용한 매집' 종목 (참고용)
    last = days[samples[-1]]
    out["latest"] = {"date": last, "stocks": [
        {"code": x["code"], "name": B.name_of(x["code"]), "band": x["band"], "f20": round(x["f20"], 2),
         "pos": x["pos"], "p20": round(x["p20"], 1), "own": None if x["own"] is None else round(x["own"], 2)}
        for x in rows if x["t"] == last and groups["조용한 매집"](x)][:40]}

    os.makedirs("study", exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    write_md(out)
    print(open(OUT_MD, encoding="utf-8").read())


def write_md(out):
    L = ["# 외국인 조용한 매집 백테스트", "",
         f"기간: {out['period'][0]} ~ {out['period'][1]}, 1주마다 표본 ({out['samples']}주)", "",
         "초과 = 같은 날·같은 시총 구간 전 종목 평균 대비, 이긴 비율 = 그 평균보다 나은 비율", ""]
    for g, by in out["results"].items():
        L += [f"## {g}", "", "| 시총 | 건수(종목) | 20일 평균 | 20일 초과(중앙) | 20일 이긴 비율 | 60일 평균 | 60일 초과(중앙) | 60일 이긴 비율 |",
              "|---|---|---|---|---|---|---|---|"]
        for b, v in by.items():
            a, c = v["20일"], v["60일"]
            if not a:
                L.append(f"| {b} | 0 | | | | | | |")
                continue
            c = c or {}
            L.append(f"| {b} | {a['n']}({a['stocks']}) | {a['avg']}% | {a['ex_avg']}% ({a['ex_med']}%) | {a['beat']}% | "
                     f"{c.get('avg', '')}% | {c.get('ex_avg', '')}% ({c.get('ex_med', '')}%) | {c.get('beat', '')}% |")
        yr = out["by_year"].get(g, {})
        L += ["", "연도별 60일 초과: " + ", ".join(f"{y} {v['n']}건 {v['ex_avg']}% (이긴 {v['beat']}%)"
                                               for y, v in yr.items() if v), ""]
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
