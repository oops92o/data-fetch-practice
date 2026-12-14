"""
조건 장부 — 매일 낸 '판단이 바뀌는 조건'을 적어 두고, 다음 거래일 저녁 확정치로 자동 채점해요.
그리고 대시보드의 다른 채점(판세 답, 동시만기, 테마 급등, 종목 급등, 레이더)을 한 표(ledger.json)로 모아요.

macro_update 에서 plan.py → insight.py(최종본) 다음, 텔레그램 직전에 돌아요.
  1) 아직 채점 안 된 조건(made_on < 오늘)을 오늘 자료로 채점 — 숫자가 없으면 '대기'로 두고 다음 실행에서 다시
  2) 오늘 insight.json 의 조건(최종본)을 장부에 새로 적음 — 같은 날 것이 있으면 바꿔 씀(아직 채점 전이라)
  한 번 채점된 줄은 다시 고치지 않아요(기록을 바꿀 수 없게).

지표 값을 읽는 곳 (insight.py 의 METRICS 와 같음):
  spot_foreign · spot_foreign_ex · fut_foreign · kospi_d1 → futures.json days (없으면 hedge_history.json)
  kospi_close → plan.json plans[].base_close (그날 기준선을 낸 종가) → 없으면 market.json
  krx_arb → nxt.json days[].krx.arb
결과: conditions_log.json (장부), ledger.json (규칙별 성적표)
"""
import json
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
LOG = "conditions_log.json"
LEDGER = "ledger.json"
MIN_N = 10          # 이보다 적으면 '아직 믿기 이름'
EXPIRE_DAYS = 10    # 이만큼 지나도 판정할 숫자가 없으면 '판정 불가'

LABEL = {
    "rebound": "급등락 다음 날 되돌림", "ex_calm": "외국인 매도가 대형주 안으로 좁혀짐",
    "ex_flip": "대형주 밖 외국인 방향 전환", "streak_break": "외국인 연속 매매 끊김",
    "pivot": "피벗 위 마감", "s1_break": "S1 아래 마감(하락 이어짐)", "r1_break": "R1 위 마감(상승 이어짐)",
    "expiry_arb": "만기 청산 차익 프로그램",
}


def load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def value_getter(fut, hedge, plan, mk, nxt):
    fd = {d["date"]: d for d in (fut or {}).get("days", [])}
    hd = (hedge or {}).get("days", {}) or {}
    closes = {p["base_date"]: p.get("base_close") for p in (plan or {}).get("plans", []) if p.get("base_date")}
    for p in (plan or {}).get("plans", []):
        r = p.get("result") or {}
        if r.get("date") and r.get("close") is not None:
            closes.setdefault(r["date"], r["close"])
    if mk and mk.get("date"):
        k = next((x for x in mk.get("indices", []) if x["name"] == "코스피"), None)
        if k:
            closes.setdefault(mk["date"], k.get("close"))
    arb = {d["date"]: (d.get("krx") or {}).get("arb") for d in (nxt or {}).get("days", [])}
    trading = sorted(set(fd) | set(hd) | set(closes))

    def get(metric, date):
        if metric in ("spot_foreign", "spot_foreign_ex", "fut_foreign"):
            v = (fd.get(date) or {}).get(metric)
            if v is None and metric != "spot_foreign_ex":
                v = (hd.get(date) or {}).get({"spot_foreign": "spot_foreign", "fut_foreign": "fut_eok"}[metric])
            return v
        if metric == "kospi_d1":
            return (fd.get(date) or {}).get("kospi_chg")
        if metric == "kospi_close":
            return closes.get(date)
        if metric == "krx_arb":
            return arb.get(date)
        return None
    return get, trading


