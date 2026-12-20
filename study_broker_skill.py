"""
증권사 '적중률'은 꾸준할까? — 앞 기간에 잘한 증권사가 뒤 기간에도 잘하는지 (한 번씩 돌리는 분석)

자료: study/tp_all.csv (한경 컨센서스 무료 목록, 대시보드가 매일 모음). 애널리스트 이름은 없고 증권사만 있어요.

리포트마다 계산하는 것 (리포트 날짜 종가 기준)
  · ex20, ex60 : 이후 20·60거래일 주가 − 같은 기간 코스피 (%p)  ← '시장보다 나았나'
  · rel20      : ex20 − 같은 종목에 앞뒤 30일 안에 나온 다른 증권사 리포트들의 ex20 평균
                 ← 좋은 종목에 리포트가 몰린 효과를 빼고, 같은 종목을 다룬 동료보다 나았나
  · hit120     : 60거래일(약 3개월) 안에 종가가 목표가에 닿았나 (흔히 말하는 '목표가 적중률')
  · upside     : 목표가 ÷ 그날 종가 − 1 (목표가를 얼마나 높게 잡았나)

꾸준함 검사
  · 앞 기간(A: 2026-05-31 이전) / 뒤 기간(B: 2026-06-01 이후)으로 나눠 증권사별 평균을 내고
  · 두 기간 순위가 얼마나 비슷한지(스피어만 순위상관)와, 우연으로 이만큼 비슷할 확률(순서 섞기 1만 번)을 봐요.
  · A 상위 절반 증권사들이 B에서 하위 절반보다 나았는지도 봐요.
  · 각 기간에 리포트 20건 이상인 증권사만 넣어요.
결과: study/broker_skill.json · .md
"""
import csv
import json
import os
import random
import time
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

SRC = "study/tp_all.csv"
OUT_JSON = "study/broker_skill.json"
OUT_MD = "study/broker_skill.md"
SPLIT = "20260601"
MIN_N = 20
PEER_DAYS = 30
HIT_DAYS = 60


def load_reports():
    rows = list(csv.DictReader(open(SRC, encoding="utf-8")))
    seen, out = set(), []
    for r in rows:
        if r["key"] in seen:
            continue
        seen.add(r["key"])
        try:
            tp = float(r["tp"])
        except ValueError:
            continue
        if tp <= 0:
            continue
        out.append({"d": r["date"], "code": r["code"], "name": r["name"], "b": r["broker"].strip(),
                    "tp": tp, "op": r["opinion"]})
    out.sort(key=lambda x: (x["code"], x["b"], x["d"]))
    # 같은 증권사·같은 종목의 직전 목표가와 비교해 상향/하향/유지/신규
    last = {}
    for r in out:
        k = (r["code"], r["b"])
        p = last.get(k)
        r["kind"] = "신규" if p is None else ("상향" if r["tp"] > p * 1.001 else ("하향" if r["tp"] < p * 0.999 else "유지"))
        last[k] = r["tp"]
    return out


def fetch_prices(codes, start, end):
    from pykrx import stock
    k = stock.get_index_ohlcv_by_date(start, end, "1001")["종가"]
    kx = {d.strftime("%Y%m%d"): float(v) for d, v in k.items() if v > 0}
    px = {}
    for n, code in enumerate(codes, 1):
        for attempt in range(3):
            try:
                c = stock.get_market_ohlcv_by_date(start, end, code, adjusted=True)["종가"]
                px[code] = {d.strftime("%Y%m%d"): float(v) for d, v in c.items() if v > 0}
                break
            except Exception as e:
                print(f"  {code} 다시 시도 {attempt + 1}/3: {e}")
                time.sleep(3)
        if n % 50 == 0:
            print(f"  주가 {n}/{len(codes)}")
        time.sleep(0.2)
    return kx, px


def attach(reports, kx, px):
    kdays = sorted(kx)
    for r in reports:
        p = px.get(r["code"], {})
        days = [d for d in kdays if d in p]
        t = next((i for i, d in enumerate(days) if d >= r["d"]), None)
        r.update({"ex20": None, "ex60": None, "hit120": None, "upside": None})
        if t is None:
            continue
        d0 = days[t]
        base, kb = p[d0], kx[d0]
        r["upside"] = (r["tp"] / base - 1) * 100
        for h in (20, 60):
            if t + h < len(days):
                d1 = days[t + h]
                r[f"ex{h}"] = ((p[d1] / base) - (kx[d1] / kb)) * 100
        if t + HIT_DAYS < len(days) and r["upside"] > 0:
            r["hit120"] = any(p[d] >= r["tp"] for d in days[t + 1:t + HIT_DAYS + 1])
        r["t"] = t
    # 같은 종목 동료 대비 (앞뒤 PEER_DAYS 달력일, 다른 증권사)
    by_code = defaultdict(list)
    for r in reports:
        if r["ex20"] is not None:
            by_code[r["code"]].append(r)
    for code, rs in by_code.items():
        for r in rs:
            d = datetime.strptime(r["d"], "%Y%m%d")
            peers = [q["ex20"] for q in rs if q["b"] != r["b"]
                     and abs((datetime.strptime(q["d"], "%Y%m%d") - d).days) <= PEER_DAYS]
            r["rel20"] = r["ex20"] - float(np.mean(peers)) if peers else None
    return reports


