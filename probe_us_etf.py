import requests, re, time
UA={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36","Accept-Language":"en-US,en;q=0.9"}
s=requests.Session(); s.headers.update(UA)
def show(n,u,pat=r"Shares Outstanding",w=260):
    try:
        r=s.get(u,timeout=40); x=r.text; t=re.sub(r"\s+"," ",re.sub(r"<script.*?</script>|<[^>]+>"," ",x,flags=re.S))
        print("##",n,r.status_code,r.headers.get("content-type"),len(x),"| 첫머리:",repr(x[:130]))
        for m in list(re.finditer(pat,t,re.I))[:3]: print("   글:",t[max(0,m.start()-40):m.start()+w])
        for m in list(re.finditer(r"shares_?outstanding|sharesOutstanding",x,re.I))[:3]: print("   원문:",re.sub(r"\s+"," ",x[max(0,m.start()-60):m.start()+220]))
        return x
    except Exception as e: print("##",n,type(e).__name__)
    finally: time.sleep(1.5)
b="https://www.ishares.com/us/products/239681/ishares-msci-south-korea-etf"
x=show("iShares EWY 페이지",b)
if x:
    print("   내려받기 링크:",sorted(set(re.findall(r'[^"\' ]*(?:\.ajax|fileType)[^"\' ]*',x)))[:12])
    s.get(b+"?switchLocale=y&siteEntryPassthrough=true",timeout=40)
show("iShares EWY csv",b+"/1467271812596.ajax?fileType=csv&fileName=EWY_holdings&dataType=fund")
show("iShares EWY 통과",b+"?switchLocale=y&siteEntryPassthrough=true",r"Shares Outstanding|Net Assets of Fund")
show("Roundhill DRAM","https://www.roundhillinvestments.com/etf/dram/",r"Shares Outstanding|Net Assets|AUM")
show("stockanalysis IEMG","https://stockanalysis.com/etf/iemg/",r"Shares Out|Assets")
show("SSGA SPEM","https://www.ssga.com/us/en/intermediary/etfs/spdr-portfolio-emerging-markets-etf-spem")
show("Dimensional DFAE","https://www.dimensional.com/us-en/funds/dfae/emerging-markets-core-equity-2-etf",r"Net Assets|Shares")
