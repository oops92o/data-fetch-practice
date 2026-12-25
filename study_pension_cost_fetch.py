"""연기금 평단 연구용 자료 받기: 2024-01부터 5거래일 묶음마다 연기금 매수·매도(수량·금액)와 종목별 보정 등락률.
KRX 부담을 줄이려고 하루씩이 아니라 5거래일씩 받아요. 연달아 실패하면 멈추고 받은 데까지 저장해요."""
import gzip, json, time
from pykrx import stock

START, END, PAUSE = "20240102", "20261224", 1.0


def tries(fn, least):
    for i in range(3):
        try:
            df = fn()
            if len(df) >= least:
                return df
            print("  행 수 부족", len(df))
        except Exception as e:
            print("  재시도", type(e).__name__, str(e)[:100])
        time.sleep(20 * (i + 1))
    return None


idx = stock.get_index_ohlcv_by_date(START, END, "1001")
days = [d.strftime("%Y%m%d") for d in idx[idx["종가"] > 0].index]
blocks = [days[i:i + 5] for i in range(0, len(days), 5)]
print(len(days), "거래일", len(blocks), "묶음")
out = []
for b in blocks:
    a, z = b[0], b[-1]
    f = tries(lambda: stock.get_market_net_purchases_of_equities(a, z, "ALL", "연기금"), 200)
    time.sleep(PAUSE)
    p = tries(lambda: stock.get_market_price_change_by_ticker(a, z, market="ALL"), 1500) if f is not None else None
    time.sleep(PAUSE)
    if f is None or p is None:
        print("멈춤", a); break
    if not out:
        print(list(f.columns), list(p.columns))
    out.append({"a": a, "z": z,
                "f": {t: [int(r["매수거래량"]), int(r["매수거래대금"]), int(r["매도거래량"]), int(r["매도거래대금"])] for t, r in f.iterrows()},
                "p": {t: [str(r["종목명"]), int(r["종가"]), round(float(r["등락률"]), 2), int(r["거래대금"])] for t, r in p.iterrows() if r["종가"] > 0}})
    if len(out) % 20 == 0:
        print(len(out), z, len(f), len(p))
with gzip.open("pension_blocks.json.gz", "wt", encoding="utf-8") as fh:
    json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
print("저장", len(out), "묶음")
