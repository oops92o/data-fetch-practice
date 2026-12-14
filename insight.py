"""
오늘의 인사이트 — 풀다 형식(질문 한 문장 · 누가 사고팔았나 · 쪼개 보기 · 판단이 바뀌는 조건)을
우리 데이터로 자동으로 만들어요. 문장은 정해진 틀에 숫자만 넣고(AI 호출 없음), 같은 데이터면 늘 같은 결과예요.

lending_update 맨 끝(수급 자료가 다 들어온 뒤)에 한 번, macro_update 에서 판세 기준선(plan.json)을 낸 뒤
텔레그램 직전에 한 번 더 돌아요. 두 번째가 S1·P·R1 조건까지 채운 최종본이에요. 새 수집·KRX 로그인 없음.
읽는 파일: futures.json(외국인·기관·개인, 순수외인, 만기) · market.json(지수, 쏠림, 시장 폭)
          · themes.json(묶음) · plan.json(판세 기준선, 급등락 통계) · nxt.json(NXT 프로그램)
결과: insight.json

[질문 고르기 — 우선순위]
  1 동시만기 전날·당일        2 지수 ±3% 이상(급등락 다음 날 통계)
  3 외국인 합계↔순수외인 방향 반대   4 순수외인 ±3,000억 이상(번짐)
  5 외국인 현물 같은 방향 3일 이상     6 그 밖: 피벗(P) 위/아래
  강도(strength): 1~4 = strong, 5 = normal, 6 = weak(지수 ±0.7% 이상이거나 종가가 P에서 0.5% 안일 때)
                  그것도 아니면 quiet — 갈림길이 될 숫자가 없는 조용한 날이라 질문을 만들지 않아요.

[판단이 바뀌는 조건 — 나중에 기계로 판정할 수 있게 저장]
  {id, metric, op, value, unit, source, basis:"confirmed", check:"next_trading_day", made_on, if_true}
  metric 은 아래 METRICS 표에 있는 것만 써요. 판정(2단계 conditions.py)은 다음 거래일 '저녁 확정치'로 해요.
자사주 매입은 이번 범위에서 빠져 있어요(별도 단계).
"""
import json
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
BIG_MOVE = 3.0       # 급등락 질문 기준(%)
EX_BIG = 3000        # 순수외인 '번짐' 기준(억)
EX_SPLIT = 300       # 방향 반대 판단 최소 크기(억)
STREAK = 3           # 연속 매매 질문 기준(일)
QUIET_D1 = 0.7       # 이보다 작게 움직였고 다른 신호도 없으면 조용한 날
NEAR_P = 0.5         # 종가가 피벗에서 이 % 안이면 피벗 질문이 의미 있음

# 판정에 쓸 수 있는 지표: 어디서 읽는지(2단계 판정기가 그대로 씀)
METRICS = {
    "spot_foreign": ("futures.json", "days[date].spot_foreign", "억"),
    "spot_foreign_ex": ("futures.json", "days[date].spot_foreign_ex", "억"),
    "fut_foreign": ("futures.json", "days[date].fut_foreign", "억"),
    "kospi_close": ("market.json", "indices[코스피].close", "pt"),
    "kospi_d1": ("futures.json", "days[date].kospi_chg", "%"),
    "krx_arb": ("nxt.json", "days[date].krx.arb", "억"),
}


def load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def eok(v):
    """억 단위 숫자를 '−2조 6,599억'처럼."""
    s = "+" if v > 0 else ("−" if v < 0 else "")
    a = abs(round(v))
    jo, rest = divmod(a, 10000)
    if jo:
        return f"{s}{jo}조" + (f" {rest:,}억" if rest else "")
    return f"{s}{a:,}억"


def pct(v, d=2):
    return ("+" if v > 0 else ("−" if v < 0 else "")) + f"{abs(v):.{d}f}%"


def md(d):
    return f"{int(d[4:6])}/{int(d[6:])}"


