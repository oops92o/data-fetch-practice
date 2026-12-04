"""
넥스트레이드(NXT) 프로그램매매를 받아 nxt.json 으로 저장합니다. (한국투자증권 Open API, 시세 조회만)

왜 필요한가
  pykrx 수급은 KRX 정규장만 집계해요. 12/4 낮 12시처럼 KRX만 보면 외국인 +2,609억인데
  NXT까지 넣으면 −1,112억으로 부호가 뒤집힌 날도 있어요.
  NXT는 투자자별(외국인) 수급을 따로 주지 않아서, 풀다 카드와 같은 방식으로 어림해요:
      외국인 전체(추정) ≈ KRX 외국인 현물 + NXT 프로그램 순매수
  프로그램매매의 대부분이 외국인이라 쓰는 근사예요. 정확한 외국인 숫자가 아니에요.

받는 것: 프로그램매매 종합현황(일별), 코스피, KRX(J)·NXT(NX) 두 가지. 단위는 백만 원 → 억 원으로 바꿔 저장.
시크릿: KIS_APP_KEY, KIS_APP_SECRET (계좌번호는 쓰지 않아요. 주문 기능도 없어요.)
키·토큰은 화면에 찍지 않아요.
"""

import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://openapi.koreainvestment.com:9443"    # 실전 도메인 (시세 조회만)
KST = timezone(timedelta(hours=9))
KEEP = 20                                             # 며칠치 남길지
MARKETS = {"krx": "J", "nxt": "NX"}
FIELDS = {"all": "whol_smtn_ntby_tr_pbmn", "arb": "arbt_smtn_ntby_tr_pbmn", "nonarb": "nabt_smtn_ntby_tr_pbmn"}


def _call(req):
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def token():
    body = {"grant_type": "client_credentials",
            "appkey": os.environ["KIS_APP_KEY"], "appsecret": os.environ["KIS_APP_SECRET"]}
    res = _call(urllib.request.Request(BASE + "/oauth2/tokenP", data=json.dumps(body).encode(),
                                       headers={"content-type": "application/json; charset=utf-8"}))
    if not res.get("access_token"):
        raise RuntimeError("토큰 발급 실패: " + str(res.get("error_description") or res.get("msg1")))
    return res["access_token"]


def program_daily(tok, market, d1, d2):
    q = f"FID_COND_MRKT_DIV_CODE={market}&FID_MRKT_CLS_CODE=K&FID_INPUT_DATE_1={d1}&FID_INPUT_DATE_2={d2}"
    res = _call(urllib.request.Request(BASE + "/uapi/domestic-stock/v1/quotations/comp-program-trade-daily?" + q,
                                       headers={"content-type": "application/json; charset=utf-8",
                                                "authorization": "Bearer " + tok,
                                                "appkey": os.environ["KIS_APP_KEY"],
                                                "appsecret": os.environ["KIS_APP_SECRET"],
                                                "tr_id": "FHPPG04600001", "custtype": "P", "tr_cont": ""}))
    if res.get("rt_cd") != "0":
        raise RuntimeError(f"{market} 조회 실패: {res.get('msg1')}")
    return res.get("output") or []


# ── 계산 (인터넷 없이 돌아가는 순수 계산) ──────────────────────────
def to_eok(v):
    try:
        return round(float(v) / 100, 1)       # 백만 원 → 억 원
    except (TypeError, ValueError):
        return None


def merge(raw):
    """raw = {"krx": [행...], "nxt": [행...]} → 날짜 오름차순 [{"date", "krx": {...}, "nxt": {...}}]"""
    days = {}
    for key, rows in raw.items():
        for r in rows:
            d = r.get("stck_bsop_date")
            if not d:
                continue
            days.setdefault(d, {"date": d})[key] = {k: to_eok(r.get(f)) for k, f in FIELDS.items()}
    out = [v for _, v in sorted(days.items()) if "krx" in v and "nxt" in v]
    return out[-KEEP:]


def main():
    if not os.environ.get("KIS_APP_KEY") or not os.environ.get("KIS_APP_SECRET"):
        print("KIS_APP_KEY / KIS_APP_SECRET 시크릿이 비어 있어요.")
        sys.exit(2)                           # 재시도해도 소용없는 실패
    now = datetime.now(KST)
    d1, d2 = (now - timedelta(days=40)).strftime("%Y%m%d"), now.strftime("%Y%m%d")
    tok = token()
    raw = {}
    for key, code in MARKETS.items():
        raw[key] = program_daily(tok, code, d1, d2)
        print(f"  받음: {key} {len(raw[key])}일치")
        time.sleep(1)
    days = merge(raw)
    if not days:
        raise RuntimeError("KRX·NXT 날짜가 맞는 자료가 없어요.")
    with open("nxt.json", "w", encoding="utf-8") as f:
        json.dump({"updated": now.strftime("%Y-%m-%d %H:%M"), "unit": "억 원", "days": days},
                  f, ensure_ascii=False, indent=1)
    t = days[-1]
    print("저장 완료:", t["date"], "· KRX 프로그램", t["krx"]["all"], "억 · NXT 프로그램", t["nxt"]["all"], "억")


if __name__ == "__main__":
    main()
