import requests, re, csv, io, time
import yfinance as yf
UA={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"}
print("== 야후: 주식 수·순자산")
for t in "EWY IEMG AAXJ EEM SCHF DRAM AVES AVEM DFAE DFEM XSOE VSS VXUS VEA FLKR URA SPEM EMXC KORU".split():
    try:
        k=yf.Ticker(t); i=k.info
        try: s=k.get_shares_full(start="2026-12-01"); h=(len(s),[(str(d.date()),int(v)) for d,v in s.tail(3).items()]) if s is not None else None
        except Exception as e: h=type(e).__name__
        print(t,"shares",i.get("sharesOutstanding"),"aum",i.get("totalAssets") or i.get("netAssets"),"nav",i.get("navPrice"),"기록",h)
    except Exception as e: print(t,type(e).__name__)
    time.sleep(.5)
print("== iShares 보유 명세")
for t,p in {"EWY":"239681/ishares-msci-south-korea-etf","IEMG":"244050/ishares-core-msci-emerging-markets-etf","AAXJ":"239601/ishares-msci-all-country-asia-ex-japan-etf","EEM":"239637/ishares-msci-emerging-markets-etf","EMXC":"288504/ishares-msci-emerging-markets-ex-china-etf"}.items():
    for d in ("","&asOfDate=20261222","&asOfDate=20260901"):
        u=f"https://www.ishares.com/us/products/{p}/1467271812596.ajax?fileType=csv&fileName={t}_holdings&dataType=fund{d}"
        try:
            r=requests.get(u,headers=UA,timeout=40); x=r.text.lstrip("\ufeff"); L=x.splitlines()
            asof=next((l for l in L[:12] if "as of" in l.lower()),"")[:60]; so=next((l for l in L[:12] if "Shares Outstanding" in l),"")[:60]
            hi=next((n for n,l in enumerate(L[:20]) if l.startswith(("Ticker","\"Ticker"))),None); kr=None
            if hi is not None:
                rows=list(csv.DictReader(io.StringIO("\n".join(L[hi:])))); kr=round(sum(float((q.get("Weight (%)") or "0").replace(",","")) for q in rows if q.get("Location") and "Korea" in q["Location"]),2)
            print(t,d,r.status_code,asof,"|",so,"| 한국%",kr)
        except Exception as e: print(t,d,type(e).__name__)
        time.sleep(1)
print("== 다른 운용사 페이지")
for n,u in {"Roundhill DRAM":"https://www.roundhillinvestments.com/etf/dram/","Avantis":"https://www.avantisinvestors.com/avantis-investments/avantis-emerging-markets-value-etf/","WisdomTree":"https://www.wisdomtree.com/investments/etfs/equity/xsoe","Schwab":"https://www.schwabassetmanagement.com/products/schf","Dimensional":"https://www.dimensional.com/us-en/funds/dfae/emerging-markets-core-equity-2-etf","Vanguard":"https://investor.vanguard.com/investment-products/etfs/profile/api/VXUS/profile","GlobalX":"https://www.globalxetfs.com/funds/ura"}.items():
    try:
        r=requests.get(u,headers=UA,timeout=30); m=re.search(r"Shares Outstanding.{0,250}",re.sub(r"<[^>]+>"," ",r.text),re.S|re.I)
        print(n,r.status_code,len(r.text),re.sub(r"\s+"," ",m.group(0))[:140] if m else "주식 수 안 보임")
    except Exception as e: print(n,type(e).__name__)