def streak(days, key):
    """마지막 날부터 같은 부호가 며칠 이어졌나 (자료 안에서만 셈)."""
    vals = [x.get(key) for x in days if x.get(key) is not None]
    if not vals or vals[-1] == 0:
        return 0, 0
    sgn = 1 if vals[-1] > 0 else -1
    n = 0
    for v in reversed(vals):
        if (v > 0) == (sgn > 0) and v != 0:
            n += 1
        else:
            break
    return sgn, n


def cond(cid, metric, op, value, if_true, base):
    src, path, unit = METRICS[metric]
    return {"id": cid, "metric": metric, "op": op, "value": value, "unit": unit, "source": src, "path": path,
            "basis": "confirmed", "check": "next_trading_day", "made_on": base, "if_true": if_true}


def build(fut, mk, th, plan, nxt):
    days = (fut or {}).get("days") or []
    if not days or not mk:
        return None
    day = days[-1]
    base = day["date"]
    kospi = next((x for x in mk.get("indices", []) if x["name"] == "코스피"), {})
    d1 = day.get("kospi_chg", kospi.get("d1"))
    close = kospi.get("close") if mk.get("date") == base else None
    sf, ex, big = day.get("spot_foreign"), day.get("spot_foreign_ex"), day.get("big") or {}
    pl = (plan or {}).get("plans", [])[-1:] or [{}]
    pl = pl[0] if pl[0].get("base_date") == base else {}
    lv = pl.get("levels") or {}
    bm = (plan or {}).get("big_move") or {}
    exp = (fut or {}).get("expiry") or {}
    nx = next((x for x in ((nxt or {}).get("days") or []) if x["date"] == base), None)
    s_sign, s_n = streak(days, "spot_foreign")

    # ── 질문 후보 (우선순위 순) ──
    cands = []
    if exp.get("mode") in ("tomorrow", "today") and (exp.get("setup") or {}).get("expect"):
        w = "매수" if exp["setup"]["expect"] == "buy" else "매도"
        if exp["mode"] == "tomorrow":
            cands.append(("expiry", "strong", f"내일 동시만기 — 장 마감 무렵 차익 프로그램 {w}가 나올까?",
                          f"기준선: KRX 차익 프로그램 {'+' if w == '매수' else '−'}1,000억 {'이상' if w == '매수' else '이하'}",
                          cond("expiry_arb", "krx_arb", ">" if w == "매수" else "<", 1000 if w == "매수" else -1000,
                               f"만기 청산 {w}가 실제로 나옴", base)))
    if d1 is not None and abs(d1) >= BIG_MOVE and close:
        word = "급등" if d1 > 0 else "급락"
        ref = ""
        if bm.get("date") == base and bm.get("n"):
            since = bm.get("since") or "20100104"
            ref = (f"코스피 종가가 하루 {'+' if d1 > 0 else '−'}{bm.get('thr', BIG_MOVE):.0f}% 이상 {'오른' if d1 > 0 else '내린'} 날 "
                   f"{bm['n']}번({since[:4]}.{since[4:6]}~{md(base)}) 중 다음 날 오른 건 {bm['up1_pct']}%"
                   f"(중앙값 {pct(bm['med1'], 1)}, 평소 {bm.get('base_up_pct', '-')}%)")
        cands.append(("big_move", "strong", f"코스피 {pct(d1)} {word}. 다음 거래일에 되돌림이 나올까?",
                      f"기준선: 코스피 종가 {'<' if d1 > 0 else '>'} {close:,.0f}(오늘 종가)" + (f" · 참고: {ref}" if ref else ""),
                      cond("rebound", "kospi_close", "<" if d1 > 0 else ">", round(close, 2),
                           "되돌림이 나옴" + (" (급등 뒤 하락)" if d1 > 0 else " (급락 뒤 반등)"), base)))
    if sf is not None and ex is not None and abs(sf) >= 1000 and abs(ex) >= EX_SPLIT and (sf > 0) != (ex > 0):
        cands.append(("split", "strong",
                      f"외국인 {eok(sf)}인데 대형 3종목을 빼면 {eok(ex)}. 외국인 매매는 대형주만의 이야기로 끝날까?",
                      "기준선: 순수외인 0",
                      cond("ex_flip", "spot_foreign_ex", ">" if ex < 0 else "<", 0, "대형주 밖 외국인 방향이 바뀜", base)))
    if ex is not None and abs(ex) >= EX_BIG:
        w = "매도" if ex < 0 else "매수"
        cands.append(("spread", "strong",
                      f"외국인 {w}가 대형 반도체 밖으로 번졌다(순수외인 {eok(ex)}). 다음 거래일에도 이어질까?",
                      f"기준선: 순수외인 {'−' if ex < 0 else '+'}1,000억",
                      cond("ex_calm", "spot_foreign_ex", ">" if ex < 0 else "<", -1000 if ex < 0 else 1000,
                           f"{w}가 다시 대형주 안으로 좁혀짐", base)))
    if s_n >= STREAK:
        w = "매도" if s_sign < 0 else "매수"
        cands.append(("streak", "normal", f"외국인 현물 {s_n}일째 {w}. 다음 거래일에 끊길까?",
                      "기준선: 외국인 현물(코스피) 0",
                      cond("streak_break", "spot_foreign", ">" if s_sign < 0 else "<", 0, f"{s_n}일 연속 {w}가 끊김", base)))
    if lv.get("p") and close:
        near = abs(close / lv["p"] - 1) * 100 <= NEAR_P
        st = "weak" if (d1 is not None and abs(d1) >= QUIET_D1) or near else "quiet"
        side = "위" if close >= lv["p"] else "아래"
        cands.append(("pivot", st, f"코스피가 피벗 {lv['p']:,.0f} {'위를 지킬까' if side == '위' else '위로 올라설까'}?",
                      f"기준선: 피벗(P) {lv['p']:,.0f} · 오늘 종가 {close:,.0f}",
                      cond("pivot", "kospi_close", ">", round(lv["p"], 2), "피벗 위에서 마침", base)))

    q = cands[0] if cands and cands[0][1] != "quiet" else None
    question = None
    if q:
        question = {"kind": q[0], "strength": q[1], "text": q[2], "line": q[3], "cond": q[4]["id"]}

    # ── 판단이 바뀌는 조건: 질문 조건 + 나머지 후보 조건 + 판세 S1/R1, 최대 3개 ──
    conds, seen = [], set()
    for c in cands:
        if c[1] == "quiet":
            continue
        if c[4]["metric"] + c[4]["op"] in seen:
            continue
        seen.add(c[4]["metric"] + c[4]["op"])
        conds.append(c[4])
    if lv.get("s1") and lv.get("r1") and close and len(conds) < 3:
        if d1 is not None and d1 < 0:
            conds.append(cond("s1_break", "kospi_close", "<", round(lv["s1"], 2),
                              f"S1 {lv['s1']:,.0f} 아래 — 하락이 이어짐", base))
        else:
            conds.append(cond("r1_break", "kospi_close", ">", round(lv["r1"], 2),
                              f"R1 {lv['r1']:,.0f} 위 — 상승이 이어짐", base))
    conds = conds[:3]

    # ── 누가 사고팔았나 ──
    who = []
    kq = day.get("spot_foreign_kq")
    if sf is not None:
        who.append({"k": "외국인 현물 · 코스피", "v": sf,
                    "note": "KRX 정규장" + (f" · {s_n}일째 {'매도' if s_sign < 0 else '매수'}" if s_n >= 2 else "")})
    if ex is not None and big:
        who.append({"k": "  대형 3종목", "v": round(sum(big.values()), 1),
                    "note": " · ".join(f"{k} {eok(v)}" for k, v in big.items())})
        who.append({"k": "  순수외인", "v": ex, "note": "삼전·삼전우·닉스 뺀 나머지"})
    if kq is not None and sf is not None:
        who.append({"k": "외국인 현물 · 코스닥", "v": kq, "note": "KRX 정규장"})
        who.append({"k": "외국인 현물 · 합산", "v": round(sf + kq, 1), "note": "코스피+코스닥 · KRX 정규장"})
    if nx and nx.get("nxt") and sf is not None:
        who.append({"k": "코스피 NXT 포함 추정", "v": round(sf + nx["nxt"]["all"], 1),
                    "note": f"NXT 프로그램 {eok(nx['nxt']['all'])}(전 투자자)을 외국인 몫으로 본 근사"})
    if day.get("fut_foreign") is not None:
        who.append({"k": "외국인 선물", "v": day["fut_foreign"], "note": day.get("label", "")})
    for k, key in (("기관", "spot_inst"), ("개인", "spot_indiv")):
        if day.get(key) is not None:
            who.append({"k": k, "v": day[key], "note": ""})
    hand = None
    pool = [(k, day.get(key)) for k, key in (("외국인", "spot_foreign"), ("기관", "spot_inst"), ("개인", "spot_indiv"))
            if day.get(key) is not None]
    if pool and d1 is not None and abs(d1) >= 0.3:
        if d1 < 0:
            k, v = max(pool, key=lambda x: x[1])
            if v > 0:
                hand = f"받쳐 준 손: {k} {eok(v)}"
        else:
            k, v = min(pool, key=lambda x: x[1])
            if v < 0:
                hand = f"누른 손: {k} {eok(v)}"

    # ── 쪼개 보기 ──
    split = []
    cc = mk.get("concentration") or {}
    if cc.get("date") == base and cc.get("ex_heavy_d1") is not None:
        same = (cc["ex_heavy_d1"] > 0) == (cc["est_d1"] > 0)
        split.append(f"지수 {pct(cc['est_d1'])} 중 삼전·닉스 몫 {pct(cc['heavy_pp']).replace('%', '%p')}. 두 종목을 빼면 {pct(cc['ex_heavy_d1'])}"
                     + (" → 두 종목만의 움직임이 아니었음" if same and abs(cc["ex_heavy_d1"]) >= 0.5 else
                        (" → 나머지는 반대로 움직임" if not same else " → 나머지는 조용함")))
    br = ((mk.get("breadth") or {}).get("days") or [])[-1:] or [{}]
    br = br[0]
    if br.get("date") == base and br.get("kospi"):
        b = br["kospi"]
        tot = b["up"] + b["down"] + b.get("flat", 0)
        split.append(f"오른 종목 {b['up']} / 내린 종목 {b['down']} (오른 비율 {round(b['up'] / tot * 100)}%)")
    strong, weak = [], []
    if th and th.get("date") == base:
        ts = sorted([t for t in th.get("themes", []) if t.get("d1") is not None], key=lambda t: t["d1"])
        weak = [{"name": t["name"], "d1": t["d1"]} for t in ts[:3]]
        strong = [{"name": t["name"], "d1": t["d1"]} for t in ts[::-1][:3]]

    return {
        "base": base, "made": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "basis": "confirmed",
        "scope": "수급은 따로 적지 않으면 코스피 · KRX 정규장 · 주식(ETF 제외) · NXT 별도",
        "kospi": {"d1": d1, "close": close},
        "question": question,
        "quiet": question is None,
        "who": who, "hand": hand,
        "split": split, "strong": strong, "weak": weak,
        "conditions": conds,
        "formula": "순수외인 = 외국인 현물 − (삼성전자 + 삼성전자우 + SK하이닉스)",
        "settings": {"big_move": BIG_MOVE, "ex_big": EX_BIG, "streak": STREAK, "quiet_d1": QUIET_D1, "near_p": NEAR_P},
        "metrics": {k: {"source": v[0], "path": v[1], "unit": v[2]} for k, v in METRICS.items()},
    }


def main():
    out = build(load("futures.json"), load("market.json"), load("themes.json"), load("plan.json"), load("nxt.json"))
    if not out:
        print("자료가 없어 인사이트를 만들지 않았어요")
        return
    with open("insight.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    q = out["question"]
    print("기준", out["base"], "· 질문:", q["text"] if q else "(조용한 날 — 질문 생략)")
    for c in out["conditions"]:
        print("  조건:", c["metric"], c["op"], c["value"], "→", c["if_true"])


if __name__ == "__main__":
    main()
