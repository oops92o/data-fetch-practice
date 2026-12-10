"""
동시만기 체크 — 분기 선물·옵션 동시만기(3·6·9·12월 둘째 목요일)에 맞춘 한 줄.

외국인이 한 달 동안 '현물 매도 + 선물 매수'를 쌓았다면, 그중 일부는 차익거래(매도차익) 포지션일 수 있어요.
만기일에 이걸 청산하면 선물은 저절로 정산되고 판 현물을 다시 사야 해서, 장 마감 무렵 '차익 프로그램 매수'가 나와요.
반대('현물 매수 + 선물 매도' 누적 = 매수차익)면 만기일에 차익 프로그램 매도가 나와요.

채점은 KRX 차익 프로그램 순매수(nxt.json 의 krx.arb, 한국투자증권 프로그램매매 일별)로 해요.
  12/10 첫 만기: 외국인 현물은 −4,575억이었지만 차익 프로그램은 +9,581억 — 예상한 청산은 실제로 나왔는데,
  외국인 전체 숫자는 다른 매도(하이닉스 등)에 묻혔어요. 그래서 외국인 현물이 아니라 차익 프로그램으로 채점해요.
만기 다음 날에는 '만기일에 오른(내린) 지수를 지켰나'도 한 줄 붙여요 (프로그램 덕이었는지 가늠).

lending_update 워크플로에서 fetch_futures → fetch_nxt → fetch_hedge 다음에 돌아요.
futures.json 의 expiry 칸을 채우고, 채점 기록은 expiry_log.json 에 쌓아요.
"""
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

EXP_DAYS = 20          # 만기 전 며칠 누적을 볼지
EXP_MIN = 5000         # 선물·현물 누적이 각각 ±이 금액(억)을 넘어야 '차익형'으로 봐요
ARB_FLAT = 1000        # 만기일 차익 프로그램 순매수가 ±이 금액(억) 안이면 '중립'
LOG = "expiry_log.json"


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def expiry_day(year, month):
    """코스피200 선물 만기일 = 그 달 둘째 목요일."""
    d = datetime(year, month, 1)
    d += timedelta(days=(3 - d.weekday()) % 7 + 7)
    return d.strftime("%Y%m%d")


def next_quarter_expiry(after):
    """after(YYYYMMDD) 이후(같은 날 포함) 가장 가까운 분기 만기일."""
    y = int(after[:4])
    for yy in (y, y + 1):
        for m in (3, 6, 9, 12):
            e = expiry_day(yy, m)
            if e >= after:
                return e
    return None


def bdays_between(a, b):
    """a 다음 날부터 b까지 평일 수 (휴장일은 모르니 평일로만 셈)."""
    da, db = datetime.strptime(a, "%Y%m%d"), datetime.strptime(b, "%Y%m%d")
    n, d = 0, da
    while d < db:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


def setup(hist, upto):
    """upto(포함)까지 EXP_DAYS 거래일의 외국인 선물·현물 누적과 모양."""
    keys = [k for k in sorted(hist) if k <= upto][-EXP_DAYS:]
    fut = round(sum((hist[k].get("fut_eok") or 0) for k in keys))
    spot = round(sum((hist[k].get("spot_foreign") or 0) for k in keys))
    if fut >= EXP_MIN and spot <= -EXP_MIN:
        kind, expect = "sell_arb", "buy"
    elif fut <= -EXP_MIN and spot >= EXP_MIN:
        kind, expect = "buy_arb", "sell"
    else:
        kind, expect = "none", None
    return {"from": keys[0] if keys else None, "to": upto, "n": len(keys), "fut": fut, "spot": spot,
            "kind": kind, "expect": expect}


def grade(expect, arb):
    if not expect or arb is None:
        return None
    want = 1 if expect == "buy" else -1
    s = 1 if arb > ARB_FLAT else (-1 if arb < -ARB_FLAT else 0)
    return "hit" if s == want else ("miss" if s == -want else "flat")


