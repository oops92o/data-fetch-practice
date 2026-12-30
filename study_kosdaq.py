"""코스닥: 외국인·연기금 순매수 흐름과 그 뒤 수익률. 화면에만 적어요."""
import time
import numpy as np, pandas as pd, yfinance as yf
from pykrx import stock
def tv(a, b, m):
    for i in range(4):
        try:
            d = stock.get_market_trading_value_by_date(a, b, m, detail=True)
            if len(d): return d
        except Exception as e: print("다시", m, a, type(e).__name__)
        time.sleep(4 * (i + 1))
    return pd.DataFrame()
F = {}
for m in ("KOSPI", "KOSDAQ"):
    p = []
    for y in range(2010, 2027):
        p.append(tv(f"{y}0101", f"{y}1231", m)); time.sleep(1.2)
    F[m] = pd.concat(p).sort_index() / 1e8
    print(m, F[m].shape, F[m].index.min(), F[m].index.max(), list(F[m].columns))
P = pd.DataFrame({k: yf.Ticker(t).history(start="2000-01-01").Close.tz_localize(None) for k, t in (("KOSPI", "^KS11"), ("KOSDAQ", "^KQ11"))}).dropna()
P.index = P.index.normalize(); print("지수", P.index[0], P.index[-1], P.iloc[-1].to_dict(), len(P))
fc = [c for c in F["KOSDAQ"].columns if c.startswith("외국인")]; pc = "연기금"
if pc not in F["KOSDAQ"]: pc = [c for c in F["KOSDAQ"].columns if "연기금" in c][0]
G = {m: pd.DataFrame({"f": f[[c for c in f.columns if c.startswith("외국인")]].sum(axis=1), "p": f[pc], "i": f["개인"]}) for m, f in F.items()}
print("\n== 최근 순매수(억)")
for m, g in G.items():
    print(m, {n: g.tail(n).sum().round().to_dict() for n in (5, 10, 20, 60, 120)}, "올해", g.loc["2026"].sum().round().to_dict())
    print("  월별 외국인", g.f.loc["2026"].resample("ME").sum().round().astype(int).tolist(), "\n  월별 연기금", g.p.loc["2026"].resample("ME").sum().round().astype(int).tolist())
print(G["KOSDAQ"].tail(22).round().astype(int).to_string())
R = P.KOSDAQ / P.KOSPI
print("\n== 가격"); q = P.KOSDAQ
print("코스닥 20/60/120/250일 %", [round((q.iloc[-1] / q.iloc[-1 - n] - 1) * 100, 1) for n in (5, 20, 60, 120, 250)], "코스피", [round((P.KOSPI.iloc[-1] / P.KOSPI.iloc[-1 - n] - 1) * 100, 1) for n in (5, 20, 60, 120, 250)])
print("1년 고점 대비", round((q.iloc[-1] / q.tail(250).max() - 1) * 100, 1), "고점일", q.tail(250).idxmax(), "MA60", round(q.tail(60).mean(), 1), "MA200", round(q.tail(200).mean(), 1), "코스닥/코스피 비율 하위 %", round((R < R.iloc[-1]).mean() * 100, 1))
r = P.pct_change()
print("최근 1년 최악의 날", r.KOSDAQ.tail(250).nsmallest(4).mul(100).round(1).to_dict(), "변동성 연%", (r.tail(250).std() * 252 ** .5 * 100).round(1).to_dict(), "상관(1년)", round(r.tail(250).corr().iloc[0, 1], 2))
for s in ("2001", "2005", "2010", "2015", "2020"):
    x = P.loc[s:]; y = (x.index[-1] - x.index[0]).days / 365.25
    print(s, "~ 연수익률 %", ((x.iloc[-1] / x.iloc[0]) ** (1 / y) - 1).mul(100).round(1).to_dict(), "최대 하락", (x / x.cummax() - 1).min().mul(100).round(1).to_dict())
A = P.resample("YE").last().pct_change().dropna(); print("해마다 코스닥이 코스피를 이긴 해", int((A.KOSDAQ > A.KOSPI).sum()), "/", len(A)); print(A.mul(100).round(1).to_string())
print("\n== 신호 시험 (다음 20·60일, 코스닥 / 코스피 대비)")
g = G["KOSDAQ"].copy(); g.index = pd.to_datetime(g.index); k = G["KOSPI"].copy(); k.index = pd.to_datetime(k.index)
d = g.join(P, how="inner").join(k.add_suffix("_k"), how="inner")
for n in (20, 60):
    d[f"r{n}"] = d.KOSDAQ.shift(-n) / d.KOSDAQ - 1; d[f"x{n}"] = d[f"r{n}"] - (d.KOSPI.shift(-n) / d.KOSPI - 1)
for w in (5, 20):
    a = d[["f", "p", "f_k"]].rolling(w).sum()
    C = {"아무 날": a.f.notna(), "외국인 순매수": a.f > 0, "연기금 순매수": a.p > 0, "둘 다 순매수": (a.f > 0) & (a.p > 0), "둘 다 순매도": (a.f < 0) & (a.p < 0),
         "코스닥 외국인 매수+코스피 매도": (a.f > 0) & (a.f_k < 0), "둘 다 매수+코스피 외국인 매도": (a.f > 0) & (a.p > 0) & (a.f_k < 0)}
    print(f"-- 최근 {w}일 합계 기준")
    for nm, c in C.items():
        z = d[c]; e = (c & ~c.shift(1, fill_value=False)).sum()
        print(f"{nm} | 날 {c.sum()} (묶음 {e}) | 20일 {z.r20.mean()*100:+.1f}% 오른 비율 {(z.r20.dropna()>0).mean()*100:.0f}% 코스피 대비 {z.x20.mean()*100:+.1f}%p | 60일 {z.r60.mean()*100:+.1f}% {(z.r60.dropna()>0).mean()*100:.0f}% 대비 {z.x60.mean()*100:+.1f}%p | 지금 {bool(c.iloc[-1])}")
J = P.resample("ME").last().pct_change(); j = J[J.index.month == 1]
print("\n== 1월 코스닥", "평균", round(j.KOSDAQ.mean() * 100, 1), "오른 해", int((j.KOSDAQ > 0).sum()), "/", len(j), "코스피 이긴 해", int((j.KOSDAQ > j.KOSPI).sum()), "다른 달 평균", round(J[J.index.month != 1].KOSDAQ.mean() * 100, 1), "다른 달 이긴 비율", round((J[J.index.month != 1].KOSDAQ > J[J.index.month != 1].KOSPI).mean() * 100))
