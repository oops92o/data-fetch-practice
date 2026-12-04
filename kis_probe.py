"""
한국투자증권 API 시험용 (한 번 돌려 보고 지울 파일이에요).
프로그램매매 종합현황(일별)을 KRX(J) · NXT(NX) · 통합(UN) 세 가지로 받아서 로그에 찍기만 합니다.
아무 파일도 저장하지 않고, 키·토큰은 절대 출력하지 않아요. 주문 기능은 없어요.
"""

import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://openapi.koreainvestment.com:9443"   # 실전 도메인 (시세 조회만 해요)
KST = timezone(timedelta(hours=9))


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def get(path, tr_id, params, token):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    req = urllib.request.Request(BASE + path + "?" + q, headers={
        "content-type": "application/json; charset=utf-8",
        "authorization": "Bearer " + token,
        "appkey": os.environ["KIS_APP_KEY"],
        "appsecret": os.environ["KIS_APP_SECRET"],
        "tr_id": tr_id, "custtype": "P", "tr_cont": "",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def main():
    if not os.environ.get("KIS_APP_KEY") or not os.environ.get("KIS_APP_SECRET"):
        sys.exit("KIS_APP_KEY / KIS_APP_SECRET 시크릿이 비어 있어요.")

    tok = post("/oauth2/tokenP", {"grant_type": "client_credentials",
                                  "appkey": os.environ["KIS_APP_KEY"],
                                  "appsecret": os.environ["KIS_APP_SECRET"]})
    token = tok.get("access_token")
    if not token:
        sys.exit("토큰 발급 실패: " + json.dumps({k: v for k, v in tok.items() if "token" not in k}, ensure_ascii=False))
    print("① 토큰 발급 OK (만료:", tok.get("access_token_token_expired"), ")")

    end = datetime.now(KST)
    d1, d2 = (end - timedelta(days=14)).strftime("%Y%m%d"), end.strftime("%Y%m%d")
    keys = ["stck_bsop_date", "whol_smtn_ntby_tr_pbmn", "arbt_smtn_ntby_tr_pbmn", "nabt_smtn_ntby_tr_pbmn",
            "whol_entm_ntby_tr_pbmn", "whol_onsl_ntby_tr_pbmn"]
    for mk in ("J", "NX", "UN"):
        time.sleep(1)
        res = get("/uapi/domestic-stock/v1/quotations/comp-program-trade-daily", "FHPPG04600001",
                  {"FID_COND_MRKT_DIV_CODE": mk, "FID_MRKT_CLS_CODE": "K",
                   "FID_INPUT_DATE_1": d1, "FID_INPUT_DATE_2": d2}, token)
        print(f"\n② 시장 {mk} · 코스피 · rt_cd={res.get('rt_cd')} msg={res.get('msg1')}")
        rows = res.get("output") or []
        if not rows:
            print("   (데이터 없음)", json.dumps({k: v for k, v in res.items() if k != "output"}, ensure_ascii=False))
            continue
        print("   받은 칸 이름:", ", ".join(sorted(rows[0].keys()))[:1500])
        print("   " + " | ".join(keys))
        for r in rows[:8]:
            print("   " + " | ".join(str(r.get(k, "-")) for k in keys))


if __name__ == "__main__":
    main()