def build(fut, nxt, hedge, log):
    rows = (fut or {}).get("days") or []
    if not rows:
        return None, log
    hist = dict((hedge or {}).get("days") or {})
    for r in rows:                         # 오늘 막 받은 날도 넣어요
        hist[r["date"]] = {**hist.get(r["date"], {}), "fut_eok": r.get("fut_foreign"), "spot_foreign": r.get("spot_foreign")}
    arb = {d["date"]: (d.get("krx") or {}).get("arb") for d in ((nxt or {}).get("days") or [])}
    kchg = {r["date"]: r.get("kospi_chg") for r in rows}
    today = rows[-1]["date"]
    exp = next_quarter_expiry(today)

    # 만기일 기록 만들기·고치기 (차익 숫자는 20:10 뒤에 들어와서, 늦게 들어오면 다음 실행에서 채점해요)
    if exp == today or (log and log[-1]["date"] in kchg and log[-1].get("result") is None):
        d = today if exp == today else log[-1]["date"]
        prev = [k for k in sorted(hist) if k < d]
        st = setup(hist, prev[-1]) if prev else None
        r = next(x for x in rows if x["date"] == d)
        entry = {"date": d, "setup": st, "arb": arb.get(d), "spot": r.get("spot_foreign"),
                 "kospi_chg": r.get("kospi_chg"), "result": grade((st or {}).get("expect"), arb.get(d))}
        old = next((x for x in log if x["date"] == d), {})
        if old.get("notified") and old.get("result") == entry["result"]:
            entry["notified"] = True                # 같은 결과로 다시 채점해도 알림은 한 번만
        if "next" in old:
            entry["next"] = old["next"]
        log = [x for x in log if x["date"] != d] + [entry]

    # 만기 다음 날: 만기일 등락을 지켰나
    if log:
        last = log[-1]
        after = [d for d in sorted(kchg) if d > last["date"]]
        if after and last.get("kospi_chg") is not None and kchg.get(after[0]) is not None and "next" not in last:
            e, n = last["kospi_chg"], kchg[after[0]]
            kept = round((1 + e / 100) * (1 + n / 100) * 100 - 100, 2)
            last["next"] = {"date": after[0], "kospi_chg": n, "two_day": kept,
                            "kept_pct": round(kept / e * 100) if e else None}

    out = {"settings": {"days": EXP_DAYS, "min": EXP_MIN, "arb_flat": ARB_FLAT}}
    if exp == today:
        out.update({"mode": "today", **log[-1]})
    elif exp and bdays_between(today, exp) == 1:
        out.update({"mode": "tomorrow", "date": exp, "setup": setup(hist, today)})
    elif log and bdays_between(log[-1]["date"], today) <= 5:
        out.update({"mode": "after", **log[-1]})
    else:
        return None, log
    graded = [x for x in log if x.get("result") in ("hit", "miss", "flat")]
    out["record"] = {"n": len(graded), "hit": sum(x["result"] == "hit" for x in graded)}
    return out, log


def send_grade(e, record):
    """저녁 요약은 차익 숫자(20:10 뒤)보다 먼저 나가서, 채점이 끝나면 이 한 줄을 따로 보내요. 한 번만."""
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    st = e.get("setup") or {}
    word = {"buy": "장 마감 차익 프로그램 매수", "sell": "장 마감 차익 프로그램 매도"}.get(st.get("expect"))
    if not word or e.get("result") is None or e.get("notified"):
        return False
    mark = {"hit": "✅ 맞음", "miss": "❌ 반대", "flat": "△ 중립"}[e["result"]]
    eok = lambda v: f"{v:+,.0f}억".replace("+", "+").replace("-", "−")
    d = e["date"]
    text = (f"<b>📅 동시만기 채점 · {int(d[4:6])}/{int(d[6:])}</b>\n"
            f"예상 '{word}' → 실제 차익 프로그램 {eok(e['arb'])} {mark}"
            + (f" (누적 {record['hit']}/{record['n']})" if record.get("n") else "")
            + (f"\n외국인 현물 {eok(e['spot'])} — 청산 매수가 다른 매도에 묻히면 외국인 합계는 반대로 보일 수 있어요" if e.get("spot") is not None and e["spot"] * e["arb"] < 0 else "")
            + "\n내일은 만기일 등락을 지켰는지 봐요")
    print(text)
    if os.getenv("DRY_RUN") or not token or not chat:
        print("(텔레그램 시크릿이 없어 보내지 않았어요)")
        return False
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML"}).encode()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=30) as r:
        ok = json.load(r).get("ok")
    return bool(ok)


def main():
    fut = load("futures.json")
    if not fut:
        print("futures.json 이 없어요")
        return
    block, log = build(fut, load("nxt.json"), load("hedge_history.json"), load(LOG, []) or [])
    if log and block:
        try:
            if send_grade(log[-1], block.get("record") or {}):
                log[-1]["notified"] = True
                block["notified"] = True
        except Exception as e:
            print("  채점 알림 실패(다음 실행에서 다시):", e)
    fut["expiry"] = block
    with open("futures.json", "w", encoding="utf-8") as f:
        json.dump(fut, f, ensure_ascii=False, indent=1)
    if log:
        with open(LOG, "w", encoding="utf-8") as f:
            json.dump(log, f, ensure_ascii=False, indent=1)
    print("동시만기:", json.dumps(block, ensure_ascii=False)[:400] if block else "해당 없음")


if __name__ == "__main__":
    main()
