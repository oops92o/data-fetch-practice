"""
증권사 목표주가는 주가를 뒤따라가나? (한 번 돌리는 검증용 분석, 대시보드와 별개)

질문 세 가지
  ① 목표가를 내리기(올리기) '전'에 주가가 이미 빠졌나(올랐나)?   → 발표 전 60거래일 코스피 대비 수익률
  ② 발표 '당일' 시장이 반응하나?                                 → 발표일 코스피 대비 등락
  ③ 발표 '뒤'에도 같은 방향으로 더 가나(정보가 있나)?             → 발표 후 20·60거래일 코스피 대비 수익률
  ①이 크고 ③이 0 근처면 '후행'. ③이 같은 방향으로 뚜렷하면 '정보도 있음'.

방법
  - 한경 컨센서스(기업 리포트) 목록에서 종목별 리포트의 작성일·적정가격(목표가)·투자의견·증권사를 읽어요.
    (처음엔 네이버 금융 리서치를 썼는데, 네이버 증권 PC 화면이 새 앱 구조로 바뀌어 목록이 HTML 에 없어요 → 12/9 첫 실행에서 0건)
  - 같은 증권사의 직전 목표가와 비교해 상향(+1% 초과)·하향(−1% 미만)·유지로 나눠요.
  - 같은 날 여러 증권사가 같은 방향으로 바꾸면 한 사건으로 묶은 결과도 따로 봐요(겹침 줄이기).
  - 고점 이후 첫 하향은 고점 대비 몇 % 빠진 뒤였나도 봐요(풀다가 본 장면).
  - 주가·코스피는 pykrx 수정주가.

실행: Actions → '목표주가 후행성 분석' → Run workflow (종목·기간을 바꿀 수 있어요)
결과: study/target_price.md (읽는 보고서), study/target_price.json (원자료 요약), study/reports_<종목>.csv (모은 리포트)
사이트에 부담을 주지 않게 요청 사이에 쉬어요. 개인 분석용으로만 써 주세요.
"""
import csv
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

KST = timezone(timedelta(hours=9))
LIST_URL = "https://finance.naver.com/research/company_list.naver"
READ_URL = "https://finance.naver.com/research/company_read.naver"
HEADERS = {"User-Agent": "Mozilla/5.0 (personal research script)", "Referer": "https://finance.naver.com/research/"}
HK_URL = "https://consensus.hankyung.com/analysis/list"
HK_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
              "Referer": "https://consensus.hankyung.com/"}
BROKER_WORDS = ("증권", "투자", "리서치", "자산", "금융", "Securities", "Research", "Investment")
PAUSE = 0.6                 # 요청 사이 쉬는 시간(초)
UP, DOWN = 1.0, -1.0        # 직전 목표가 대비 % 변화가 이보다 크면 상향, 작으면 하향
PRE, POSTS = 60, (20, 60)   # 발표 전·후 거래일 수
OUT_DIR = "study"
KEYS = ("pre", "day0", "post20", "post60", "edge20", "edge60", "abs_pre", "abs_post20", "from_high", "gap")
TOP_N = 20                  # CODES=TOP20 이면 코스피 시가총액 상위 몇 종목


# ── 1. 리포트 모으기 ─────────────────────────────────────────────────────
def get(url, params):
    for i in range(3):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=20)
            r.raise_for_status()
            r.encoding = r.apparent_encoding or "euc-kr"
            time.sleep(PAUSE)
            return r.text
        except Exception as e:
            print(f"    요청 실패({i + 1}/3): {e}")
            time.sleep(5)
    return ""


