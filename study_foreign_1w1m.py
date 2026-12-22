"""
외국인 순매수 '1주 상위'와 '1달 상위'에 함께 나오는 종목은 그 뒤에 더 나았을까? (2026-12-22 첫 시험)

자료: candles-data 브랜치 (인터넷 없이 계산만 해요)
  git clone --depth 1 -b candles-data https://github.com/oops92o/data-fetch-practice /tmp/cd
  python study_foreign_1w1m.py /tmp/cd            # 자료 전체 (최근 250거래일)
  python study_foreign_1w1m.py /tmp/cd 20261222   # 이 날 이후에 뽑은 것만 = 첫 시험에 없던 새 자료

방법: 5거래일마다, 그날까지 20일 거래대금 상위 400종목에서 외국인 순매수 상위 30개를 1주·1달로 뽑고
      5일·20일 뒤 수익률을 400종목의 중간값과 견줘요. 50%면 동전 던지기예요.

첫 시험 결과 (20251212~20261221, 금액 기준, 20일 뒤 중간보다 나았던 비율):
  둘 다 상위 49 / 1달만 53 / 그중 1주 순매도 53 / 1주만 55 / 1달 많이 판 종목 52  → 예측력 없음
  거래대금 대비 기준: 57 / 56 / 55 / 52 / 60  → 많이 산 쪽과 많이 판 쪽이 비슷
한계: 1년치이고 보유 기간이 겹쳐요. 지금 상장된 종목만 있어요.
"""

import glob
import json
import os
import statistics as S
import sys

TOP, UNIVERSE, STEP = 30, 400, 5


def cum(a):
    o = [0]
    for v in a:
        o.append(o[-1] + v)
    return o


def main():
    root, after = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 0
    X = {}
    for p in glob.glob(f"{root}/c/*.json"):
        with open(p, encoding="utf-8") as fh:
            X[os.path.basename(p)[:-5]] = json.load(fh)
    D = max((x["d"] for x in X.values()), key=lambda d: (len(d), d[-1]))
    X = {t: x for t, x in X.items() if x["d"] == D}
    n = len(D)
    print(f"{len(X)}종목 {D[0]}~{D[-1]} {n}거래일, {after or D[0]} 이후에 뽑은 것만")
    F = {t: cum(x["f"]) for t, x in X.items()}
    A = {t: cum([c * v / 1e8 for c, v in zip(x["c"], x["v"])]) for t, x in X.items()}

    for norm in (False, True):
        for hold in (5, 20):
            G, days = {}, 0
            for i in range(20, n - hold, STEP):
                if D[i] < after:
                    continue
                days += 1
                U = sorted(X, key=lambda t: -(A[t][i + 1] - A[t][i - 19]))[:UNIVERSE]

                def net(t, k):
                    v = F[t][i + 1] - F[t][i + 1 - k]
                    return v / ((A[t][i + 1] - A[t][i + 1 - k]) or 1e9) if norm else v
                w, m = {t: net(t, 5) for t in U}, {t: net(t, 20) for t in U}
                W = set(sorted(U, key=lambda t: -w[t])[:TOP])
                M = set(sorted(U, key=lambda t: -m[t])[:TOP])
                r = {t: (X[t]["c"][i + hold] / X[t]["c"][i] - 1) * 100 for t in U}
                mid = S.median(r.values())
                for k, q in (("둘 다 상위", W & M), ("1달만 상위", M - W),
                             ("  그중 1주 순매도", {t for t in M if w[t] < 0}), ("1주만 상위", W - M),
                             ("1달 많이 판 종목", set(sorted(U, key=lambda t: m[t])[:TOP]))):
                    G.setdefault(k, []).extend(r[t] - mid for t in q)
            print(f"\n[{'거래대금 대비' if norm else '금액'} · {hold}일 뒤 · {days}번]")
            for k, q in G.items():
                if q:
                    print(f"  {k}: {len(q)}건, 중간보다 나은 비율 {sum(z > 0 for z in q) / len(q) * 100:.0f}%, 차이의 중앙값 {S.median(q):+.1f}%p")


if __name__ == "__main__":
    main()
