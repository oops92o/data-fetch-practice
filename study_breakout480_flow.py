"""
480일선 돌파 백테스트 2편 — 외국인·기관 수급이 붙은 신호만 보면 다를까?

study_breakout480.py 와 같은 신호(시세 캐시를 그대로 다시 써요)에,
신호가 난 종목의 외국인·기관 일별 순매수(pykrx, 종목별 2년치 한 번)를 붙여 나눠 봐요.

수급은 돌파일 B ~ 검색일 S 까지만 봐요 (S 뒤 정보는 쓰지 않아요 = 실제로 그날 알 수 있던 것만).
  · 외국인 순매수 > 0
  · 기관 순매수 > 0
  · 둘 다 > 0
  · 외국인+기관 합이 시가총액의 0.5% 이상 (꽤 강하게 산 경우)
  · 둘 다 순매도 (비교용)
결과: study/breakout480_flow.json · .md
"""
import gzip
import json
import os
import pickle
import time

import numpy as np

import study_breakout480 as B

FLOW_CACHE = "study_cache/flows.pkl.gz"
OUT_JSON = "study/breakout480_flow.json"
OUT_MD = "study/breakout480_flow.md"
STRONG = 0.005   # 외국인+기관 순매수 ≥ 시총 × 0.5%


def load_flows():
    try:
        with gzip.open(FLOW_CACHE, "rb") as f:
            return pickle.load(f)
    except (OSError, EOFError, pickle.UnpicklingError):
        return {}


def save_flows(c):
    os.makedirs(os.path.dirname(FLOW_CACHE), exist_ok=True)
    with gzip.open(FLOW_CACHE, "wb") as f:
        pickle.dump(c, f)


def fetch_flows(codes, start, end):
    """{코드: {날짜: (외국인, 기관)}} 순매수 금액(원)."""
    from pykrx import stock
    cache = load_flows()
    todo = [c for c in codes if c not in cache]
    print(f"수급: 종목 {len(codes)}개 중 새로 받을 {len(todo)}개")
    t0 = time.time()
    for i, c in enumerate(todo, 1):
        df = None
        for attempt in range(4):
            try:
                df = stock.get_market_trading_value_by_date(start, end, c)
                break
            except Exception as e:
                print(f"  다시 시도 {attempt + 1}/4: {c} {e}")
                time.sleep(3 * (attempt + 1))
        if df is None or not len(df):
            cache[c] = {}
        else:
            cache[c] = {d.strftime("%Y%m%d"): (float(r.get("외국인합계", 0)), float(r.get("기관합계", 0)))
                        for d, r in df.iterrows()}
        if i % 50 == 0 or i == len(todo):
            save_flows(cache)
            print(f"  {i}/{len(todo)} {time.time() - t0:.0f}초")
    return cache


def stats(rows):
    r20 = [r["r20"] for r in rows if r["r20"] is not None]
    ex20 = [r["r20"] - r["m20"] for r in rows if r["r20"] is not None and r["m20"] is not None]
    done = [r["sim"] for r in rows if r["sim"]["filled"] and not r["sim"].get("open")]
    if not r20:
        return {"n": len(rows)}
    return {"n": len(rows),
            "r20_avg": round(float(np.mean(r20)), 2), "r20_med": round(float(np.median(r20)), 2),
            "win_pct": round(100 * float(np.mean([x > 0 for x in r20]))),
            "ex20_avg": round(float(np.mean(ex20)), 2), "ex20_med": round(float(np.median(ex20)), 2),
            "stop_pct": round(100 * float(np.mean([x["first"] == "손절" for x in done]))) if done else None,
            "t1_pct": round(100 * float(np.mean([x["first"] == "1차" for x in done]))) if done else None,
            "avg_r": round(float(np.mean([x["r"] for x in done])), 2) if done else None}