def parse_list(html):
    """목록 한 쪽에서 (nid, 제목, 증권사, 날짜 YYYYMMDD) 를 뽑아요."""
    rows = []
    for tr in re.findall(r"<tr>(.*?)</tr>", html, re.S):
        m = re.search(r'company_read\.naver\?nid=(\d+)[^"]*"[^>]*>(.*?)</a>', tr, re.S)
        if not m:
            continue
        tds = [re.sub(r"<[^>]+>", "", t).strip() for t in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        d = next((t for t in tds if re.fullmatch(r"\d{2}\.\d{2}\.\d{2}", t)), None)
        if not d:
            continue
        # 열 순서: 종목명, 제목, 증권사, 첨부, 작성일, 조회수
        broker = tds[2] if len(tds) > 2 else ""
        rows.append({"nid": m.group(1), "title": re.sub(r"<[^>]+>", "", m.group(2)).strip(),
                     "broker": broker, "date": "20" + d.replace(".", "")})
    return rows


def parse_read(html):
    """리포트 화면에서 목표가(원)와 투자의견을 읽어요. 없으면 (None, None)."""
    m = re.search(r"목표가.*?<strong>\s*([\d,]+)\s*</strong>", html, re.S)
    tp = int(m.group(1).replace(",", "")) if m else None
    o = re.search(r"투자의견.*?<em[^>]*class=\"coment\"[^>]*>(.*?)</em>", html, re.S)
    op = re.sub(r"<[^>]+>", "", o.group(1)).strip() if o else None
    return (tp if tp and tp > 0 else None), op


def parse_hk(html):
    """한경 컨센서스 목록에서 (날짜, 제목, 목표가, 의견, 증권사)를 뽑아요. 표 칸 순서가 조금 바뀌어도 읽도록 칸 내용으로 찾아요.
    보통 순서: 작성일 | 제목 | 적정가격 | 투자의견 | 작성자 | 제공출처 | …"""
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        tds = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip() for t in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(tds) < 5:
            continue
        di = next((i for i, t in enumerate(tds) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t)), None)
        if di is None:
            continue
        rest = tds[di + 1:]
        tpi = next((i for i, t in enumerate(rest) if re.fullmatch(r"[\d,]{3,}", t)), None)
        if tpi is None:
            continue
        tp = int(rest[tpi].replace(",", ""))
        broker = next((t for t in rest[tpi + 1:] if any(w in t for w in BROKER_WORDS) and len(t) <= 20), "")
        rows.append({"nid": f"hk{tds[di]}{broker}{tp}", "date": tds[di].replace("-", ""), "title": rest[0][:60],
                     "tp": tp if tp > 0 else None, "opinion": rest[tpi + 1] if tpi + 1 < len(rest) else "", "broker": broker})
    return rows


def collect_hk(code, since, cache_path):
    """한경 컨센서스에서 기간 안 리포트를 모아요 (목록에 목표가가 있어 리포트 화면은 안 열어요)."""
    today = datetime.now(KST).strftime("%Y-%m-%d")
    sd = f"{since[:4]}-{since[4:6]}-{since[6:]}"
    reports, page = [], 1
    while page < 100:
        params = {"sdate": sd, "edate": today, "now_page": page, "search_value": "", "report_type": "CO",
                  "pagenum": 80, "search_text": code, "business_code": ""}
        html = ""
        for i in range(3):
            try:
                r = requests.get(HK_URL, params=params, headers=HK_HEADERS, timeout=20)
                r.raise_for_status()
                r.encoding = r.apparent_encoding or "euc-kr"
                html = r.text
                break
            except Exception as e:
                print(f"    한경 요청 실패({i + 1}/3): {e}")
                time.sleep(5)
        time.sleep(PAUSE)
        rows = parse_hk(html)
        if not rows:
            if page == 1:
                i0 = html.find("<table")
                print("  한경 목록을 못 읽었어요. 표 앞부분:", re.sub(r"\s+", " ", html[max(0, i0):i0 + 1200] if i0 >= 0 else html[:800]))
            break
        new = [r for r in rows if r["date"] >= since and r["nid"] not in {x["nid"] for x in reports}]
        if not new:
            break
        reports += new
        if len(rows) < 80:
            break
        page += 1
    reports = [r for r in reports if r.get("tp")]
    no_broker = sum(1 for r in reports if not r["broker"])
    print(f"  {code}: 한경 리포트 {len(reports)}건 (목록 {page}쪽, 증권사 못 읽음 {no_broker}건)")
    if reports:
        print("  예:", reports[0])
    with open(cache_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["nid", "date", "broker", "tp", "opinion", "title"])
        w.writeheader()
        for r in sorted(reports, key=lambda r: r["date"]):
            w.writerow({k: r.get(k) for k in w.fieldnames})
    return sorted(reports, key=lambda r: (r["date"], r["nid"]))


