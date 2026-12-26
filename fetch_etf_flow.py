"""
테마 ETF 자금 흐름: 10개 테마의 국내 주식형 ETF에 돈이 얼마나 들어오고 나갔는지 주 단위로 모아요.

자금 유입 = (이번 주 마지막 날 상장좌수 − 지난주 마지막 날 상장좌수) × 순자산가치(NAV)
이번 주는 매일 새로 계산해 덮어써요. 한 번 실행에 KRX 요청은 2~3번이에요(처음 만들 때만 150여 번).

시험(2026-12-27, study-etf-flow 브랜치): 주가가 오른 뒤에 돈이 몰리는 관계(순위상관 0.31)가,
돈이 들어온 뒤 주가가 오르는 관계(4주 뒤 0.05)보다 훨씬 뚜렷했어요. 그래서 매수 신호가 아니라 과열 확인용이에요.

etf_flow.json: {"date", "themes": [...], "n": [ETF 수], "w": [{"d": 주 마지막 거래일, "f": [유입 억], "r": [수익률 %], "a": [순자산 억]}]}
"""
import re
import time
from datetime import datetime

from fetch_lookup import last_closed_day, load, save

PATH = "etf_flow.json"
START = "20240102"
THEMES = {
    "반도체": "반도체", "2차전지": "2차전지|배터리", "전력기기": "전력", "로봇": "로봇", "조선": "조선",
    "바이오": "바이오|헬스케어", "원자력": "원자력|원전", "방산": "방산|방위", "화장품": "화장품|뷰티",
    "배당·금융": "고배당|은행|증권|금융",
}
# 해외·채권·레버리지처럼 국내 테마 주식과 다르게 움직이는 ETF는 빼요
SKIP = re.compile("미국|글로벌|차이나|중국|일본|나스닥|S&P|필라델피아|레버리지|인버스|2X|채|혼합|커버드|선물|합성|유럽|인도|아시아|테슬라|엔비디아|CD|KOFR|단일종목")
SPLIT = 0.45             # 한 주에 45% 넘게 바뀌면 분할·병합으로 보고 그 ETF의 그 주는 빼요


def week_of(d):
    return datetime.strptime(d, "%Y%m%d").isocalendar()[:2]


def week_ends(days):
    """거래일 목록에서 주마다 마지막 날만 골라요."""
    last = {}
    for d in sorted(days):
        last[week_of(d)] = d
    return sorted(last.values())


def snapshot(day):
    """{코드: (이름, 상장좌수, NAV)}"""
    from pykrx.website.krx.etx import core
    cls = next(getattr(core, n) for n in dir(core) if "전종목시세" in n and "ETF" in n)
    for i in range(3):
        try:
            df = cls().fetch(day)
            if len(df) > 100:
                break
        except Exception as e:
            print("  다시 시도:", day, type(e).__name__)
        time.sleep(5 * (i + 1))
    else:
        raise RuntimeError(f"ETF 시세를 받지 못했어요: {day}")
    num = lambda v: float(str(v).replace(",", "").replace("-", "") or 0)
    time.sleep(0.8)
    return {c: (n, num(s), num(v)) for c, n, s, v in zip(df["ISU_SRT_CD"], df["ISU_ABBRV"], df["LIST_SHRS"], df["NAV"])}


def compute(prev, cur, day):
    f, r, a, cnt = [], [], [], []
    for pat in THEMES.values():
        flow = ret = base = 0.0
        n = 0
        for c, (name, sh, nav) in cur.items():
            if c not in prev or SKIP.search(name) or not re.search(pat, name):
                continue
            _, sh0, nav0 = prev[c]
            if not (sh and nav and sh0 and nav0) or abs(nav / nav0 - 1) > SPLIT:
                continue
            flow += (sh - sh0) * nav
            ret += (nav / nav0 - 1) * sh0 * nav0
            base += sh0 * nav0
            n += 1
        f.append(round(flow / 1e8))
        r.append(round(ret / base * 100, 2) if base else 0)
        a.append(round(base / 1e8))
        cnt.append(n)
    return {"d": day, "f": f, "r": r, "a": a}, cnt


def main():
    from pykrx import stock
    names = list(THEMES)
    state = load(PATH)
    if not state or state.get("themes") != names:      # 처음이거나 테마를 바꿨으면 처음부터 다시 모아요
        state = {"themes": names, "w": []}
    weeks = state["w"]
    end = last_closed_day()
    end = end if isinstance(end, str) else end.strftime("%Y%m%d")
    days = [d.strftime("%Y%m%d") for d in stock.get_index_ohlcv_by_date(weeks[-1]["d"] if weeks else START, end, "1001").index]
    if len(weeks) >= 2:
        # 마지막 기록 주는 진행 중이었을 수 있어서, 그 앞 주 끝부터 다시 계산해요
        ends = [weeks[-2]["d"]] + week_ends(days)
        weeks = weeks[:-1]
        if days and max(days) == state.get("date"):
            print("새 거래일이 없어요:", state["date"])
            return
    else:
        ends, weeks = week_ends(days), []
    prev = snapshot(ends[0])
    cnt = state.get("n")
    for d in ends[1:]:
        cur = snapshot(d)
        row, cnt = compute(prev, cur, d)
        weeks.append(row)
        prev = cur
    state.update(date=ends[-1], n=cnt, w=weeks)
    save(PATH, state)
    print("저장:", ends[-1], len(weeks), "주")
    for i, t in enumerate(names):
        print(f"  {t}: ETF {cnt[i]}개, 이번 주 {weeks[-1]['f'][i]:,}억, 4주 {sum(w['f'][i] for w in weeks[-4:]):,}억")


if __name__ == "__main__":
    main()
