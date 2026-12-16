"""
외국인 '조용한 매집' 백테스트 — 외국인이 꾸준히 사는데 아직 안 오른 종목은 시장보다 나을까?

기간: 최근 약 2년. 1주(5거래일)마다 그날 알 수 있던 정보만으로 종목을 골라 20일·60일 뒤 성과를 봐요.

그날(t) 기준 지표 (모두 t 이전·당일 자료만)
  F20  = 최근 20거래일 외국인 순매수 합 ÷ 시가총액
  매수 묶음 = 20일을 5일씩 4묶음으로 나눠, 외국인이 순매수한 묶음 수
  (KRX 요청을 줄이려고 날마다 대신 5일 합계로 받아요. 많이 보내면 KRX 가 막아요)
  P20  = 20일 주가 변화
  지분율 변화 = 외국인 지분율(t) − 지분율(20일 전)

묶음
  · 조용한 매집:       F20 ≥ +1%, 매수 묶음 ≥ 3/4, |P20| ≤ 5%
  · 조용한 매집 + 지분율 +0.5%p 이상
  · 오르면서 매집:     F20 ≥ +1%, 매수 묶음 ≥ 3/4, P20 > +10%  (따라 사는 경우)
  · 외국인 매도:       F20 ≤ −1%, 매수 묶음 ≤ 1/4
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
FLOW_CACHE = "study_cache/foreign_block5.pkl.gz"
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


PAUSE = 1.0        # 요청 사이 쉬는 시간(초) — 짧은 시간에 많이 보내면 KRX 가 막아요
MAX_FAILS = 3      # 연속으로 이만큼 막히면 받기를 멈추고 받은 데까지 저장해요


class Blocked(Exception):
    """KRX 가 요청을 막는 중이에요. 받은 데까지 저장하고 다음 실행에서 이어 받아요."""


_fails = {"n": 0}


def retry(fn, what):
    """pykrx 는 오류가 나면 빈 표를 돌려주기도 해요. 빈 표도 실패로 봐요. 연속 실패가 쌓이면 Blocked."""
    for attempt in range(2):
        time.sleep(PAUSE)
        try:
            df = fn()
            if df is not None and len(df) and len(df.columns):
                _fails["n"] = 0
                return df
            print(f"  빈 응답 ({attempt + 1}/2): {what}")
        except Exception as e:
            print(f"  오류 ({attempt + 1}/2): {what} {e}")
        time.sleep(10)
    _fails["n"] += 1
    if _fails["n"] >= MAX_FAILS:
        raise Blocked(f"{MAX_FAILS}번 연속 막힘 (마지막: {what})")
    return None


def fetch_flows(blocks):
    """5거래일 묶음마다 외국인 순매수 합: {끝날: {코드: 금액(원)}}. blocks = [(시작날, 끝날)]"""
    from pykrx import stock
    c = load(FLOW_CACHE)
    todo = [b for b in blocks if b[1] not in c]
    print(f"외국인 순매수(5일 묶음): {len(blocks)}개 중 새로 받을 {len(todo)}개")
    t0 = time.time()
    try:
        for i, (a, e) in enumerate(todo, 1):
            snap, ok = {}, True
            for m in ("KOSPI", "KOSDAQ"):
                df = retry(lambda: stock.get_market_net_purchases_of_equities(a, e, m, "외국인"), f"{a}~{e} {m}")
                if df is None or "순매수거래대금" not in df.columns:
                    ok = False
                    continue
                snap.update({k: float(v) for k, v in df["순매수거래대금"].items()})
            if ok:
                c[e] = snap
            if i % 20 == 0 or i == len(todo):
                save(FLOW_CACHE, c)
                print(f"  {i}/{len(todo)} {time.time() - t0:.0f}초")
    except Blocked as ex:
        print("  멈춤:", ex)
    save(FLOW_CACHE, c)
    return c


def fetch_own(days):
    """{날짜: {코드: 외국인 지분율 %}}"""
    from pykrx import stock
    c = load(OWN_CACHE)
    todo = [d for d in days if d not in c]
    print(f"외국인 지분율: {len(days)}일 중 새로 받을 {len(todo)}일")
    _fails["n"] = 0
    try:
        for i, d in enumerate(todo, 1):
            snap = {}
            for m in ("KOSPI", "KOSDAQ"):
                df = retry(lambda: stock.get_exhaustion_rates_of_foreign_investment(d, m), f"지분율 {d} {m}")
                if df is not None and "지분율" in df.columns:
                    snap.update({k: float(v) for k, v in df["지분율"].items()})
            if snap:
                c[d] = snap
            if i % 25 == 0 or i == len(todo):
                save(OWN_CACHE, c)
                print(f"  {i}/{len(todo)}")
    except Blocked as ex:
        print("  지분율 받기 멈춤 (이번엔 지분율 없이 계산해요):", ex)
    save(OWN_CACHE, c)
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
    # 표본은 5일 간격이라, 5일 묶음 끝날 = 표본날과 그 앞 3묶음
    ends = sorted({t - k * STEP for t in samples for k in range(LOOK // STEP)})
    blocks = [(days[e - STEP + 1], days[e]) for e in ends]
    flows = fetch_flows(blocks)
    missing = sum(1 for _, e in blocks if e not in flows)
    print(f"순매수 묶음: {len(blocks) - missing}/{len(blocks)} 확보")
    own_days = sorted({days[t] for t in samples} | {days[t - LOOK] for t in samples})
    own = fetch_own(own_days)

    idx = {c: j for j, c in enumerate(codes)}
    F = np.full((T, N), np.nan)          # 5일 묶음 끝날에만 값이 있어요 (그 5일 합)
    for e in ends:
        snap = flows.get(days[e])
        if snap is None:
            continue
        F[e] = 0.0                       # 그날 목록에 없는 종목 = 거래 없음
        for c, v in snap.items():
            if c in idx:
                F[e, idx[c]] = v

    def band(cap):
        return "대형 (1조↑)" if cap >= 1e12 else ("중형 (3천억~1조)" if cap >= 3e11 else "소형 (3백억~3천억)")

    rows = []
    for t in samples:
        cap = CAPA[t]
        blk = F[[t - k * STEP for k in range(LOOK // STEP)]]   # 최근 5일 묶음 4개
        f20 = np.nansum(blk, axis=0)
        have = (~np.isnan(blk)).all(axis=0)
        pos = (blk > 0).sum(axis=0)                            # 4묶음 중 순매수 묶음 수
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
        "조용한 매집": lambda x: x["f20"] >= 1 and x["pos"] >= 3 and abs(x["p20"]) <= 5,
        "조용한 매집 + 지분율 +0.5%p": lambda x: x["f20"] >= 1 and x["pos"] >= 3 and abs(x["p20"]) <= 5
                                         and x["own"] is not None and x["own"] >= 0.5,
        "오르면서 매집 (20일 +10%↑)": lambda x: x["f20"] >= 1 and x["pos"] >= 3 and x["p20"] > 10,
        "외국인 매도": lambda x: x["f20"] <= -1 and x["pos"] <= 1,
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