def collect(code, since, cache_path):
    """종목 리포트 목록을 since(YYYYMMDD)까지 거슬러 모으고 목표가를 읽어요. 이미 받은 nid 는 다시 안 받아요."""
    cache = {}
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            cache = {r["nid"]: r for r in csv.DictReader(f)}
    reports, page = [], 1
    while page < 200:
        html = get(LIST_URL, {"searchType": "itemCode", "itemCode": code, "page": page})
        rows = parse_list(html)
        if not rows:
            if page == 1:
                print("  목록을 못 읽었어요. 앞부분:", re.sub(r"\s+", " ", html[:600]))
            break
        reports += [r for r in rows if r["date"] >= since]
        if rows[-1]["date"] < since:
            break
        page += 1
    print(f"  {code}: 리포트 {len(reports)}건 (목록 {page}쪽)")
    misses = 0
    for i, r in enumerate(reports):
        c = cache.get(r["nid"])
        if c and c.get("tp"):
            r["tp"], r["opinion"] = int(c["tp"]), c.get("opinion")
            continue
        html = get(READ_URL, {"nid": r["nid"]})
        r["tp"], r["opinion"] = parse_read(html)
        if r["tp"] is None:
            misses += 1
            if misses == 1:
                i0 = html.find("목표가")
                print("  목표가를 못 읽은 예:", r["title"], "|", re.sub(r"\s+", " ", html[max(0, i0 - 200):i0 + 400]))
        if (i + 1) % 50 == 0:
            print(f"    목표가 {i + 1}/{len(reports)}")
    reports = [r for r in reports if r.get("tp")]
    with open(cache_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["nid", "date", "broker", "tp", "opinion", "title"])
        w.writeheader()
        for r in sorted(reports, key=lambda r: r["date"]):
            w.writerow({k: r.get(k) for k in w.fieldnames})
    print(f"  목표가 있는 리포트 {len(reports)}건 (못 읽음 {misses}건)")
    return sorted(reports, key=lambda r: (r["date"], r["nid"]))


# ── 2. 상향·하향 판정 ─────────────────────────────────────────────────────
def revisions(reports):
    """같은 증권사의 직전 목표가와 비교. 증권사 이름이 없으면 비교하지 않아요."""
    last, out = {}, []
    for r in reports:
        b = r["broker"]
        if not b:
            continue
        prev = last.get(b)
        last[b] = r["tp"]
        if not prev:
            continue
        chg = (r["tp"] / prev - 1) * 100
        kind = "상향" if chg > UP else "하향" if chg < DOWN else "유지"
        out.append({**r, "prev_tp": prev, "chg": round(chg, 1), "kind": kind})
    return out


# ── 3. 주가와 겹쳐 보기 ───────────────────────────────────────────────────
def prices(code, start, end):
    from pykrx import stock
    s = stock.get_market_ohlcv_by_date(start, end, code, adjusted=True)["종가"]
    k = stock.get_index_ohlcv_by_date(start, end, "1001")["종가"]
    days = [d.strftime("%Y%m%d") for d in s.index if d in k.index]
    return days, {d: float(s.loc[d]) for d in s.index.strftime("%Y%m%d") if d in days}, \
        {d.strftime("%Y%m%d"): float(v) for d, v in k.items()}


def window(days, px, kx, i0, i1):
    """days[i0] → days[i1] 종목 수익률 − 코스피 수익률 (%p). 범위를 벗어나면 None."""
    if i0 < 0 or i1 >= len(days) or i0 >= i1:
        return None
    a, b = days[i0], days[i1]
    return round(((px[b] / px[a]) - (kx[b] / kx[a])) * 100, 2)


