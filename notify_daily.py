"""
저녁 한 번, 대시보드에서 '눈여겨볼 날'만 텔레그램으로 알려 줍니다.

언제 보내나 (하나라도 해당하면)
  - 시장 폭 판정이 나온 날 (넓은 하락 · 좁은 상승 · 하락 속 폭 버팀 · 넓은 상승 · 5일 다이버전스)
  - 코스피가 하루 ±3% 넘게 움직인 날 (공포·탐욕이 아직 덜 반영하는 날)
    → 이런 날은 '과거 비슷한 날'(2010년~ 같은 방향 ±3% 날의 다음 날·5거래일 뒤) 한 줄을 붙여요
  - 외국인 현물과 선물이 반대로 크게 움직인 날 (현물만 보면 오해하기 쉬운 날)
  - 다음 거래일 기준선 채점에서 R1·S1을 건드린 날
해당하는 게 없으면 보내지 않아요. 보낼 때는 채점 결과와 다음 거래일 답을 같이 붙여요.

같은 날을 두 번 보내지 않도록 보낸 날짜를 notify_daily.json 에 적어 둬요.
저녁 실행 때 시장 폭 자료가 아직 그날 것이 아니면 보내지 않고 예비 실행을 기다려요.
아침 실행(정오 전)이 될 때까지도 안 보냈으면 그때는 있는 자료로 보내요.

시크릿: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (공시 알림과 같은 봇). 없으면 메시지만 화면에 찍어요.
DRY_RUN=1 이면 보내지 않고 화면에만 찍어요.
"""

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
STATE = "notify_daily.json"
DASHBOARD = "https://oops92o.github.io/data-fetch-practice/"

# ── 내 입맛대로 바꾸는 설정 ─────────────────────────────────────────
BIG_MOVE = 3.0         # 코스피가 하루 이만큼(%) 넘게 움직이면 알림
SPLIT_EOK = 5000       # 외국인 현물·선물이 반대 방향으로 각각 이 금액(억) 넘게 움직이면 알림
KEEP = 30              # 보낸 날짜를 며칠치 기억할지
FG_SHORT = ["money", "foreign", "breadth", "volatility"]   # 화면의 '단기 분위기' 칸과 같은 묶음
FG_TREND = ["highlow", "momentum"]
WEEKDAY = "월화수목금토일"


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def md(d):
    dt = datetime.strptime(d, "%Y%m%d")
    return f"{dt.month}/{dt.day}({WEEKDAY[dt.weekday()]})"


def eok(v):
    s = "+" if v > 0 else ("−" if v < 0 else "")
    a = abs(v)
    return s + (f"{a / 10000:.2f}조" if a >= 10000 else f"{a:,.0f}억")


def pct(v):
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):.2f}%"


def pp(v):
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):.1f}%p"


def fg_label(v):
    return "극단적 공포" if v < 25 else "공포" if v < 45 else "중립" if v < 55 else "탐욕" if v < 75 else "극단적 탐욕"


def fg_avg(comps, keys):
    xs = [c["score"] for c in comps if c.get("key") in keys]
    # 화면(자바스크립트 Math.round)과 같게 .5는 올려요. 파이썬 round()는 짝수 쪽으로 반올림해서 14.5 → 14가 돼요.
    return int(sum(xs) / len(xs) + 0.5) if xs else None


# ── 메시지 만들기 (인터넷 없이 돌아가는 순수 계산) ────────────────────
def treasury_lines(tr, base):
    """미 국채 10·30년물 입찰이 바로 전날(미국 날짜) 있었고 수요가 '약함'이면 한 줄 (눈여겨볼 이유로도 셈)."""
    if not tr or not base:
        return []
    b = datetime.strptime(base, "%Y%m%d").date()
    out = []
    for k in ("10", "30"):
        a = (tr.get("latest") or {}).get(k)
        if not a or (a.get("grade") or {}).get("label") != "약함":
            continue
        gap = (b - datetime.strptime(a["date"], "%Y-%m-%d").date()).days
        if gap == 1 or (gap == 3 and b.weekday() == 0):          # 한국 새벽에 끝난 입찰만 (월요일이면 금요일 입찰)
            g = a["grade"]
            out.append(f"<b>🇺🇸 미 국채 {k}년물 입찰 수요 약함</b> {a['high_yield']:.3f}% · 응찰 {a['btc']:.2f}배 · "
                       f"간접 {a['indirect']:.0f}% · 딜러 {a['dealer']:.0f}% ({', '.join(g.get('why') or [])}) — 장기 금리가 튀기 쉬운 날")
    return out


