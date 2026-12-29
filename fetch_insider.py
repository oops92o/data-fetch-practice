"""
임원·대주주가 자기 회사 주식을 시장에서 사고판 기록을 모아요 (DART '임원·주요주주 특정증권등 소유상황보고서').

상여금·증여·신규 선임처럼 스스로 고른 매매가 아닌 것은 빼고, 장내매수·장내매도만 남겨요.
개인은 이름 대신 직위만 적어요(이름은 공시 원문에 있어요).

insider.json: {"updated", "from", "seen": 마지막으로 본 접수일, "s": {종목코드: [[접수번호, 누구, 순매수 주식 수, 금액(백만 원), 마지막 매매일], ...]}}
"""
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone

from dart_detail import to_cells

KST = timezone(timedelta(hours=9))
PATH = "insider.json"
KEEP_DAYS = 90
FIRST_DAYS = 30          # 처음에는 최근 30일만 받아요 (하루 100건쯤이라)
KEY = os.getenv("DART_API_KEY", "")


START = time.time()
LIMIT = None             # 정해 두면 이 시간(초)이 지난 뒤에는 DART 를 더 부르지 않아요


class Slow(RuntimeError):
    """DART 가 느려서 정해 둔 시간 안에 못 받은 경우"""


def dart(path, **q):
    """DART 를 한 번 불러요. 주소에 인증키가 들어 있어 오류는 종류만 적어요."""
    url = f"https://opendart.fss.or.kr/api/{path}?" + urllib.parse.urlencode({"crtfc_key": KEY, **q})
    for i in range(3):
        if LIMIT and time.time() - START > LIMIT:
            raise Slow(f"{LIMIT // 60}분을 넘겼어요")
        try:
            with urllib.request.urlopen(url, timeout=25 if LIMIT else 40) as r:
                return r.read()
        except Exception as e:
            err = type(e).__name__
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"DART 응답 없음: {path} {err}")


def listing(**q):
    rows, page = [], 1
    while True:
        d = json.loads(dart("list.json", page_no=page, page_count=100, **q))
        if d.get("status") == "013":
            return rows
        if d.get("status") != "000":
            raise RuntimeError(f"DART 오류 {d.get('status')}: {d.get('message')}")
        rows += d.get("list", [])
        if page >= int(d.get("total_page", 1)):
            return rows
        page += 1
        time.sleep(0.15)


def num(s):
    s = re.sub(r"[,\s원주]", "", s)
    return float(s) if re.fullmatch(r"-?\d+(\.\d+)?", s) else None


def parse(cells):
    """(누구, 순매수 주식 수, 금액, 마지막 매매일). 장내 매매가 없으면 None."""
    who = {}
    for i, c in enumerate(cells[:-1]):
        if c in ("보고자 구분", "직위명", "주요주주", "보고자 :") and c not in who:
            who[c] = cells[i + 1]
    person = "개인" in who.get("보고자 구분", "개인")
    big = "주주" in who.get("주요주주", "")
    title = who.get("직위명", "-")
    if person:
        name = (title if title != "-" else "") + (" · 대주주" if big and title != "-" else "대주주" if big else "")
        name = name or "임원"
    else:
        name = who.get("보고자 :", "법인 주주")
    shares = amount = 0.0
    last = ""
    for i, c in enumerate(cells):
        if not re.fullmatch(r"장내매[수도]\s*\([+-]\)", c) or i + 6 >= len(cells):
            continue
        d = re.match(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})", cells[i + 1])
        n, px = num(cells[i + 4]), num(cells[i + 6])
        if not d or n is None or "주" not in cells[i + 2]:
            continue
        n = abs(n) if "매수" in c else -abs(n)
        shares += n
        amount += n * (px or 0)
        last = max(last, "%s%02d%02d" % (d[1], int(d[2]), int(d[3])))
    return (name[:24], int(shares), amount, last) if last and shares else None


def sane(shares, amount, close):
    """보고서 단가 칸에 총액을 적거나 비워 둔 경우가 있어요. 지금 주가와 3배 넘게 다르면 지금 주가로 어림해요."""
    px = amount / shares if shares else 0
    return amount if not close or close / 3 <= px <= close * 3 else shares * close


def closes():
    try:
        with open("lookup.json", encoding="utf-8") as f:
            return {c: s["c"][-1] for c, s in json.load(f)["stocks"].items() if s.get("c")}
    except (OSError, ValueError, KeyError):
        return {}


def document(no):
    z = zipfile.ZipFile(io.BytesIO(dart("document.xml", rcept_no=no)))
    raw = z.read(z.namelist()[0])
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp949", "ignore")


def main():
    if not KEY:
        sys.exit("DART_API_KEY 가 없어요")
    now = datetime.now(KST)
    try:
        with open(PATH, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {"s": {}, "done": []}
    start = st.get("seen") or (now - timedelta(days=FIRST_DAYS)).strftime("%Y%m%d")
    st.setdefault("from", start)
    done = set(st.get("done", []))         # 마지막으로 본 날의 접수번호 (같은 날 다시 받을 때 겹치지 않게)
    rows = [r for r in listing(bgn_de=start, end_de=now.strftime("%Y%m%d"), pblntf_detail_ty="D002")
            if r["corp_cls"] in "YK" and r.get("stock_code", "").strip() and not r["report_nm"].startswith("[")
            and "임원" in r["report_nm"] and r["rcept_no"] not in done]
    print("새 보고서", len(rows), "건", start, "부터")
    hit = bad = 0
    px = closes()
    for r in sorted(rows, key=lambda r: r["rcept_no"]):
        try:
            p = parse(to_cells(document(r["rcept_no"])))
        except Exception as e:             # 한 건을 못 읽어도 나머지는 계속해요
            bad += 1
            print("  못 읽음:", r["rcept_no"], type(e).__name__)
            continue
        if p:
            hit += 1
            who, sh, amt, day = p
            amt = sane(sh, amt, px.get(r["stock_code"]))
            st["s"].setdefault(r["stock_code"], []).append([r["rcept_no"], who, sh, round(amt / 1e6), day])
        time.sleep(0.1)
    if rows and bad > len(rows) / 2:
        sys.exit("절반 넘게 못 읽어서 저장하지 않아요. 다음 실행이 다시 해요.")
    cut = (now - timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    st["s"] = {c: v for c, v in ((c, [x for x in v if x[0][:8] >= cut]) for c, v in st["s"].items()) if v}
    st["from"] = max(st["from"], cut)
    if rows:
        st["seen"] = max(r["rcept_dt"] for r in rows)
        same = {r["rcept_no"] for r in rows if r["rcept_dt"] == st["seen"]}
        st["done"] = sorted(same | {n for n in done if n[:8] == st["seen"]})
    st["updated"] = now.strftime("%Y-%m-%d %H:%M")
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, separators=(",", ":"))
    print("장내 매매", hit, "건, 못 읽음", bad, "건, 종목", len(st["s"]))


if __name__ == "__main__":
    main()
