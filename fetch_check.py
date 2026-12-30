"""
사기 전 점검표 자료: 종목마다 최근 두 분기 영업이익·순이익(1년 전과 비교)과 다음 실적 발표 예상일.

- 이익: DART 다중회사 주요계정. 연결을 먼저 쓰고 없으면 별도. 사업보고서는 연간 숫자예요.
- 발표 예상일: 지난 13개월 '영업(잠정)실적' 공시 날짜에 1년을 더한 값. 확정된 날짜가 아니에요.

check.json: {"updated", "p": ["2026년 3분기", "2026년 2분기"], "s": {코드: {"o": [[이번 억, 1년 전 억], [..]], "e": 순이익(o 와 같은 모양), "n": "20270107"}}}
"""
import io
import json
import re
import sys
import time
import zipfile
from datetime import datetime, timedelta

import fetch_insider
from fetch_insider import KEY, KST, Slow, dart, listing

PATH = "check.json"
NAMES = {"영업이익": "o", "영업이익(손실)": "o", "당기순이익": "e", "당기순이익(손실)": "e"}
REPORTS = [("11013", "1분기", 5, 16), ("11012", "2분기", 8, 15), ("11014", "3분기", 11, 15), ("11011", "연간", 3, 31)]


def periods(now):
    """보고서 마감이 지난 것부터 최신 순서로. (사업연도, 보고서 코드, 이름)"""
    out = []
    for y in (now.year, now.year - 1):
        for code, name, m, d in REPORTS:
            due = datetime(y + (code == "11011"), m, d, tzinfo=KST)
            if due <= now:
                out.append((due, y, code, f"{y}년 {name}"))
    return [x[1:] for x in sorted(out, reverse=True)][:2]


def corp_codes():
    z = zipfile.ZipFile(io.BytesIO(dart("corpCode.xml")))
    x = z.read(z.namelist()[0]).decode("utf-8")
    out = {}
    for b in re.findall(r"<list>(.*?)</list>", x, re.S):
        s, c = re.search(r"<stock_code>\s*(\w{6})\s*</stock_code>", b), re.search(r"<corp_code>(\d+)</corp_code>", b)
        if s and c:
            out[s[1]] = c[1]
    return out


def eok(v):
    v = (v or "").replace(",", "").strip()
    return round(int(v) / 1e8, 1) if re.fullmatch(r"-?\d+", v) else None


def profits(corps, year, code):
    """{"o": {종목: [이번 영업이익, 1년 전]}, "e": {종목: [이번 순이익, 1년 전]}}"""
    got = {"o": {}, "e": {}}
    items = list(corps.items())
    for i in range(0, len(items), 100):
        d = json.loads(dart("fnlttMultiAcnt.json", corp_code=",".join(c for _, c in items[i:i + 100]), bsns_year=year, reprt_code=code))
        if d.get("status") not in ("000", "013"):
            raise RuntimeError(f"DART 오류 {d.get('status')}: {d.get('message')}")
        for r in d.get("list", []):
            k = NAMES.get(r["account_nm"].replace(" ", ""))
            if not k:
                continue
            a, b = eok(r.get("thstrm_amount")), eok(r.get("frmtrm_amount"))
            if a is not None and b is not None and (r["fs_div"] == "CFS" or r["stock_code"] not in got[k]):
                got[k][r["stock_code"]] = [a, b]
        time.sleep(0.2)
    return got


def next_dates(now):
    """{종목코드: 다음 발표 예상일}. 매달 매출을 공시하는 회사는 분기 실적과 섞여서 빼요."""
    today, seen = now.strftime("%Y%m%d"), {}
    end = now
    while end > now - timedelta(days=372):
        bgn = max(end - timedelta(days=85), now - timedelta(days=372))
        for r in listing(bgn_de=bgn.strftime("%Y%m%d"), end_de=end.strftime("%Y%m%d"), pblntf_detail_ty="I002"):
            c = r.get("stock_code", "").strip()
            if c and "(잠정)실적" in r["report_nm"] and not r["report_nm"].startswith("["):
                seen.setdefault(c, set()).add(r["rcept_dt"])
        end = bgn - timedelta(days=1)
    out = {}
    for c, ds in seen.items():
        if len({d[:6] for d in ds}) > 8:
            continue
        nx = [(datetime.strptime(d, "%Y%m%d") + timedelta(days=364)).strftime("%Y%m%d") for d in ds]   # 같은 요일
        nx = [d for d in nx if d >= today]
        if nx:
            out[c] = min(nx)
    for c in ("004170", "000720", "034020", "005930"):
        print("  확인", c, sorted(seen.get(c, [])), "→", out.get(c))
    return out