def judge(item, get, trading, today):
    nxt = next((d for d in trading if d > item["made_on"]), None)
    if not nxt:
        return item
    v = get(item["metric"], nxt)
    if v is None:
        age = (datetime.strptime(today, "%Y%m%d") - datetime.strptime(item["made_on"], "%Y%m%d")).days
        if age > EXPIRE_DAYS:
            item.update(result="void", judged_on=today, note="판정할 숫자를 못 찾음")
        return item
    ok = v > item["value"] if item["op"] == ">" else v < item["value"]
    item.update(result="hit" if ok else "miss", actual=v, check_date=nxt, judged_on=today)
    return item


def stat(items):
    g = [x for x in items if x.get("result") in ("hit", "miss")]
    n, h = len(g), sum(x["result"] == "hit" for x in g)
    return {"n": n, "hit": h, "rate": round(h / n * 100) if n else None, "thin": n < MIN_N}


def build_ledger(log, plan, themes, spikes, expiry_log):
    items = log["items"]
    rows = []
    # 1) 조건 장부 — 종류별
    kinds = {}
    for x in items:
        kinds.setdefault(x["id"], []).append(x)
    cond_rows = []
    for k, xs in sorted(kinds.items(), key=lambda kv: -len(kv[1])):
        s = stat(xs)
        if s["n"] or any(x.get("result") is None for x in xs):
            cond_rows.append({"key": k, "label": LABEL.get(k, k), **s,
                              "pending": sum(x.get("result") is None for x in xs)})
    q = stat([x for x in items if x.get("q")])
    rows.append({"group": "판단이 바뀌는 조건", "label": "전체", **stat(items), "detail": cond_rows,
                 "question": q, "note": "다음 거래일 저녁 확정치로 판정"})
    # 2) 판세 '다음 거래일 답'
    sc = (plan or {}).get("score") or {}
    if sc.get("called") is not None:
        rows.append({"group": "판세 다음 거래일 답", "label": "상승·하락으로 답한 날", "n": sc["called"], "hit": sc.get("hit", 0),
                     "rate": sc.get("rate"), "thin": sc["called"] < MIN_N,
                     "note": f"보류 {sc.get('passed', 0)}번 · 비교: 늘 상승 {sc.get('always_up')}% · 오늘 방향 따라가기 {sc.get('follow')}%"})
    # 3) 동시만기
    eg = [x for x in (expiry_log or []) if x.get("result") in ("hit", "miss", "flat")]
    if eg:
        h = sum(x["result"] == "hit" for x in eg)
        rows.append({"group": "동시만기 차익 프로그램", "label": "예상 방향", "n": len(eg), "hit": h,
                     "rate": round(h / len(eg) * 100), "thin": len(eg) < MIN_N, "note": "분기 1번(3·6·9·12월)"})
    # 4) 테마 급등 다음 날 — themes.json 은 그날 결과만 들고 있어서 장부(log['theme_spike'])에 쌓아 둔 걸로 세요
    tl = list((log.get("theme_spike") or {}).values())
    if tl:
        n = len(tl)
        back = sum(x["result"] == "되돌림" for x in tl)
        go = sum(x["result"] == "이어감" for x in tl)
        rows.append({"group": "테마 급등 다음 날", "label": "되돌리지 않음(이어감+지킴)", "n": n, "hit": n - back,
                     "rate": round((n - back) / n * 100), "thin": n < MIN_N,
                     "note": f"이어감 {go} · 되돌림 {back} · 코스피 대비 ±1.5%p 기준 · 12/14부터 장부에 쌓음"})
    # 5) 종목 급등 다음 날 — 맞고 틀림이 아니라 기준값(따라 사면 어땠나)
    ss = ((spikes or {}).get("stats") or {}).get("all") or {}
    if ss.get("n"):
        rows.append({"group": "종목 급등 다음 날", "label": "+10%·300억 급등 종목", "n": ss["n"], "hit": None, "rate": None,
                     "thin": ss["n"] < MIN_N, "baseline": True,
                     "note": f"다음 날 평균 {ss['avg']:+.2f}% · 이어감 {ss['cont_pct']}% · 되돌림 {ss['back_pct']}%"})
    # 6) 레이더
    rs = ((themes or {}).get("rs") or {}).get("score") or {}
    if rs.get("n"):
        rows.append({"group": "상대강도 레이더", "label": "20일 뒤 코스피보다 나음", "n": rs["n"], "hit": rs.get("beat", 0),
                     "rate": rs.get("rate"), "thin": rs["n"] < MIN_N, "note": f"평균 {rs.get('avg_rel')}%p"})
    else:
        rows.append({"group": "상대강도 레이더", "label": "20일 뒤 코스피보다 나음", "n": 0, "hit": 0, "rate": None,
                     "thin": True, "note": "첫 추적이 아직 20거래일을 채우지 않았어요"})
    return rows


