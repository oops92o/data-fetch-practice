"""
연기금 추정 평단: 2024년 1월부터 연기금 등이 산 물량의 평균 단가를 종목마다 이어서 계산해요.

진짜 평단은 알 수 없어요(2024년 전에 산 물량과 거래별 내역이 공개되지 않아요). 계산 방식에 따라 꽤 달라져서
두 방식으로 구한 값을 범위로 보여 줘요.
  상계: 그 기간에 산 것과 판 것을 빼서, 더 산 만큼만 평단에 반영
  총액: 산 것을 모두 평단에 넣은 뒤, 판 수량만큼 평단은 그대로 두고 수량만 줄임
연구(2026-12-25, study_pension_cost.py): 평단 근처·물타기 종목이 그 뒤 더 낫지는 않았어요. 신호가 아니라 참고용이에요.

상태 파일 pension_cost.json: {"date": 마지막 반영일, "s": {종목: [상계 수량, 상계 금액, 총액 수량, 총액 금액, 종가]}}
매일 lookup.json 의 날짜까지, 아직 반영 안 한 기간만 KRX 에서 2번 요청해 더해요. 같은 날 다시 돌려도 두 번 더하지 않아요.
처음 만들기: python fetch_pension_cost.py --seed pension_blocks.json.gz  (study-pension-cost 브랜치의 자료)
"""

import gzip
import json
import sys
from datetime import datetime, timedelta

from fetch_lookup import load, save

PATH = "pension_cost.json"


def apply(state, day, flows, prices):
    """flows {종목: [매수수량, 매수금액, 매도수량, 매도금액]}, prices {종목: (종가, 기간 등락률%)} 한 기간을 더해요."""
    s = state["s"]
    for t, r in s.items():
        if t not in prices:
            continue
        close, chg = prices[t]
        if r[4] and chg > -99:
            k = close / r[4] / (1 + chg / 100)      # 등락률은 보정된 값이라, 어긋난 만큼이 액면분할·병합 비율이에요
            if abs(k - 1) > 0.03:
                r[0] /= k
                r[2] /= k
        r[4] = close
    for t, (bq, ba, sq, sa) in flows.items():
        r = s.setdefault(t, [0, 0, 0, 0, prices.get(t, (0, 0))[0]])
        nq, na = bq - sq, ba - sa
        if nq > 0 and na > 0:
            r[0] += nq
            r[1] += na
        elif nq < 0 and r[0] > 0:
            left = max(0, r[0] + nq)
            r[1] *= left / r[0]
            r[0] = left
        q, a = r[2] + bq, r[3] + ba
        left = max(0, q - sq)
        r[2], r[3] = left, (a * left / q if q > 0 else 0)
    state["date"] = day


def pack(state):
    state["s"] = {t: [round(x) for x in r] for t, r in state["s"].items() if r[0] > 0.5 or r[2] > 0.5}
    return state


def fetch(start, end):
    from pykrx import stock
    f = stock.get_market_net_purchases_of_equities(start, end, "ALL", "연기금")
    p = stock.get_market_price_change_by_ticker(start, end, market="ALL")
    if len(f) < 200 or len(p) < 1500:
        raise RuntimeError(f"자료가 모자라요 (연기금 {len(f)}종목, 시세 {len(p)}종목)")
    flows = {t: [int(r["매수거래량"]), int(r["매수거래대금"]), int(r["매도거래량"]), int(r["매도거래대금"])] for t, r in f.iterrows()}
    prices = {t: (int(r["종가"]), float(r["등락률"])) for t, r in p.iterrows() if r["종가"] > 0}
    return flows, prices


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--seed":
        state = {"date": "", "s": {}}
        until = sys.argv[3] if len(sys.argv) > 3 else "99999999"
        for b in json.load(gzip.open(sys.argv[2], "rt", encoding="utf-8")):
            if b["z"] <= until:
                apply(state, b["z"], b["f"], {t: (v[1], v[2]) for t, v in b["p"].items()})
    else:
        state = load(PATH)
        if not state:
            raise RuntimeError(f"{PATH} 이 없어요. --seed 로 먼저 만들어 주세요.")
        day = load("lookup.json", {}).get("date", "")
        if day <= state["date"]:
            print(f"이미 {state['date']}까지 반영했어요")
            return
        start = (datetime.strptime(state["date"], "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")
        apply(state, day, *fetch(start, day))
    save(PATH, pack(state))
    print(f"저장 완료: {state['date']} / {len(state['s'])}종목")


if __name__ == "__main__":
    main()
