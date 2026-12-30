"""Fetch public TWSE/TPEx/SITCA bulk daily data only. No user or watchlist data."""
import csv, datetime as dt, io, json, math, pathlib, re, sys, urllib.request, subprocess
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from zoneinfo import ZoneInfo

ROOT=pathlib.Path(__file__).resolve().parent
FILE=ROOT/'market-data.json'
TODAY=dt.datetime.now(ZoneInfo('Asia/Taipei')).date().isoformat()
MARKET_URLS={'twse':'https://www.twse.com.tw/exchangeReport/STOCK_DAY_ALL?response=open_data','tpex':'https://www.tpex.org.tw/web/stock/aftertrading/otc_quotes_no1430/stk_wn1430_result.php?l=zh-tw&o=data&se=EW'}
PE_URLS={'twse':'https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?response=open_data','tpex':'https://www.tpex.org.tw/web/stock/aftertrading/peratio_analysis/pera_result.php?l=zh-tw&o=data'}
REVENUE_URLS={'twse':'https://openapi.twse.com.tw/v1/opendata/t187ap05_L','tpex':'https://mopsfin.twse.com.tw/opendata/t187ap05_O.csv'}
NAV_URL='https://www.sitca.org.tw/MemberK0000/F/03/nav.csv'
NAV_ISSUERS={'0050':('元大投信','https://www.yuantaetfs.com/tradeInfo/pcf/0050'), '00919':('群益投信','https://www.capitalfund.com.tw/etf/00919')}
NAV_CODES={'0050','00919','00687B'}
# Public source coverage is fixed; never determined by a visitor's local list.
FORECAST_SAMPLE_CODES=('2330','3037','2382','2356','8150')
FORECAST_YEAR=int(TODAY[:4])+(int(TODAY[5:7])>=10)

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
 buckets={};eps={};stats={}
 for r in csv_rows(text):
  try:d=iso(r[keys[0]])
  except (KeyError,ValueError):continue
  c=str(r.get(keys[1],'')).strip();v=num(r.get(keys[2]))
  if re.fullmatch(r'[1-9]\d{3}',c):
   row=buckets.setdefault(d,{})
   y=finite_num(r.get('殖利率(%)') if m=='twse' else r.get('殖利率'))
   pb=num(r.get('股價淨值比'))
   if y is not None and 0<=y<=100:stats.setdefault(d,{})[c]={'yield':round(y,2),'pb':pb}
   if v is not None and v<=1e5:
    row[c]=v
    cl=num(r.get('收盤價'))
    if m=='twse' and cl: eps.setdefault(d,{})[c]=cl/v
 if not buckets:raise ValueError('No PE rows')
 d=max(buckets);rows=buckets[d]
 if len(rows)<300:raise ValueError('Incomplete PE')
 return {'date':d,'rows':rows,'eps':eps.get(d,{}),'stats':stats.get(d,{})}

def finite_num(s):
 try:
  v=float(str(s).strip().replace(',',''))
  return v if math.isfinite(v) and abs(v)<1e15 else None
 except (TypeError,ValueError):return None

def parse_revenue(text):
 buckets={}
 source=json.loads(text) if text.lstrip().startswith('[') else csv_rows(text)
 for r in source:
  code=str(r.get('公司代號','')).strip()
  if not re.fullmatch(r'[1-9]\d{3}',code):continue
  raw=str(r.get('資料年月','')).strip()
  if not re.fullmatch(r'\d{5}',raw):continue
  try:
   period=dt.date(int(raw[:3])+1911,int(raw[3:]),1).isoformat()
   d=iso(r['出表日期'])
  except (ValueError,KeyError):continue
  if period>TODAY:continue
  yoy=finite_num(r.get('營業收入-去年同月增減(%)'))
  ytd=finite_num(r.get('累計營業收入-前期比較增減(%)'))
  # A zero or missing year-ago denominator must not be called a growth rate.
  if (finite_num(r.get('營業收入-去年當月營收')) or 0)<=0:yoy=None
  if (finite_num(r.get('累計營業收入-去年累計營收')) or 0)<=0:ytd=None
  if yoy is None or ytd is None:continue
  buckets.setdefault(period,{})[code]={'month':round(yoy,2),'ytd':round(ytd,2),'industry':str(r.get('產業別','')).strip()[:60],'date':d}
 if not buckets:raise ValueError('No revenue data')
 period=max(buckets)
 rows=buckets[period]
 if len(rows)<300:raise ValueError('Incomplete revenue data')
 return {'date':period,'rows':rows}