def main():
    today_kst = datetime.now(KST).strftime("%Y%m%d")
    fut, hedge, plan = load("futures.json"), load("hedge_history.json"), load("plan.json")
    mk, nxt, ins = load("market.json"), load("nxt.json"), load("insight.json")
    log = load(LOG) or {"items": []}
    get, trading = value_getter(fut, hedge, plan, mk, nxt)
    today = max(trading) if trading else today_kst

    # 1) 채점
    newly = []
    for it in log["items"]:
        if it.get("result") is None and it["made_on"] < today:
            before = it.get("result")
            judge(it, get, trading, today)
            if it.get("result") and before is None:
                newly.append(it)

    # 2) 오늘 조건 적기 (같은 날 미채점 줄은 최종본으로 바꿔 씀)
    if ins and ins.get("conditions"):
        made = ins["base"]
        qid = (ins.get("question") or {}).get("cond")
        log["items"] = [x for x in log["items"] if not (x["made_on"] == made and x.get("result") is None)]
        have = {(x["made_on"], x["id"]) for x in log["items"]}
        for c in ins["conditions"]:
            if (made, c["id"]) in have:
                continue
            log["items"].append({**c, "q": c["id"] == qid, "qkind": (ins.get("question") or {}).get("kind"),
                                 "result": None})

    # 테마 급등 다음 날 결과 쌓기 (themes.json 은 그날 것만 들고 있음)
    tsp = log.setdefault("theme_spike", {})
    for r in (((load("themes.json") or {}).get("spike") or {}).get("results") or []):
        if r.get("result"):
            tsp.setdefault(f"{r['date']}|{r['theme']}", {"date": r["date"], "theme": r["theme"], "r1": r.get("r1"),
                                                         "next_rel": r.get("next_rel"), "result": r["result"],
                                                         "disc": bool(r.get("disc"))})

    log["items"].sort(key=lambda x: (x["made_on"], x["id"]))
    log["updated"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    # 최근 채점(가장 최근에 판정된 날의 조건들) — 화면·텔레그램의 '어제 조건 복기'
    judged = [x for x in log["items"] if x.get("result") in ("hit", "miss")]
    last_made = max((x["made_on"] for x in judged), default=None)
    log["last"] = {"made_on": last_made, "check_date": next((x.get("check_date") for x in judged if x["made_on"] == last_made), None),
                   "items": [{"id": x["id"], "label": x["if_true"], "result": x["result"], "actual": x.get("actual"),
                              "value": x["value"], "metric": x["metric"], "op": x["op"], "q": x.get("q")}
                             for x in judged if x["made_on"] == last_made]} if last_made else None
    allg = stat(log["items"])
    log["total"] = allg
    with open(LOG, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=1)

    ledger = {"updated": log["updated"], "min_n": MIN_N,
              "rows": build_ledger(log, plan, load("themes.json"), load("spikes.json"), load("expiry_log.json", []))}
    with open(LEDGER, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=1)
    print(f"조건 장부: 새로 채점 {len(newly)}건 · 누적 {allg['hit']}/{allg['n']} · 대기 "
          f"{sum(x.get('result') is None for x in log['items'])}건")
    for x in newly:
        print(f"  {x['made_on']} {x['id']}: {x['metric']} {x['op']} {x['value']} → 실제 {x.get('actual')} {x['result']}")


if __name__ == "__main__":
    main()
