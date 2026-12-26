import json, time
import numpy as np, pandas as pd
from pykrx import stock
def bd(d, prev=True): return stock.get_nearest_business_day_in_a_week(d, prev=prev)
idx = stock.get_index_ohlcv_by_date  
def ends(y):
    f=lambda a,b:[d.strftime("%Y%m%d") for d in stock.get_index_ohlcv_by_date(a,b,"1001").index]
    return f(f"{y-1}1215",f"{y-1}1231")[-1], f(f"{y}0115",f"{y}0131")[-1], f(f"{y}0320",f"{y}0331")[-1], f(f"{y}0615",f"{y}0630")[-1]
def close(d):
    df=stock.get_index_ohlcv_by_ticker(d,market="KOSPI"); time.sleep(1); return df["종가"][df["종가"]>0]
SKIP=("코스피","배당","200","100","50","대형","중형","소형","제조업","변동성","외국")
rows=[]; pb=[]
for y in range(2007,2027):
    try:
        e=ends(y); time.sleep(1); c=[close(d) for d in e]
        m=pd.concat(c,axis=1,keys=["d","j","m","q"]).dropna()
        k=m.loc["코스피"]; s=m[[not any(w in n for w in SKIP) for n in m.index]]
        r=pd.DataFrame({"jan":s.j/s.d-1,"fm":s.m/s.j-1,"q2":s.q/s.m-1,"fj":s.q/s.j-1})-pd.Series({"jan":k.j/k.d-1,"fm":k.m/k.j-1,"q2":k.q/k.m-1,"fj":k.q/k.j-1})
        r=r.sort_values("jan",ascending=False)
        for i,l in ((0,"1등"),(1,"2등"),(-2,"끝에서2"),(-1,"꼴등")): rows.append((y,l,r.index[i],len(r),*(r.iloc[i]*100).round(1)))
        rows.append((y,"순위상관","",len(r),round(r.jan.corr(r.fj,method="spearman"),2),0,0,0))
    except Exception as x: print(y,"업종 실패",type(x).__name__,x)
    try:
        f=stock.get_market_fundamental_by_ticker(e[0],market="KOSPI"); time.sleep(1)
        cap=stock.get_market_cap_by_ticker(e[0],market="KOSPI"); time.sleep(1)
        ch=stock.get_market_price_change_by_ticker(e[0],e[1],market="KOSPI"); time.sleep(1)
        cq=stock.get_market_price_change_by_ticker(e[0],e[2],market="KOSPI"); time.sleep(1)
        t=[x for x in cap["시가총액"].sort_values(ascending=False).index if x.endswith("0")][:200]
        d=pd.DataFrame({"pbr":f["PBR"],"per":f["PER"],"jan":ch["등락률"],"q1":cq["등락률"]}).reindex(t).dropna()
        o=[y]
        for v in("pbr","per"):
            x=d[d[v]>0].sort_values(v); n=max(len(x)//10,5)
            o+=[round(x.jan[:n].mean()-x.jan[-n:].mean(),1),round(x.q1[:n].mean()-x.q1[-n:].mean(),1)]
        pb.append(o)
    except Exception as x: print(y,"저평가 실패",type(x).__name__,x)
D=pd.DataFrame(rows,columns="y l n cnt jan fm q2 fj".split()); print(D[D.l!="순위상관"].to_string())
for l,g in D.groupby("l"):
    if l=="순위상관": print(l,"평균",g.jan.mean().round(2),"양수",(g.jan>0).sum(),"/",len(g)); continue
    for h,a in(("전체",g),("2026 제외",g[g.y<2026])): print(l,h,"초과 2~3월",a.fm.mean().round(1),"4~6월",a.q2.mean().round(1),"2~6월 평균",a.fj.mean().round(1),"중간",a.fj.median(),"이긴 해",(a.fj>0).sum(),"/",len(a))
P=pd.DataFrame(pb,columns=["y","PBR1월","PBR1분기","PER1월","PER1분기"]).set_index("y"); print(P.to_string()); print("평균",P.mean().round(1).to_dict(),"이긴해",(P>0).sum().to_dict(),len(P))