def mean(xs):
    xs = [x for x in xs if x is not None]
    return float(np.mean(xs)) if xs else None


def broker_table(rs):
    g = defaultdict(list)
    for r in rs:
        g[r["b"]].append(r)
    out = {}
    for b, xs in g.items():
        hits = [x["hit120"] for x in xs if x["hit120"] is not None]
        out[b] = {"n": len(xs),
                  "ex20": mean([x["ex20"] for x in xs]), "n20": sum(x["ex20"] is not None for x in xs),
                  "ex60": mean([x["ex60"] for x in xs]), "n60": sum(x["ex60"] is not None for x in xs),
                  "rel20": mean([x.get("rel20") for x in xs]), "nrel": sum(x.get("rel20") is not None for x in xs),
                  "hit120": (100 * float(np.mean(hits))) if hits else None, "nhit": len(hits),
                  "upside": mean([x["upside"] for x in xs]),
                  "up_share": 100 * float(np.mean([x["kind"] == "상향" for x in xs])),
                  "down_share": 100 * float(np.mean([x["kind"] == "하향" for x in xs]))}
    return out


def spearman(a, b):
    ra = np.argsort(np.argsort(a))
    rb = np.argsort(np.argsort(b))
    return float(np.corrcoef(ra, rb)[0, 1])


def persistence(A, B, metric, ncol):
    common = [b for b in A if b in B and A[b][ncol] >= MIN_N and B[b][ncol] >= MIN_N
              and A[b][metric] is not None and B[b][metric] is not None]
    if len(common) < 5:
        return {"brokers": len(common), "note": "증권사가 5곳 미만이라 계산하지 않았어요"}
    a = [A[b][metric] for b in common]
    bb = [B[b][metric] for b in common]
    rho = spearman(a, bb)
    rng = random.Random(1)
    perm = [spearman(a, rng.sample(bb, len(bb))) for _ in range(10000)]
    p = float(np.mean([x >= rho for x in perm]))
    order = sorted(common, key=lambda x: -A[x][metric])
    half = len(order) // 2
    top, bot = order[:half], order[-half:]
    return {"brokers": len(common), "rho": round(rho, 2), "p_one_sided": round(p, 3),
            "top_in_A": top, "B_top_mean": round(float(np.mean([B[x][metric] for x in top])), 2),
            "B_bottom_mean": round(float(np.mean([B[x][metric] for x in bot])), 2),
            "pairs": {x: [round(A[x][metric], 2), round(B[x][metric], 2)] for x in order}}