def build(plan, market, fut, fg, nxt, now, themes=None, treasury=None, spikes=None, insight=None, clog=None):
    """(base_date, 보낼 글, 보낼 이유 목록, 자료가 덜 찼는지) 를 돌려줘요."""
    plans = (plan or {}).get("plans") or []
    if not plans:
        return None, None, [], True
    cur = plans[-1]
    base = cur["base_date"]
    reasons, lines, stale = [], [], []

    # ① 지수와 시장 폭
    br = (market or {}).get("breadth") or {}
    bday = (br.get("days") or [{}])[-1]
    if bday.get("date") == base:
        k = bday.get("kospi") or {}
        ratio = k["up"] / (k["up"] + k["down"]) * 100 if k.get("up") is not None and (k["up"] + k["down"]) else None
        lines.append(f"코스피 {cur['base_close']:,.2f} {pct(cur.get('base_d1', 0))}"
                     + (f" · 오른 종목 {ratio:.0f}%" if ratio is not None else ""))
        for mk, name in (("kospi", "코스피"), ("kosdaq", "코스닥")):
            for j in (br.get("judge") or {}).get(mk) or []:
                lines.append(f"• 시장 폭({name}): {j['text']}" + (" [강]" if j.get("strong") else ""))
                if mk == "kospi":
                    reasons.append("시장 폭")
    else:
        lines.append(f"코스피 {cur['base_close']:,.2f} {pct(cur.get('base_d1', 0))}")
        stale.append("시장 폭")

    d1 = cur.get("base_d1") or 0
    if abs(d1) >= BIG_MOVE:
        reasons.append("급변일")

    # ② 외국인 현물 + 선물 (합산 노출)
    fday = ((fut or {}).get("days") or [{}])[-1]
    if fday.get("date") == base and fday.get("spot_foreign") is not None and fday.get("fut_foreign") is not None:
        sp, fu = fday["spot_foreign"], fday["fut_foreign"]
        line = f"• 외국인(코스피·KRX): 현물 {eok(sp)} + 선물 {eok(fu)} = 현물+선물 {eok(sp + fu)}"
        nx = {x["date"]: x["nxt"]["all"] for x in ((nxt or {}).get("days") or []) if x.get("nxt")}
        if nx.get(base) is not None:
            line += f" (NXT 포함 추정: 현물 {eok(sp + nx[base])} · 현물+선물 {eok(sp + nx[base] + fu)})"
        if fday.get("spot_foreign_kq") is not None:
            line += f"\n  현물 코스닥 {eok(fday['spot_foreign_kq'])} · 코스피+코스닥 합산 {eok(sp + fday['spot_foreign_kq'])}"
        lines.append(line)
        if fday.get("spot_foreign_ex") is not None and fday.get("big"):
            bs = sum(fday["big"].values())
            lines.append(f"  순수외인(삼전·삼전우·닉스 빼고) {eok(fday['spot_foreign_ex'])} · 3종목 {eok(bs)}"
                         + (" ← 방향이 달라요(대형주 쏠림)" if sp and fday['spot_foreign_ex'] * sp < 0 and abs(fday['spot_foreign_ex']) >= 300 else ""))
        if sp * fu < 0 and abs(sp) >= SPLIT_EOK and abs(fu) >= SPLIT_EOK:
            reasons.append("외국인 엇갈림")
            lines.append("  현물과 선물이 반대라 현물만 보면 오해하기 쉬운 날이에요")
    else:
        stale.append("외국인 선물")

    # ②-2 동시만기 체크 (expiry.py): 전날 미리보기, 당일 채점(차익 프로그램), 다음 날 유지율
    ex = (fut or {}).get("expiry") or {}
    st = ex.get("setup") or {}
    exp_word = {"buy": "장 마감 차익 프로그램 매수", "sell": "장 마감 차익 프로그램 매도"}.get(st.get("expect"))
    if fday.get("date") == base and ex.get("mode") in ("tomorrow", "today", "after"):
        acc = f"외국인 {st.get('n', 20)}일 누적 선물 {eok(st.get('fut', 0))} · 현물 {eok(st.get('spot', 0))}"
        if ex["mode"] == "tomorrow":
            lines.append(f"<b>📅 내일 동시만기</b> {acc}"
                         + (f" → 차익 포지션이면 {exp_word} 가능성" if exp_word else " → 반대 누적이 뚜렷하지 않아요"))
            reasons.append("동시만기")
        elif ex["mode"] == "today" and exp_word:
            rec = ex.get("record") or {}
            if ex.get("arb") is None:
                lines.append(f"<b>📅 동시만기</b> 예상 '{exp_word}' → 차익 프로그램 숫자가 아직 없어요(20:10 뒤 채점)")
            else:
                mark = {"hit": "✅ 맞음", "miss": "❌ 반대", "flat": "△ 중립"}.get(ex.get("result"), "")
                lines.append(f"<b>📅 동시만기 채점</b> 예상 '{exp_word}' → 실제 차익 {eok(ex['arb'])} {mark}"
                             + (f" (누적 {rec['hit']}/{rec['n']})" if rec.get("n") else "")
                             + (f" · 외국인 현물 {eok(ex['spot'])}" if ex.get("spot") is not None else ""))
            reasons.append("동시만기")
        elif ex["mode"] == "after" and (ex.get("next") or {}).get("date") == base:
            n = ex["next"]
            k = n.get("kept_pct")
            kept = ("만기일 등락을 모두 되돌림" if k is not None and k <= 0 else f"만기일 등락 중 {k}% 유지")
            lines.append(f"• 만기 다음 날: 코스피 {pct(n['kospi_chg'])} → {kept}"
                         + (" (만기일 움직임이 프로그램 덕이었을 가능성↑)" if (k or 0) < 50 else ""))

    # ③ 공포·탐욕: 급변일엔 '덜 반영' 표시
    if fg and fg.get("date") == base and abs(d1) >= BIG_MOVE:
        comps = fg.get("components") or []
        s, t = fg_avg(comps, FG_SHORT), fg_avg(comps, FG_TREND)
        lines.append(f"• 공포·탐욕 {fg['score']}({fg['label']}) · 단기 {s}(덜 반영) / 추세 {t}({fg_label(t)})"
                     if s is not None and t is not None else f"• 공포·탐욕 {fg['score']}({fg['label']})")
        lines.append("  5~125일 창이라 오늘 급변은 아직 덜 반영돼요")

    # ③-2 과거 비슷한 날 (plan.py 가 plan.json 의 big_move 에 계산해 둬요)
    bm = (plan or {}).get("big_move") or {}
    if bm.get("date") == base and bm.get("n"):
        word = "상승" if bm["side"] == "up" else "하락"
        sign = "+" if bm["side"] == "up" else "−"
        lines.append(f"• 과거 비슷한 날 ({bm['since'][:4]}년~ 코스피 {sign}{bm['thr']:g}% 넘게 {word} {bm['n']}번): "
                     f"다음 날 상승 {bm['up1']}번({bm['up1_pct']}%, 평소 {bm['base_up_pct']}%) · 중앙값 {pct(bm['med1'])}")
        tail = f"  5거래일 뒤 상승 {bm['up5_pct']}% · 중앙값 {pct(bm['med5'])}" if bm.get("n5") else ""
        if bm.get("recent_n"):
            tail += f"{' · ' if tail else '  '}최근 1년만 {bm['recent_n']}번 중 다음 날 상승 {bm['recent_up']}번"
        if tail:
            lines.append(tail)
        lines.append("  급변은 며칠씩 몰려 와서 겹치는 날이 많아요 — 예측이 아니라 '보통 어땠나' 참고용")

    # ④ 직전 답 채점 (오늘이 그 답의 채점일인 것)
    graded = next((p for p in reversed(plans[:-1]) if (p.get("result") or {}).get("date") == base), None)
    if graded:
        r = graded["result"]
        ans = {"up": "상승", "down": "하락", "pass": "보류"}[graded["answer"]]
        mark = {"hit": "✅ 맞음", "miss": "❌ 틀림", "pass": "➖ 채점 안 함"}[r["mark"]]
        lines.append(f"<b>채점</b> {md(graded['base_date'])} 답 '{ans}' → {pct(r['d1'])} {mark} · {', '.join(r['events'])}")
        if any(("R1" in e) or ("S1" in e) for e in r["events"]):
            reasons.append("기준선")
    sc = (plan or {}).get("score") or {}
    if sc.get("called", 0) >= 5:
        lines.append(f"  누적 {sc['hit']}/{sc['called']} ({sc['rate']}%) · 늘 상승 {sc['always_up']}% · 오늘 방향 따라가기 {sc['follow']}%")

    # ④-2 상대 강도 레이더: 새로 주목에 오른 테마, 20거래일 채점이 끝난 테마 (fetch_themes.py 의 rs)
    rs = (themes or {}).get("rs") or {}
    if rs.get("date") == base and (rs.get("new_today") or rs.get("graded_today")):
        reg = (rs.get("regime") or {}).get("label")
        lead = {x["name"]: x for x in rs.get("leaders", [])}
        if rs.get("new_today"):
            names = " · ".join(f"{n}(RS {lead[n]['rs']:.1f})" if n in lead else n for n in rs["new_today"])
            lines.append(f"<b>🔭 주목 테마 편입</b> {names} — 20거래일 추적 시작" + (f" (시장 {reg})" if reg else ""))
        for g in rs.get("graded_today", []):
            lines.append(f"<b>🔭 채점</b> {g['theme']} {md(g['entered'])} 편입 → 20거래일 코스피 대비 {pp(g['rel_since'])} ({g['result']})")
        sc = rs.get("score") or {}
        if rs.get("graded_today") and sc.get("n"):
            lines.append(f"  누적 {sc['n']}건 중 {sc['beat']}건 코스피보다 강함 ({sc['rate']}%, 평균 {pp(sc['avg_rel'])})")
        reasons.append("주목 테마")

    # ④-2b 어제 급등주(종목 단위), 오늘은? (fetch_spikes.py)
    sk = spikes or {}
    pv = (sk.get("prev") or {})
    if sk.get("date") == base and (pv.get("summary") or {}).get("n"):
        s1, al = pv["summary"], (sk.get("stats") or {}).get("all") or {}
        lines.append(f"• 🚀 어제 급등 {s1['n']}종목 → 오늘 평균 {pct(s1['avg'])} · 이어감 {s1['이어감']}·지킴 {s1['지킴']}·되돌림 {s1['되돌림']}"
                     + (f" (누적 {al['n']}건 평균 {pct(al['avg'])}, 되돌림 {al['back_pct']}%)" if al.get("n") else ""))

    # ④-3 미 국채 입찰 수요 약함 (fetch_treasury.py 의 treasury.json)
    tl = treasury_lines(treasury, base)
    if tl:
        lines += tl
        reasons.append("미 국채 입찰 약함")

    # ⑤ 다음 거래일 답
    ans = {"up": "상승 마감", "down": "하락 마감", "pass": "보류"}[cur["answer"]]
    lv, ln = cur["levels"], cur.get("lean") or {}
    lines.append(f"<b>다음 거래일</b> {ans} (상승 {ln.get('up', 0)} · 하락 {ln.get('down', 0)}) · "
                 f"S1 {lv['s1']:,.0f} · P {lv['p']:,.0f} · R1 {lv['r1']:,.0f}")

    if stale:
        lines.append(f"(아직 그날 자료가 아닌 칸: {', '.join(stale)})")
    head = f"<b>📊 대시보드 저녁 요약 · {md(base)}</b>"
    ins = insight or {}
    if ins.get("base") == base and ins.get("question"):
        head += f"\n🎯 <b>{ins['question']['text']}</b>\n   {ins['question']['line']}"
    elif ins.get("base") == base and ins.get("quiet"):
        head += "\n🎯 조용한 날 — 갈림길이 될 숫자 없음"
    L = (clog or {}).get("last") or {}
    if L.get("check_date") == base and L.get("items"):
        marks = " · ".join(("✅ " if x["result"] == "hit" else "❌ ") + x["label"] for x in L["items"])
        t = (clog or {}).get("total") or {}
        head += f"\n📋 {md(L['made_on'])} 조건 복기: {marks}" + (f" (누적 {t['hit']}/{t['n']})" if t.get("n") else "")
    text = head + "\n" + "\n".join(lines) + f"\n\n{DASHBOARD}"
    return base, text, reasons, "시장 폭" in stale


