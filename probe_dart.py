import os,io,json,zipfile,re,urllib.request,urllib.parse,collections,time
import dart_detail as D
K=os.environ["DART_API_KEY"]
def api(p,**q):
    q["crtfc_key"]=K
    try:
        with urllib.request.urlopen("https://opendart.fss.or.kr/api/"+p+"?"+urllib.parse.urlencode(q),timeout=40) as r: return r.read()
    except Exception as e: print("실패",p,type(e).__name__); return b"{}"
J=lambda p,**q: json.loads(api(p,**q))
for dt in ("D002","D001"):
    a=J("list.json",bgn_de="20261228",end_de="20261229",pblntf_detail_ty=dt,page_count=100); print(dt,a.get("status"),a.get("message"),"전체",a.get("total_count"),a.get("total_page"),collections.Counter(x["corp_cls"] for x in a.get("list",[])),collections.Counter(re.sub(r"\s+"," ",x["report_nm"]) for x in a.get("list",[])).most_common(4))
    if dt=="D002":
        n=0;why=collections.Counter()
        for x in [x for x in a.get("list",[]) if x["corp_cls"] in "YK"][:45]:
            b=api("document.xml",rcept_no=x["rcept_no"])
            try:
                z=zipfile.ZipFile(io.BytesIO(b)); raw=z.read(z.namelist()[0]); 
                try:t=raw.decode("utf-8")
                except UnicodeDecodeError:t=raw.decode("cp949","ignore")
                c=D.to_cells(t); hit=[i for i,v in enumerate(c) if re.search(r"\([+-]\)\s*$",v)]
                for i in hit: why[c[i]]+=1
                if n<3 and any("장내매" in c[i] for i in hit):
                    n+=1; i=next(i for i in hit if "장내매" in c[i]); print("--",x["corp_name"],x["flr_nm"],x["rcept_no"],"칸",len(c)); print(c[:60]); print("변동:",c[i-12:i+18])
            except Exception as e: print(x["corp_name"],type(e).__name__,b[:80])
            time.sleep(.1)
        print(why)
z=zipfile.ZipFile(io.BytesIO(api("corpCode.xml"))); x=z.read(z.namelist()[0]).decode("utf-8"); M={s:c for c,s in re.findall(r"<corp_code>(\d+)</corp_code>.*?<stock_code>(\d{6})</stock_code>",x,re.S)}; print("종목코드 연결",len(M),M.get("005930"))
t=["005930","009150","011170","034020","105560","098460"]
for rc in("11014",):
    a=J("fnlttMultiAcnt.json",corp_code=",".join(M[c] for c in t if c in M),bsns_year="2026",reprt_code=rc); print(rc,a.get("status"),a.get("message"),len(a.get("list",[])))
    for y in a.get("list",[]):
        if "영업이익" in y["account_nm"] or y["account_nm"]=="매출액": print({k:y.get(k) for k in("stock_code","fs_div","account_nm","thstrm_dt","thstrm_amount","thstrm_add_amount","frmtrm_dt","frmtrm_amount","frmtrm_add_amount")})
a=J("list.json",bgn_de="20260105",end_de="20260331",pblntf_detail_ty="I002",page_count=100); print("공정공시",a.get("total_count"),a.get("total_page"),collections.Counter(re.sub(r"\s+"," ",x["report_nm"]) for x in a.get("list",[])).most_common(6))