def parse_nav(text):
 out={}
 for r in csv_rows(text):
  c=str(r.get('受益憑證代號','')).strip()
  if not re.fullmatch(r'0\d{3,5}[A-Z]?',c) or r.get('幣別')!='TWD':continue
  try:d=iso(r['日期'])
  except (KeyError,ValueError):continue
  v=num(r.get('基金淨值'))
  if v and (c not in out or d>out[c]['date']):out[c]={'date':d,'value':v,'source':'投信投顧公會'}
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
def parse_public_forecast(code,html):
 if len(html)>4_000_000:raise ValueError('Forecast page too large')
 flat=re.sub(r'<(?:script|style)\b[^>]*>[\s\S]*?</(?:script|style)\s*>|<!--[^>]*?-->|<[^>]*>',' ',html,flags=re.I)
 flat=re.sub(r'\s+',' ',unescape(flat))
 m=re.search(r'FactSet\s*對於近年的預估\s*EPS\s*做出預估中位數\s*[：:]',flat,re.I)
 if not m:raise ValueError('No explicit public EPS forecast')
 before=flat[max(0,m.start()-200):m.start()]
 dates=list(re.finditer(r'(20\d{2})[\/-](\d{2})[\/-](\d{2})\s*更新',before))
 if not dates or not re.search(r'預估\s*EPS',before):raise ValueError('No forecast date')
 date=iso(''.join(dates[-1].groups()))
 for y,v in re.findall(r'(20\d{2}|\d{2})\s*年\s*([+-]?\d+(?:\.\d+)?|--)\s*元',flat[m.end():m.end()+340]):
  if int(y if len(y)==4 else '20'+y)!=FORECAST_YEAR:continue
  if v=='--':break
  eps=float(v)
  if math.isfinite(eps) and abs(eps)<=1e5:return {'year':FORECAST_YEAR,'date':date,'eps':eps,'source':'鉅亨網／FactSet（預估中位數）','url':'https://www.cnyes.com/twstock/'+code}
 raise ValueError('No usable forecast for this year')