def window_abs(days, px, i0, i1):
    """종목 자체 수익률(%). 코스피를 빼지 않아요 — 삼성전자·SK하이닉스처럼 코스피의 큰 몫인 종목은
    코스피 대비로 보면 같이 빠진 만큼 하락이 가려지기 때문이에요."""
    if i0 < 0 or i1 >= len(days) or i0 >= i1:
        return None
    return round((px[days[i1]] / px[days[i0]] - 1) * 100, 2)


def event_returns(ev, days, px, kx):
    """발표일(휴장이면 다음 거래일)을 t 로: 전 60일(t−61→t−1), 당일(t−1→t), 후 20·60일(t→t+N)."""
    t = next((i for i, d in enumerate(days) if d >= ev["date"]), None)
    if t is None:
        return None
    out = {"pre": window(days, px, kx, t - PRE - 1, t - 1), "day0": window(days, px, kx, t - 1, t)}
    for n in POSTS:
        out[f"post{n}"] = window(days, px, kx, t, t + n)
    out["abs_pre"] = window_abs(days, px, t - PRE - 1, t - 1)
    out["abs_post20"] = window_abs(days, px, t, t + POSTS[0])
    hi = max(px[d] for d in days[max(0, t - 250):t + 1])
    out["from_high"] = round((px[days[t]] / hi - 1) * 100, 1)       # 발표일 주가가 1년 고점 대비 몇 %인가
    out["gap"] = round((ev["tp"] / px[days[t]] - 1) * 100, 1)      # 목표가가 그날 주가보다 몇 % 위인가
    return out


def summarize(rows, key):
    xs = [r[key] for r in rows if r.get(key) is not None]
    if not xs:
        return None
    return {"n": len(xs), "mean": round(statistics.mean(xs), 2), "median": round(statistics.median(xs), 2),
            "neg_pct": round(sum(x < 0 for x in xs) / len(xs) * 100)}


def cluster(evs):
    """같은 날 같은 방향 수정은 한 사건으로 (겹쳐 세지 않기)."""
    seen, out = set(), []
    for e in evs:
        k = (e["date"], e["kind"])
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


def first_cut_after_peak(revs, days, px):
    """기간 중 종가 고점 뒤 첫 하향이 고점 대비 몇 % 빠진 뒤였나 (풀다가 본 장면)."""
    if not days:
        return None
    peak = max(days, key=lambda d: px[d])
    cut = next((e for e in revs if e["kind"] == "하향" and e["date"] > peak), None)
    ups_before = sum(1 for e in revs if e["kind"] == "상향" and e["date"] <= peak
                     and e["date"] >= (datetime.strptime(peak, "%Y%m%d") - timedelta(days=183)).strftime("%Y%m%d"))
    downs_before = sum(1 for e in revs if e["kind"] == "하향" and e["date"] <= peak
                       and e["date"] >= (datetime.strptime(peak, "%Y%m%d") - timedelta(days=183)).strftime("%Y%m%d"))
    res = {"peak": peak, "peak_px": px[peak], "ups_6m_before": ups_before, "downs_6m_before": downs_before}
    if cut:
        d = next(x for x in days if x >= cut["date"])
        res.update(first_cut=cut["date"], cut_broker=cut["broker"], dd_at_cut=round((px[d] / px[peak] - 1) * 100, 1),
                   days_after_peak=days.index(d) - days.index(peak))
    return res


def day_table(days, px, kx):
    """모든 거래일의 (전 60일, 후 20일, 후 60일). '비슷하게 빠진(오른) 아무 날'과 비교하는 기준선용."""
    return [(window(days, px, kx, t - PRE - 1, t - 1), window(days, px, kx, t, t + POSTS[0]),
             window(days, px, kx, t, t + POSTS[1])) for t in range(len(days))]