def old_dates(now):
    try:
        with open(PATH, encoding="utf-8") as f:
            return {c: x["n"] for c, x in json.load(f)["s"].items() if x.get("n", "") >= now.strftime("%Y%m%d")}
    except (OSError, ValueError, KeyError):
        return {}


def deadline(now):
    """다음에 나올 정기보고서의 마감일 (12월 결산 기준)"""
    ds = [datetime(now.year + k, m, d, tzinfo=KST) for k in (0, 1) for _, _, m, d in REPORTS]
    return min(x for x in ds if x >= now).strftime("%Y%m%d")


def age_hours(now):
    """지금 있는 check.json 이 몇 시간 전 것인지. 없으면 None."""
    try:
        with open(PATH, encoding="utf-8") as f:
            return (now - datetime.strptime(json.load(f)["updated"], "%Y-%m-%d %H:%M").replace(tzinfo=KST)).total_seconds() / 3600
    except (OSError, ValueError, KeyError):
        return None


def has_net():
    """순이익까지 들어 있는 파일인지"""
    with open(PATH, encoding="utf-8") as f:
        return any("e" in x for x in json.load(f)["s"].values())


def main():
    """분기에 몇 번만 바뀌는 자료라, 오늘 받은 것이 있으면 건너뛰고 DART 가 느리면 있던 자료를 그대로 써요."""
    old = age_hours(datetime.now(KST))
    if old is not None and old < 18 and has_net() and "--force" not in sys.argv:
        print(f"{old:.0f}시간 전에 받은 자료가 있어 건너뛰어요.")
        return
    fetch_insider.LIMIT = 10 * 60
    try:
        collect()
    except (Slow, RuntimeError) as e:
        if old is None or old > 24 * 7:
            raise
        print(f"::warning::DART 가 느리거나 응답이 없어 {old / 24:.1f}일 전 자료를 그대로 써요. ({e})")


def collect():
    if not KEY:
        sys.exit("DART_API_KEY 가 없어요")
    now = datetime.now(KST)
    with open("lookup.json", encoding="utf-8") as f:
        want = json.load(f)["stocks"]
    corps = {s: c for s, c in corp_codes().items() if s in want}
    ps = periods(now)
    print("회사 번호", len(corps), f"{time.time() - fetch_insider.START:.0f}초")
    got = [profits(corps, y, c) for y, c, _ in ps]
    print("이익", f"{time.time() - fetch_insider.START:.0f}초")
    due = deadline(now)
    try:
        nxt = next_dates(now)
    except (Slow, RuntimeError) as e:       # 이익은 받았으니 발표 예상일만 있던 것을 써요
        nxt = old_dates(now)
        print(f"::warning::발표 예상일은 있던 자료 {len(nxt)}개를 그대로 써요. ({e})")
    print("발표일", f"{time.time() - fetch_insider.START:.0f}초")
    if any(len(got[0][k]) + len(got[1][k]) < 1000 for k in "oe"):
        sys.exit("이익을 너무 적게 받아 저장하지 않아요")
    out = {}
    for s in want:
        x = {k: [g[k].get(s) for g in got] for k in "oe"}
        if s in nxt and nxt[s] <= due:      # 마감일보다 늦게 나오면 그 앞 분기 기록이 빠진 거예요
            x["n"] = nxt[s]
        if any(x["o"]) or any(x["e"]) or "n" in x:
            out[s] = x
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump({"updated": now.strftime("%Y-%m-%d %H:%M"), "p": [p[2] for p in ps], "due": due, "s": out}, f, ensure_ascii=False, separators=(",", ":"))
    print("저장", len(out), "종목 | 이익", [(len(g["o"]), len(g["e"])) for g in got], "| 발표일", len(nxt), "|", [p[2] for p in ps])


if __name__ == "__main__":
    main()
