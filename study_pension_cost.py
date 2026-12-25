"""연기금 추정 평단 연구 (study_pension_cost_fetch.py 가 받은 pension_blocks.json.gz 로 계산만 해요)"""
import gzip, json, math, statistics as S
B = json.load(gzip.open("pension_blocks.json.gz", "rt", encoding="utf-8")); N = len(B)
names = {}
C, IX = {}, {}          # 종가(원), 보정 누적지수
prev = {}
base_ok = base_n = 0
Q, A, REAL = {}, {}, {}
hist = []               # 블록마다 {종목: (평단대비, 보유평가액, 20일순매수, 평단)}
nets = []
for b in B:
    px = b["p"]; nets.append({t: f[1] - f[3] for t, f in b["f"].items()})
    for t, (nm, c, r, v) in px.items():
        names[t] = nm
        if t in prev:
            k = c / prev[t] / (1 + r / 100) if r > -99 else 1
            base_n += 1; base_ok += abs(k - 1) < .004
            if abs(k - 1) > .03 and t in Q:            # 분할·병합: 주식 수를 맞춰요
                Q[t] /= k
            IX[t] = IX[t] * (1 + r / 100)
        else:
            IX[t] = 1.0
        prev[t] = c
    for t, (bq, ba, sq, sa) in b["f"].items():
        # fastjusik 과 같은 방식: 산 수량·금액을 모두 더한 뒤, 판 수량만큼 평단 그대로 줄여요
        q, a = Q.get(t, 0) + bq, A.get(t, 0) + ba
        if q > 0:
            s = min(q, sq); a *= (q - s) / q; q -= s
        Q[t], A[t] = q, a
    h = {}
    n4 = {}
    for x in nets[-4:]:
        for t, v in x.items(): n4[t] = n4.get(t, 0) + v
    for t, q in Q.items():
        if q > 0 and A[t] > 0 and t in px:
            h[t] = (px[t][1] * q / A[t] - 1, px[t][1] * q / 1e8, n4.get(t, 0) / 1e8, A[t] / q)
    hist.append((h, dict(IX)))
print("전일가 이어짐", round(base_ok / base_n * 100, 1), "%")
SHOT = {"삼성전자": 151236, "SK하이닉스": 1094350, "LG에너지솔루션": 386897, "셀트리온": 195292, "삼성생명": 248696, "SK스퀘어": 636670, "LG씨엔에스": 74370, "삼성SDI": 484698, "고려아연": 1156312, "두산에너빌리티": 65783, "LG화학": 266576, "한국전력": 27730, "GS": 87142, "SK텔레콤": 83351}
code = {v: k for k, v in names.items()}; last = hist[-1][0]
for nm, v in SHOT.items():
    x = last.get(code[nm]); print(f"  {nm}: fastjusik {v:,} / 계산 {x[3]:,.0f} ({x[3]/v*100-100:+.1f}%) 평단대비 {x[0]*100:+.1f}%" if x else nm)
def tot(h): e = sum(x[1] for x in h.values()); a = sum(x[1] / (1 + x[0]) for x in h.values()); return e, a, e / a - 1
e, a, r = tot(last); print(f"전체 평가 {e/1e4:.1f}조 원가 {a/1e4:.1f}조 {r*100:+.1f}%")
T = [(tot(h)[2], B[i]["z"], tot(h)[1] / 1e4) for i, (h, _) in enumerate(hist)]; print("최고", max(T), "최저", min(T[5:]))
i = T.index(max(T)); print("최고점 뒤 순매수(조):", [(B[j]["z"], round(sum(nets[j].values()) / 1e12, 2)) for j in range(i - 6, i + 8)], "이후 누적", round(sum(sum(x.values()) for x in nets[i + 1:]) / 1e12, 1))
t = code["삼성전기"]; print("삼성전기", last.get(t))
TOPN = 400
def study(H, lo, hi):
    G = {}; D = {}
    for i in range(lo, min(hi, N - H)):
        h, ix = hist[i]; fx = hist[i + H][1]
        U = sorted(h, key=lambda t: -h[t][1])[:TOPN]; U = [t for t in U if t in fx and t in ix and B[i + H]["p"].get(t)]
        r = {t: (fx[t] / ix[t] - 1) * 100 for t in U}; m = S.median(r.values())
        g = {"물타는 중(아래+매수)": [t for t in U if h[t][0] < 0 and h[t][2] > 0], "  그중 -10%↓": [t for t in U if h[t][0] < -.1 and h[t][2] > 0], "아래+매도": [t for t in U if h[t][0] < 0 and h[t][2] < 0],
             "위+매수": [t for t in U if h[t][0] >= 0 and h[t][2] > 0], "위+매도": [t for t in U if h[t][0] >= 0 and h[t][2] < 0], "평단근처±5%": [t for t in U if abs(h[t][0]) <= .05], "  근처+매수": [t for t in U if abs(h[t][0]) <= .05 and h[t][2] > 0],
             "보유상위30": U[:30], "위 +30%↑": [t for t in U if h[t][0] > .3]}
        for k, q in g.items():
            if q:
                G.setdefault(k, []).extend(r[t] - m for t in q); D.setdefault(k, []).append(S.median(r[t] - m for t in q))
    for k, v in G.items():
        print(f"    {k:14s} n={len(v):6d} 중간보다 나음 {sum(z>0 for z in v)/len(v)*100:3.0f}% 중앙 {S.median(v):+5.1f} 평균 {S.mean(v):+5.1f} | 시점중 좋았던 비율 {sum(z>0 for z in D[k])/len(D[k])*100:3.0f}% ({len(D[k])}번)")
for H, nm in ((4, "20일 뒤"), (12, "60일 뒤")):
    for lo, hi, l in ((48, N, "2025-01~"), (48, 97, " 전반 2025"), (97, N, " 후반 2026")):
        print(nm, l); study(H, lo, hi)