def main():
    reports = load_reports()
    first = min(r["d"] for r in reports)
    today = datetime.now().strftime("%Y%m%d")
    start = (datetime.strptime(first, "%Y%m%d") - timedelta(days=10)).strftime("%Y%m%d")
    codes = sorted({r["code"] for r in reports})
    print(f"리포트 {len(reports)}건 · 종목 {len(codes)}개 · 증권사 {len({r['b'] for r in reports})}곳 · {first}~")
    kx, px = fetch_prices(codes, start, today)
    attach(reports, kx, px)

    A = broker_table([r for r in reports if r["d"] < SPLIT])
    B = broker_table([r for r in reports if r["d"] >= SPLIT])
    ALL = broker_table(reports)
    pers = {m: persistence(A, B, m, n) for m, n in
            [("ex20", "n20"), ("ex60", "n60"), ("rel20", "nrel"), ("hit120", "nhit")]}

    # '목표가 적중률'이 무엇과 같이 움직이나: 증권사별 적중률 vs 목표가 높이 / vs 시장 대비 성과
    bs = [b for b in ALL if ALL[b]["nhit"] >= MIN_N and ALL[b]["n60"] >= MIN_N]
    rel = {}
    if len(bs) >= 5:
        rel = {"brokers": len(bs),
               "hit_vs_upside": round(spearman([ALL[b]["hit120"] for b in bs], [ALL[b]["upside"] for b in bs]), 2),
               "hit_vs_ex60": round(spearman([ALL[b]["hit120"] for b in bs], [ALL[b]["ex60"] for b in bs]), 2)}
    # 리포트 단위: 목표가 높이별 적중률
    buckets = [(0, 15), (15, 30), (30, 50), (50, 1e9)]
    hit_by_up = {}
    for lo, hi in buckets:
        xs = [r for r in reports if r["hit120"] is not None and lo <= r["upside"] < hi]
        if xs:
            hit_by_up[f"{lo}~{'' if hi > 1e8 else hi}%"] = {
                "n": len(xs), "hit": round(100 * float(np.mean([x["hit120"] for x in xs]))),
                "ex60": round(mean([x["ex60"] for x in xs]) or 0, 2)}
    overall = {"n": len(reports),
               "ex20": round(mean([r["ex20"] for r in reports]), 2),
               "ex60": round(mean([r["ex60"] for r in reports]), 2),
               "hit120": round(100 * float(np.mean([r["hit120"] for r in reports if r["hit120"] is not None])))}

    def rnd(t):
        return {b: {k: (round(v, 2) if isinstance(v, float) else v) for k, v in x.items()} for b, x in t.items()}

    out = {"period": [first, today], "split": SPLIT, "overall": overall, "persistence": pers,
           "hit_relation": rel, "hit_by_upside": hit_by_up,
           "brokers_all": rnd(ALL), "brokers_A": rnd(A), "brokers_B": rnd(B)}
    os.makedirs("study", exist_ok=True)
    json.dump(out, open(OUT_JSON, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    write_md(out)
    print(open(OUT_MD, encoding="utf-8").read())


def write_md(o):
    f = lambda v, s="": "-" if v is None else f"{v:+.2f}{s}" if isinstance(v, float) else str(v)
    L = ["# 증권사 성적은 꾸준할까", "",
         f"기간 {o['period'][0]}~{o['period'][1]}, 앞/뒤 기간 나눔 {o['split']} · 전체 리포트 {o['overall']['n']}건",
         f"전체 평균: 20일 코스피 대비 {o['overall']['ex20']:+.2f}%p · 60일 {o['overall']['ex60']:+.2f}%p · 60일 목표가 적중 {o['overall']['hit120']}%", "",
         "## 꾸준함 (앞 기간 순위 ↔ 뒤 기간 순위)", "",
         "| 지표 | 증권사 수 | 순위상관 | 우연일 확률 | 뒤 기간: 앞 상위 절반 | 뒤 기간: 앞 하위 절반 |", "|---|---|---|---|---|---|"]
    names = {"ex20": "20일 코스피 대비", "ex60": "60일 코스피 대비", "rel20": "같은 종목 동료 대비(20일)", "hit120": "목표가 적중률(60일)"}
    for m, v in o["persistence"].items():
        if "rho" not in v:
            L.append(f"| {names[m]} | {v['brokers']} | - | - | - | - |")
            continue
        L.append(f"| {names[m]} | {v['brokers']} | {v['rho']:+.2f} | {v['p_one_sided']:.2f} | {v['B_top_mean']:+.2f} | {v['B_bottom_mean']:+.2f} |")
    r = o["hit_relation"]
    if r:
        L += ["", f"증권사별 목표가 적중률과의 순위상관 ({r['brokers']}곳): 목표가 높이 {r['hit_vs_upside']:+.2f} · 60일 코스피 대비 성과 {r['hit_vs_ex60']:+.2f}"]
    L += ["", "목표가 높이별 60일 적중률: " + ", ".join(f"{k} {v['hit']}% ({v['n']}건, 60일 {v['ex60']:+.2f}%p)" for k, v in o["hit_by_upside"].items()),
          "", "## 증권사별 (전체 기간)", "",
          "| 증권사 | 리포트 | 20일 대비 | 60일 대비 | 동료 대비 | 적중률 | 목표가 높이 | 상향 비중 | 하향 비중 |", "|---|---|---|---|---|---|---|---|---|"]
    for b, x in sorted(o["brokers_all"].items(), key=lambda kv: -kv[1]["n"]):
        L.append(f"| {b} | {x['n']} | {f(x['ex20'])} | {f(x['ex60'])} | {f(x['rel20'])} | "
                 f"{'-' if x['hit120'] is None else round(x['hit120'])}% | {f(x['upside'])} | {round(x['up_share'])}% | {round(x['down_share'])}% |")
    open(OUT_MD, "w", encoding="utf-8").write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