# Public issuer pages. Only visible, positively weighted stock rows are retained.
ETF_HOLDING_URLS={
 '0050':'https://www.yuantaetfs.com/product/detail/0050/ratio',
 '0056':'https://www.yuantaetfs.com/product/detail/0056/ratio',
 '00646':'https://www.yuantaetfs.com/product/detail/00646/ratio',
 '00919':'https://www.capitalfund.com.tw/etf/product/detail/195/buyback',
}
def parse_etf_holdings(code,html):
 if code not in ETF_HOLDING_URLS or len(html)>10_000_000:raise ValueError('Unsupported or oversized ETF holdings')
 def flat(s):
  return re.sub(r'\s+',' ',unescape(re.sub(r'<[^>]+>',' ',s))).strip()
 if code=='00919':
  d=re.search(r'id="condition-date"[^>]*\bvalue="(\d{4}/\d{2}/\d{2})"',html)
  if not d:raise ValueError('No PCF date')
  effective=dt.date.fromisoformat(d.group(1).replace('/','-'))
  if effective>dt.date.fromisoformat(TODAY)+dt.timedelta(days=7):raise ValueError('Invalid PCF date')
  date=min(TODAY,effective.isoformat())
  section=html.split('class="pct-stock-table-tbody tbody"',1)[-1].split('class="tr-mobile hide-for-medium"',1)[0]
  rows=re.findall(r'<div[^>]*class="tr show-for-medium"[^>]*>\s*<div[^>]*class="th"[^>]*>\s*(\d{4})\s*</div>\s*<div[^>]*class="th"[^>]*>\s*([^<]+?)\s*</div>\s*<div[^>]*class="td"[^>]*>\s*(\d+(?:\.\d+)?)%\s*</div>',section)
  label='申購清單（部分股票）'
 else:
  section=re.search(r'基金權重-股票</h3>([\s\S]*?)(?:基金權重-期貨</h3>|基金權重-ETF</h3>|投資區域</h3>|集團成員)',html)
  if not section:raise ValueError('No stock weight section')
  txt=flat(section.group(1))
  d=re.search(r'(20\d{2}/\d{2}/\d{2})',txt)
  if not d:raise ValueError('No issuer date')
  date=iso(d.group(1));effective=None
  rows=re.findall(r'商品代碼\s+([A-Z0-9.]+(?:\s+[A-Z]{2})?)\s+商品名稱\s+(.+?)\s+商品數量\s+[\d,.]+\s+商品權重\s+(\d+(?:\.\d+)?)',txt)
  label='投信公布主要股票'
 out=[];seen=set()
 for ticker,name,pct in rows:
  ticker=ticker.strip();name=name.strip();pct=float(pct)
  if code=='00646':
   if not re.fullmatch(r'[A-Z0-9.]+ [A-Z]{2}',ticker):continue
   ticker='US:'+ticker.split()[0]
  elif not re.fullmatch(r'[1-9]\d{3}',ticker):continue
  if ticker in seen or not name or len(name)>80 or not 0<pct<=100:continue
  seen.add(ticker);out.append([ticker,name,round(pct,4)])
 if len(out)<3 or sum(x[2] for x in out)>100.5:raise ValueError('Incomplete or invalid public stock weights')
 result={'date':date,'rows':out,'label':label}
 if effective:result['effectiveDate']=effective.isoformat()
 return result


def main():
 data=json.loads(FILE.read_text()) if FILE.exists() else {'markets':{},'pe':{},'nav':{}}
 data.setdefault('forecast',{});data.setdefault('revenue',{});data.setdefault('etfHoldings',{})
 jobs=[('revenue',m,lambda m=m:parse_revenue(download(REVENUE_URLS[m]))) for m in REVENUE_URLS]+[('forecast',c,lambda c=c:parse_public_forecast(c,download('https://www.cnyes.com/twstock/'+c+'/summary/overview'))) for c in FORECAST_SAMPLE_CODES]+[('markets',m,lambda m=m:parse_market(m,download(MARKET_URLS[m]))) for m in MARKET_URLS]+[('pe',m,lambda m=m:parse_pe(m,download(PE_URLS[m]))) for m in PE_URLS]+[('nav','all',lambda:parse_nav(download(NAV_URL)))]+[('nav',c,lambda c=c:issuer_nav(c,download(NAV_ISSUERS[c][1]))) for c in NAV_ISSUERS]
 jobs += [('etfHoldings',c,lambda c=c:parse_etf_holdings(c,download(ETF_HOLDING_URLS[c]))) for c in ETF_HOLDING_URLS]
 successes=0
 with ThreadPoolExecutor(max_workers=7) as pool:
  futures=[(k,m,pool.submit(f)) for k,m,f in jobs]
  for k,m,f in futures:
   try:
    new=f.result()
    rows=new if m=='all' else {m:new}
    for key,n in rows.items():
     old=data[k].get(key,{})
     if (k=='forecast' and old.get('year')!=n.get('year')) or n['date']>=old.get('date',''):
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
 # Refresh independently dated official bulk financials, fixed public examples and overseas directory.
 try:
  subprocess.run(['node',str(ROOT/'refresh_extras.mjs')],cwd=ROOT,timeout=420,check=True)
 except Exception as e:print('Additional public data retained:',e,file=sys.stderr)
 if not successes:raise SystemExit('No market or PE source refreshed; preserved existing file')
if __name__=='__main__':main()
