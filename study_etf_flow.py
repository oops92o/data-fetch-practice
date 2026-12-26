"""테마 ETF 자금 유입(좌수 변화 × 가격)과 주가의 앞뒤 관계를 봐요. 2024-01 ~ 2026-12, 주간."""
import time, re
import numpy as np, pandas as pd
from pykrx import stock
from pykrx.website.krx.etx import core
F=[getattr(core,n) for n in dir(core) if "전종목시세" in n and "ETF" in n][0]
days=[d for d in stock.get_index_ohlcv_by_date("20240102","20261224","1001").index]
s=pd.Series(days,index=pd.DatetimeIndex(days)); weeks=[x for x in s.groupby(s.index.to_period("W")).last()]
rows=[];first=True
for d in weeks:
    ds=d.strftime("%Y%m%d")
    for a in range(3):
        try:
            x=F().fetch(ds); break
        except Exception as e:
            x=None; time.sleep(5)
    if x is None or not len(x): print("못받음",ds); continue
    if first: print(list(x.columns)); first=False
    x=x[["ISU_ABBRV","LIST_SHRS","TDD_CLSPRC","NAV"]].copy()
    for c in("LIST_SHRS","TDD_CLSPRC","NAV"): x[c]=pd.to_numeric(x[c].astype(str).str.replace(",",""),errors="coerce")
    x["d"]=d; rows.append(x); time.sleep(0.8)
A=pd.concat(rows); print("주",A.d.nunique(),"ETF",A.ISU_ABBRV.nunique())
TH={"반도체":"반도체","2차전지":"2차전지|배터리","전력기기":"전력","로봇":"로봇","조선":"조선","바이오":"바이오|헬스케어","원자력":"원자력|원전","방산":"방산|방위","화장품":"화장품|뷰티","배당·금융":"고배당|은행|증권|금융"}
BAD="미국|글로벌|차이나|중국|일본|나스닥|S&P|필라델피아|레버리지|인버스|2X|채권|혼합|커버드|선물|국채|합성|유럽|인도|아시아|테슬라|엔비디아|금융채|CD|KOFR|단일종목"
sh=A.pivot_table(index="d",columns="ISU_ABBRV",values="LIST_SHRS"); nv=A.pivot_table(index="d",columns="ISU_ABBRV",values="NAV")
FL,RT,AU={}, {}, {}
for t,p in TH.items():
    c=[n for n in sh if re.search(p,n) and not re.search(BAD,n)]
    r=nv[c].pct_change(fill_method=None); sr=sh[c].pct_change(fill_method=None)
    split=(r.abs()>.45)                          # 분할·병합 주는 빼요
    au=(sh[c]*nv[c]); fl=(sh[c].diff()*nv[c]).mask(split); r=r.mask(split)
    w=au.shift(1).where(r.notna()); RT[t]=(r*w).sum(axis=1)/w.sum(axis=1); FL[t]=fl.sum(axis=1); AU[t]=au.shift(1).sum(axis=1)
    print(t,len(c),"최근주 억",round(FL[t].iloc[-1]/1e8),"4주 억",round(FL[t].iloc[-4:].sum()/1e8),c[:6])
FL,RT,AU=map(pd.DataFrame,(FL,RT,AU)); RT=RT.where(AU>2e10); f=(FL/AU).where(AU>2e10)
LR=np.log1p(RT)
def pool(a,b):
    x=pd.concat([a.stack(),b.stack()],axis=1).dropna(); x=x.clip(x.quantile(.01),x.quantile(.99),axis=1); return round(x.iloc[:,0].rank().corr(x.iloc[:,1].rank()),2),len(x)
print("\n유입과 수익률의 관계 (순위상관, 10테마 합침)")
for k in(-4,-3,-2,-1,0,1,2,3,4): print(("%d주 전 수익"%-k if k<0 else "같은 주" if k==0 else "%d주 뒤 수익"%k),pool(f,LR.shift(-k)))
f4=(FL.rolling(4).sum()/AU.shift(3)).where(AU.shift(3)>2e10)
print("4주 유입 vs 직전4주(같은 기간) 수익",pool(f4,LR.rolling(4).sum()),"그 앞 4주 수익",pool(f4,LR.rolling(4).sum().shift(4)))
for h in(4,8,12): print("4주 유입 vs 뒤",h,"주 수익",pool(f4,LR.rolling(h).sum().shift(-h)))
EX=LR.sub(LR.mean(axis=1),axis=0)
print("\n4주 유입 강도별, 뒤 수익 (%): 평균 / 중간 / 오른 비율 / 테마평균 대비 평균 / 개수")
for h in(4,12):
    y=(np.expm1(LR.rolling(h).sum().shift(-h))*100); e=(EX.rolling(h).sum().shift(-h)*100)
    z=pd.concat([f4.stack(),y.stack(),e.stack()],axis=1,keys=["f","y","e"]).dropna(); z["q"]=pd.qcut(z.f,5,labels=["1유출","2","3","4","5유입"])
    for q,g in z.groupby("q",observed=True): print(h,"주",q,round(g.f.median()*100,1),"|",round(g.y.mean(),1),round(g.y.median(),1),round((g.y>0).mean()*100),round(g.e.mean(),1),len(g))
    for nm,m in(("2024~25",z.index.get_level_values(0)<"2026"),("2026",z.index.get_level_values(0)>="2026")):
        g=z[m]; print("  ",nm,"유입5 평균",round(g[g.q=="5유입"].y.mean(),1),"초과",round(g[g.q=="5유입"].e.mean(),1),"유출1",round(g[g.q=="1유출"].y.mean(),1),"초과",round(g[g.q=="1유출"].e.mean(),1))
print("\n테마별: 4주 유입 최고였던 주와 가격 고점 / 최고 유입 뒤 12주")
for t in FL:
    a=FL[t].rolling(4).sum(); i=a.idxmax(); p=np.exp(LR[t].cumsum()); j=p.idxmax(); k=p.index.get_loc(i); aft=p.iloc[min(k+12,len(p)-1)]/p.iloc[k]-1
    print(t,"유입최고",i.date(),round(a.max()/1e8),"억 | 가격고점",j.date(),"| 12주 뒤",round(aft*100),"%")