def matched(e, table, band=5.0):
    """전 60일이 이 사건과 ±band%p 안이었던 아무 날들의 후 20·60일 평균. 사건 후 수익률에서 빼면
    '주가 흐름(모멘텀)만으로도 생겼을 몫'을 덜어낸 목표가 수정 고유의 정보가 남아요."""
    if e.get("pre") is None:
        return
    for j, n in ((1, POSTS[0]), (2, POSTS[1])):
        xs = [row[j] for row in table if row[0] is not None and row[j] is not None and abs(row[0] - e["pre"]) <= band]
        if len(xs) >= 20 and e.get(f"post{n}") is not None:
            e[f"edge{n}"] = round(e[f"post{n}"] - statistics.mean(xs), 2)


def analyze(code, name, reports, days, px, kx):
    revs = revisions(reports)
    table = day_table(days, px, kx)
    for e in revs:
        e.update(event_returns(e, days, px, kx) or {})
        matched(e, table)
    res = {"code": code, "name": name, "reports": len(reports), "revisions": len(revs), "by_kind": {}, "clustered": {}}
    for kind in ("하향", "상향", "유지"):
        evs = [e for e in revs if e["kind"] == kind]
        res["by_kind"][kind] = {k: summarize(evs, k) for k in KEYS}
        res["clustered"][kind] = {k: summarize(cluster(evs), k) for k in ("pre", "day0", "post20", "post60", "edge20", "edge60")}
    res["peak"] = first_cut_after_peak(revs, days, px)
    return res, revs


def pooled(all_revs, n_codes):
    """모든 종목의 사건을 합친 결과 — 규칙을 만들 때는 이걸 기준으로 봐요 (종목 하나는 표본이 작아요)."""
    evs = [e for es in all_revs.values() for e in es]
    res = {"code": "ALL", "name": f"전체 {n_codes}종목 합산", "reports": None, "revisions": len(evs), "by_kind": {}, "clustered": {}}
    for kind in ("하향", "상향", "유지"):
        ks = [e for e in evs if e["kind"] == kind]
        res["by_kind"][kind] = {k: summarize(ks, k) for k in KEYS}
        # 같은 종목·같은 날·같은 방향은 한 번만
        seen, cl = set(), []
        for code, es in all_revs.items():
            for e in es:
                if e["kind"] == kind and (code, e["date"]) not in seen:
                    seen.add((code, e["date"]))
                    cl.append(e)
        res["clustered"][kind] = {k: summarize(cl, k) for k in KEYS}
    # 규칙 후보: 하향이 '고점 대비 많이 빠진 뒤'였는지에 따라 이후가 다른가
    downs = [e for e in evs if e["kind"] == "하향" and e.get("from_high") is not None]
    res["rules"] = {
        "하향, 고점 대비 −30% 넘게 빠진 뒤": {k: summarize([e for e in downs if e["from_high"] <= -30], k) for k in ("edge20", "abs_post20")},
        "하향, 고점 근처(−15% 이내)": {k: summarize([e for e in downs if e["from_high"] > -15], k) for k in ("edge20", "abs_post20")},
    }
    return res


# ── 4. 보고서 ────────────────────────────────────────────────────────────
def pct(s, key="mean"):
    return "—" if not s else f"{s[key]:+.1f}%"


def fmt(s, key="mean"):
    return "—" if not s else f"{s[key]:+.1f}%p"


