"""Fetch public TWSE/TPEx/SITCA bulk daily data only. No user or watchlist data."""
import csv, datetime as dt, io, json, math, pathlib, re, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

ROOT=pathlib.Path(__file__).resolve().parent
FILE=ROOT/'market-data.json'
TODAY=dt.datetime.now(ZoneInfo('Asia/Taipei')).date().isoformat()
MARKET_URLS={'twse':'https://www.twse.com.tw/exchangeReport/STOCK_DAY_ALL?response=open_data','tpex':'https://www.tpex.org.tw/web/stock/aftertrading/otc_quotes_no1430/stk_wn1430_result.php?l=zh-tw&o=data&se=EW'}
PE_URLS={'twse':'https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?response=open_data','tpex':'https://www.tpex.org.tw/web/stock/aftertrading/peratio_analysis/pera_result.php?l=zh-tw&o=data'}
NAV_URL='https://www.sitca.org.tw/MemberK0000/F/03/nav.csv'
NAV_ISSUERS={'0050':('元大投信','https://www.yuantaetfs.com/tradeInfo/pcf/0050'), '00919':('群益投信','https://www.capitalfund.com.tw/etf/00919')}
NAV_CODES={'0050','00919','00687B'}
def download(url):
 req=urllib.request.Request(url,headers={'User-Agent':'Taiwan closing-price watch (public data; daily fetch)','Accept':'text/csv,text/html,*/*'})
 with urllib.request.urlopen(req,timeout=35) as r:
  return r.read(10_000_001).decode('utf-8-sig')
def iso(raw):
 s=str(raw or '').strip().replace('/','').replace('-','')
 if re.fullmatch(r'\d{7}',s): s=str(int(s[:3])+1911)+s[3:]
 if not re.fullmatch(r'\d{8}',s): raise ValueError('Invalid data date')
 d=dt.date(int(s[:4]),int(s[4:6]),int(s[6:])).isoformat()
 if d>TODAY: raise ValueError('Future data date')
 return d
def num(s):
 t=str(s or '').strip().replace(',','')
 if not re.fullmatch(r'\d+(?:\.\d+)?',t):return None
 x=float(t)
 return x if math.isfinite(x) and x>0 and x<1e7 else None
def csv_rows(text):
 return csv.DictReader(io.StringIO(text))
def parse_market(m,text):
 keys=('日期','證券代號','證券名稱','收盤價') if m=='twse' else ('資料日期','代號','名稱','收盤')
 buckets={}
 for r in csv_rows(text):
  try:d=iso(r[keys[0]])
  except (KeyError,ValueError):continue
  c=str(r.get(keys[1],'')).strip();n=str(r.get(keys[2],'')).strip();p=num(r.get(keys[3]))
  if re.fullmatch(r'\d{4,6}[A-Z]?',c) and n and p: buckets.setdefault(d,{})[c]=[c,n,p]
 if not buckets:raise ValueError('No market rows')
 d=max(buckets);rows=list(buckets[d].values())
 if len(rows)<300:raise ValueError('Incomplete market')
 return {'date':d,'rows':rows}
def parse_pe(m,text):
 keys=('日期','證券代號','本益比') if m=='twse' else ('資料日期','股票代號','本益比')
 buckets={};eps={}
 for r in csv_rows(text):
  try:d=iso(r[keys[0]])
  except (KeyError,ValueError):continue
  c=str(r.get(keys[1],'')).strip();v=num(r.get(keys[2]))
  if re.fullmatch(r'[1-9]\d{3}',c):
   row=buckets.setdefault(d,{})
   if v is not None and v<=1e5:
    row[c]=v
    cl=num(r.get('收盤價'))
    if m=='twse' and cl: eps.setdefault(d,{})[c]=cl/v
 if not buckets:raise ValueError('No PE rows')
 d=max(buckets);rows=buckets[d]
 if len(rows)<300:raise ValueError('Incomplete PE')
 return {'date':d,'rows':rows,'eps':eps.get(d,{})}
def parse_nav(text):
 out={}
 for r in csv_rows(text):
  c=str(r.get('受益憑證代號','')).strip()
  if c not in NAV_CODES or r.get('幣別')!='TWD':continue
  try:d=iso(r['日期'])
  except (KeyError,ValueError):continue
  v=num(r.get('基金淨值'))
  if v and (c not in out or d>out[c]['date']):out[c]={'date':d,'value':v}
 if not out:raise ValueError('No requested ETF NAV')
 return out
def issuer_nav(code,text):
 patterns={'0050':r'<h5[^>]*>\s*(\d{4}/\d{2}/\d{2})\s*</h5>\s*<h4[^>]*>\s*每受益權單位淨資產價值\(元\)\s*</h4>\s*<p[^>]*>\s*NTD\s+([\d.]+)\s*<','00919':r'<h6[^>]*>最新淨值</h6>\s*<div[^>]*>\s*([\d.]+)\s*<span[^>]*>\((\d{4}/\d{2}/\d{2})\)'}
 m=re.search(patterns[code],text)
 if not m:raise ValueError('No issuer NAV')
 d,v=m.groups() if code=='0050' else m.groups()[::-1]
 v=num(v)
 if not v:raise ValueError('Invalid issuer NAV')
 return {'date':iso(d),'value':v}
def main():
 data=json.loads(FILE.read_text()) if FILE.exists() else {'markets':{},'pe':{},'nav':{}}
 jobs=[('markets',m,lambda m=m:parse_market(m,download(MARKET_URLS[m]))) for m in MARKET_URLS]+[('pe',m,lambda m=m:parse_pe(m,download(PE_URLS[m]))) for m in PE_URLS]+[('nav','all',lambda:parse_nav(download(NAV_URL)))]+[('nav',c,lambda c=c:issuer_nav(c,download(NAV_ISSUERS[c][1]))) for c in NAV_ISSUERS]
 successes=0
 with ThreadPoolExecutor(max_workers=7) as pool:
  futures=[(k,m,pool.submit(f)) for k,m,f in jobs]
  for k,m,f in futures:
   try:
    new=f.result()
    rows=new if m=='all' else {m:new}
    for key,n in rows.items():
     old=data[k].get(key,{})
     if n['date']>=old.get('date',''):
      data[k][key]=n
      if k in ('markets','pe'):successes+=1
      print(k,key,n['date'],len(n.get('rows',[])) or n.get('value',0))
   except Exception as e:print(k,m,'unavailable:',e,file=sys.stderr)
 # Keep exact date-matched prior OTC EPS, rather than use mismatched close and PE.
 for m in ['twse','tpex']:
  if m not in data['markets'] or m not in data['pe']:continue
  q,p=data['markets'][m],data['pe'][m]
  if q['date']==p['date']:
   p['eps']={**p.get('eps',{}),**{code:cl/p['rows'][code] for code,name,cl in q['rows'] if code in p['rows'] and code not in p.get('eps',{})}}
 if not all(m in data['markets'] and m in data['pe'] for m in MARKET_URLS):
  raise SystemExit('No usable initial market/PE snapshots')
 FILE.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':'),sort_keys=True)+'\n')
 if not successes:raise SystemExit('No market or PE source refreshed; preserved existing file')
if __name__=='__main__':main()