def send(token, chat_id, text):
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode("utf-8")
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=30) as res:
        ans = json.loads(res.read().decode("utf-8"))
    if not ans.get("ok"):
        raise RuntimeError(f"텔레그램 오류: {ans}")


def main():
    now = datetime.now(KST)
    state = load(STATE) or {"sent": []}
    base, text, reasons, stale = build(load("plan.json"), load("market.json"), load("futures.json"),
                                       load("fear_greed.json"), load("nxt.json"), now, themes=load("themes.json"), treasury=load("treasury.json"),
                                       spikes=load("spikes.json"), insight=load("insight.json"), clog=load("conditions_log.json"))
    if not base:
        print("plan.json이 없어 건너뛰어요.")
        return
    if base in state["sent"]:
        print(f"{base}는 이미 보냈어요.")
        return
    if stale and now.hour >= 12:
        print("시장 폭 자료가 아직 그날 것이 아니라 예비 실행을 기다려요.")
        return
    print(text)
    if not reasons:
        print("\n눈여겨볼 일이 없는 날이라 보내지 않아요.")
    else:
        print("\n보내는 이유:", ", ".join(dict.fromkeys(reasons)))
        token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
        if os.getenv("DRY_RUN") or not token or not chat:
            print("(DRY_RUN이거나 텔레그램 시크릿이 없어 실제로는 보내지 않았어요)")
            return
        send(token, chat, text)
        print("텔레그램 보냄")
    state["sent"] = sorted(set(state["sent"]) | {base})[-KEEP:]
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