def main():
    days = B.trading_days(B.TOTAL_DAYS)
    cache = B.load_cache()
    days = [d for d in days if d in cache]
    print("시세 캐시:", len(days), "거래일")
    konex, _ = B.excluded_codes(days[-1])
    codes, O, H, L, C, V, R, CAPA = B.to_arrays(cache, days)
    T = len(days)

    groups = {}
    all_codes = set()
    for label, vx in [("거래량 5배", 5.0), ("거래량 3배", 3.0)]:
        sigs, ma = B.scan(codes, O, H, L, C, V, R, CAPA, vol_x=vx, konex=konex)
        sigs = B.drop_spac(sigs, codes)
        _, rows = B.summarize(sigs, O, H, L, C, ma, T)
        groups[label] = rows
        all_codes |= {codes[r["j"]] for r in rows}

    flows = fetch_flows(sorted(all_codes), days[B.MA_N - 5], days[-1])

    out = {"period": [days[B.MA_N], days[-1]], "strong_cap_pct": STRONG * 100, "groups": {}}
    for label, rows in groups.items():
        for r in rows:
            f = flows.get(codes[r["j"]], {})
            span = days[r["b"]: r["s"] + 1]
            fo = sum(f.get(d, (0, 0))[0] for d in span)
            ins = sum(f.get(d, (0, 0))[1] for d in span)
            r["fo"], r["ins"], r["has"] = fo, ins, any(d in f for d in span)
        rows = [r for r in rows if r["has"]]
        cut = {
            "전체 (수급 자료 있는 것)": rows,
            "외국인 순매수": [r for r in rows if r["fo"] > 0],
            "기관 순매수": [r for r in rows if r["ins"] > 0],
            "외국인·기관 둘 다 순매수": [r for r in rows if r["fo"] > 0 and r["ins"] > 0],
            f"외국인+기관 ≥ 시총 {STRONG * 100:.1f}%": [r for r in rows if r["cap"] and (r["fo"] + r["ins"]) >= STRONG * r["cap"]],
            "둘 다 순매도 (비교)": [r for r in rows if r["fo"] < 0 and r["ins"] < 0],
        }
        out["groups"][label] = {k: stats(v) for k, v in cut.items()}
        # 연도별: '둘 다 순매수'가 해마다 같은 방향인지
        both = cut["외국인·기관 둘 다 순매수"]
        out["groups"][label]["연도별 (둘 다 순매수)"] = {
            y: stats([r for r in both if days[r["s"]][:4] == y]) for y in sorted({days[r["s"]][:4] for r in both})}
        print(label, json.dumps(out["groups"][label], ensure_ascii=False))

    os.makedirs("study", exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    L = ["# 480일선 돌파 + 수급 백테스트", "", f"기간: {out['period'][0]} ~ {out['period'][1]}", "",
         "수급은 돌파일 ~ 검색일까지의 순매수 합 (검색일 뒤 정보는 쓰지 않음)", ""]
    for label, g in out["groups"].items():
        L += [f"## {label}", "",
              "| 나눔 | 신호 | 20일 평균(중앙) | 오른 비율 | 전 종목 대비 20일 | 손절 먼저 | 1차 먼저 | 평균 R |",
              "|---|---|---|---|---|---|---|---|"]
        for k, v in g.items():
            if k.startswith("연도별") or "r20_avg" not in v:
                continue
            L.append(f"| {k} | {v['n']} | {v['r20_avg']}% ({v['r20_med']}%) | {v['win_pct']}% | "
                     f"{v['ex20_avg']}% ({v['ex20_med']}%) | {v['stop_pct']}% | {v['t1_pct']}% | {v['avg_r']} |")
        yr = g.get("연도별 (둘 다 순매수)", {})
        L += ["", "연도별 (둘 다 순매수): " + ", ".join(
            f"{y} {v['n']}건 20일 {v.get('r20_avg')}% R {v.get('avg_r')}" for y, v in yr.items()), ""]
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("저장:", OUT_JSON, OUT_MD)


if __name__ == "__main__":
    main()