def report(results, since):
    L = [f"# 증권사 목표주가는 주가를 뒤따라가나? ({since[:4]}.{since[4:6]}~ 리포트, {datetime.now(KST):%Y-%m-%d} 분석)", "",
         "모든 수익률은 **코스피 대비(%p)**. '전 60일'은 발표 전날까지 60거래일, '후 20·60일'은 발표일 종가부터.", "",
         "읽는 법: 하향 전 60일이 크게 마이너스이고 후 20·60일이 0 근처면 **후행**(이미 빠진 뒤에 내림). "
         "후 20·60일도 같은 방향으로 뚜렷하면 **정보도 있음**.", "",
         "'절대'는 코스피를 빼지 않은 종목 자체 수익률이에요(코스피의 큰 몫인 대형주는 코스피 대비로 보면 하락이 가려져요). "
         "'1년 고점 대비'는 발표일 주가가 1년 고점에서 얼마나 내려와 있었나(중앙값)예요.", "",
         "'고유'는 발표 전 60일이 비슷하게 움직였던(±5%p) **아무 날**의 이후 수익률을 뺀 값이에요. "
         "빠지던 주식은 원래 더 빠지기도(모멘텀) 하니까, 그 몫을 덜어내야 목표가 수정 자체의 정보만 남아요.", ""]
    for r in results:
        head = (f"## {r['name']} — 직전 대비 비교 {r['revisions']}건 (규칙은 이 표를 기준으로)" if r["code"] == "ALL" else
                f"## {r['name']} ({r['code']}) — 리포트 {r['reports']}건, 직전 대비 비교 {r['revisions']}건")
        L += [head, "",
              "| 구분 | 건수 | 전 60일 | 발표 당일 | 후 20일 | 후 60일 | 후 20일 고유 | 후 60일 고유 | 절대 전 60일 | 절대 후 20일 | 1년 고점 대비 | 목표가 괴리 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for kind in ("하향", "상향", "유지"):
            b = r["by_kind"][kind]
            n = (b["pre"] or b["day0"] or {}).get("n", 0)
            gap = "—" if not b["gap"] else "+%.0f%%" % b["gap"]["median"]
            L.append(f"| {kind} | {n} | {fmt(b['pre'])} | {fmt(b['day0'])} | {fmt(b['post20'])} | {fmt(b['post60'])} | "
                     f"{fmt(b['edge20'])} | {fmt(b['edge60'])} | {pct(b['abs_pre'])} | {pct(b['abs_post20'])} | "
                     f"{pct(b['from_high'], 'median')} | {gap} |")
        L += ["", "같은 날 같은 방향은 한 번만 센 결과 (여러 증권사가 몰려 바꾼 날을 겹쳐 세지 않게):", "",
              "| 구분 | 사건 수 | 전 60일 | 발표 당일 | 후 20일 | 후 60일 | 후 20일 고유 |", "|---|---|---|---|---|---|---|"]
        for kind in ("하향", "상향"):
            c = r["clustered"][kind]
            n = (c["pre"] or c["day0"] or {}).get("n", 0)
            L.append(f"| {kind} | {n} | {fmt(c['pre'])} | {fmt(c['day0'])} | {fmt(c['post20'])} | {fmt(c['post60'])} | {fmt(c['edge20'])} |")
        for name, rr in (r.get("rules") or {}).items():
            e, a = rr["edge20"], rr["abs_post20"]
            L.append(f"- 규칙 후보 · {name}: {e['n'] if e else 0}건, 후 20일 고유 {fmt(e)}, 절대 후 20일 {pct(a)} "
                     f"(절대 하락 비율 {a['neg_pct'] if a else '—'}%)")
        p = r.get("peak") or {}
        if p:
            L += ["", f"고점 {p['peak'][:4]}-{p['peak'][4:6]}-{p['peak'][6:]} ({p['peak_px']:,.0f}원) 전 6개월: "
                      f"상향 {p['ups_6m_before']}건 · 하향 {p['downs_6m_before']}건."]
            if p.get("first_cut"):
                L.append(f"고점 뒤 첫 하향: {p['first_cut'][:4]}-{p['first_cut'][4:6]}-{p['first_cut'][6:]} ({p['cut_broker']}), "
                         f"고점 대비 **{p['dd_at_cut']:+.1f}%** 빠진 뒤, 고점 후 {p['days_after_peak']}거래일.")
        b = r["by_kind"]["하향"]
        if b["pre"] and b["post20"]:
            pre, post = b["pre"]["mean"], b["post20"]["mean"]
            edge = (b["edge20"] or {}).get("mean")
            lag = "후행 성격이 뚜렷해요(내리기 전에 이미 크게 빠짐)" if pre < -5 else "발표 전 하락은 크지 않아요"
            info = ("목표가 하향 고유의 정보는 거의 없어요(비슷하게 빠진 아무 날과 차이 작음)" if edge is not None and abs(edge) < 2 else
                    "하향 뒤 비슷하게 빠진 아무 날보다 더 빠졌어요 → 정보도 조금 있어요" if edge is not None and edge <= -2 else
                    "하향 뒤 오히려 비슷한 날보다 나았어요 → 하향이 바닥 근처 신호였을 수 있어요" if edge is not None else
                    "비교 기준선을 만들 표본이 부족해요")
            L += ["", f"**한 줄 판정(하향):** 전 60일 {pre:+.1f}%p → 후 20일 {post:+.1f}%p"
                      + (f" (고유 {edge:+.1f}%p)" if edge is not None else "") + f" — {lag}. {info}."]
        L.append("")
    L += ["## 주의", "- 평균은 큰 사건 몇 개에 끌려가요. 중앙값·건수와 같이 보세요(json 에 있어요).",
          "- 발표일은 리포트 작성일 기준이라, 장중 배포 시점과 하루 어긋날 수 있어요.",
          "- 같은 증권사 직전 목표가가 기간 밖에 있으면 첫 리포트는 비교에서 빠져요.",
          "- 후 60일은 다음 리포트들과 겹쳐서 '그 리포트 하나의 효과'로 보면 안 돼요."]
    return "\n".join(L)


def main():
    codes = (os.environ.get("CODES") or "005930:삼성전자,000660:SK하이닉스").split(",")
    if codes[0].strip().upper().startswith("TOP"):          # TOP20 → 코스피 시가총액 상위 20 (우선주 제외)
        from pykrx import stock
        n = int(codes[0].strip()[3:] or TOP_N)
        for back in range(10):
            d = (datetime.now(KST) - timedelta(days=back)).strftime("%Y%m%d")
            cap = stock.get_market_cap(d, market="KOSPI")
            if len(cap) and cap["시가총액"].sum() > 0:
                break
        top = [t for t in cap.sort_values("시가총액", ascending=False).index if t.endswith("0")][:n]
        codes = [f"{t}:{stock.get_market_ticker_name(t)}" for t in top]
        print("대상:", ", ".join(codes))
    years = float(os.environ.get("YEARS") or 3)
    now = datetime.now(KST)
    since = (now - timedelta(days=int(years * 365))).strftime("%Y%m%d")
    os.makedirs(OUT_DIR, exist_ok=True)
    results, all_revs = [], {}
    for item in codes:
        code, _, name = item.strip().partition(":")
        print(f"[{name or code}]")
        path = os.path.join(OUT_DIR, f"reports_{code}.csv")
        reports = collect_hk(code, since, path)
        if not reports:                                  # 한경이 안 되면 네이버(옛 화면)를 한 번 더 시도
            reports = collect(code, since, path)
        if not reports:
            print("  리포트가 없어 건너뛰어요")
            continue
        start = (datetime.strptime(since, "%Y%m%d") - timedelta(days=140)).strftime("%Y%m%d")
        days, px, kx = prices(code, start, now.strftime("%Y%m%d"))
        res, revs = analyze(code, name or code, reports, days, px, kx)
        results.append(res)
        all_revs[code] = [{k: e.get(k) for k in ("date", "broker", "prev_tp", "tp", "chg", "kind") + KEYS} for e in revs]
        print(json.dumps(res["by_kind"]["하향"], ensure_ascii=False))
    if results:
        results.insert(0, pooled(all_revs, len(results)))
    if not results:
        print("분석할 리포트가 없어요 — 위 로그의 '목록을 못 읽었어요' 앞부분을 확인해 주세요")
        return
    with open(os.path.join(OUT_DIR, "target_price.json"), "w", encoding="utf-8") as f:
        json.dump({"since": since, "results": results, "events": all_revs}, f, ensure_ascii=False, indent=1)
    md = report(results, since)
    with open(os.path.join(OUT_DIR, "target_price.md"), "w", encoding="utf-8") as f:
        f.write(md)
    print(md)


if __name__ == "__main__":
    main()
