// GitHub Actions only: canonical public market universe; no visitor records,
// watch lists or personal notes are accepted, logged, or retrieved.
import {readFile,writeFile,rename} from 'node:fs/promises';
import {fetchIndustries,officialBulk,officialBulkResult,fetchFundamentals,fetchAnnual,fetchPublicForecast,fetchForeignDirectory,refreshForeign,fetchPE,fetchMarket} from './public-data.mjs';
const path=new URL('./market-data.json',import.meta.url);
const data=JSON.parse(await readFile(path,'utf8'));
const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Taipei',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
const year=Number(today.slice(0,4))+(Number(today.slice(5,7))>=10?1:0);
const dateOK=d=>typeof d==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(d)&&d<=today;
const obj=x=>x&&typeof x==='object'&&!Array.isArray(x);
const checkpoint=async()=>{const tmp=new URL('./market-data.json.tmp',import.meta.url);await writeFile(tmp,JSON.stringify(data)+'\n');await rename(tmp,path);};
const isolated=async (fn)=>{try{return await fn()}catch(e){console.warn(String(e.message||e).slice(0,160));return null}};
const group=async (rows,parallel,fn)=>{for(let i=0;i<rows.length;i+=parallel)await Promise.allSettled(rows.slice(i,i+parallel).map(fn))};
data.financial??={};data.annual??={};data.foreign??={};data.forecast??={};
function mergeFinancial(code,next){
 if(!obj(next))return;
 const previous=data.financial[code]||{},out={...previous};
 for(const key of ['book','quality','revenue','officialQuarter','ttm','pe','pb']){
  const item=next[key],prev=previous[key];const d=item?.date||item?.end,priorDate=prev?.date||prev?.end||'';
  if(obj(item)&&dateOK(d)&&d>=priorDate)out[key]={...(priorDate===d?prev:{}),...Object.fromEntries(Object.entries(item).filter(([,v])=>v!=null))};
 }
 if(next.period&&dateOK(next.period.date)&&next.period.date>=(previous.period?.date||'')){
  out.period={...(next.period.date===previous.period?.date?previous.period:{}),...Object.fromEntries(Object.entries(next.period).filter(([,v])=>v!=null))};
 }
 for(const key of ['dividends','earningsDividends'])if(obj(next[key]))out[key]={...(previous[key]||{}),...next[key]};
 if(Object.keys(out).length)data.financial[code]=out;
}
function mergeAnnual(code,next){
 if(!obj(next))return;
 const p=data.annual[code]||{},r=next.result,old=p.result,basis=next.basisDate||p.basisDate||'';
 // A newer split / share basis warning invalidates older unchecked data.
 if(next.status==='basis-change'&&basis&&basis!==(p.basisDate||'')){
  data.annual[code]={...next,basisDate:basis};return;
 }
 if(!r){if(!old&&next.reason)data.annual[code]={...next,basisDate:basis};return;}
 if(!Number.isInteger(r.year)||r.year>=Number(today.slice(0,4))||!Array.isArray(r.eps)||r.eps.length<3||r.eps.length>5||!r.eps.every(Number.isFinite))return;
 if(old&&old.year>r.year)return;
 if(old?.verified&&!r.verified&&old.year===r.year)return;
 data.annual[code]={...next,basisDate:basis};
}
function mergeForeign(code,next){
 const p=data.foreign[code]||{},out={...p};
 for(const k of ['nav','index'])if(dateOK(next?.[k]?.date)&&next[k].date>=(p[k]?.date||''))out[k]=next[k];
 if(Object.keys(out).length)data.foreign[code]=out;
}
const bulk=await Promise.all(['twse','tpex'].map(async m=>[m,await isolated(()=>officialBulk(m))]));
for(const [m,raw] of bulk){
 if(!raw)continue;
 const codes=new Set(Object.values(raw).flatMap(rows=>rows.map(r=>String(r['公司代號']??r.SecuritiesCompanyCode??'').trim())).filter(c=>/^[1-9]\d{3}$/.test(c)));
 for(const c of codes)mergeFinancial(c,officialBulkResult(c,raw,today,m));
 console.log('Official bulk financials',m,codes.size);
}
await Promise.all(['twse','tpex'].map(async m=>{
 const [market,pe]=await Promise.all([isolated(()=>fetchMarket(m)),isolated(()=>fetchPE(m))]);
 if(dateOK(market?.date)&&market.rows?.length>=300&&market.date>=(data.markets[m]?.date||''))data.markets[m]=market;
 if(dateOK(pe?.date)&&Object.keys(pe.rows||{}).length>=300&&pe.date>=(data.pe[m]?.date||''))data.pe[m]={...(pe.date===data.pe[m]?.date?data.pe[m]:{}),...pe};
 // Legacy snapshot contains P/B and yield in stats; new app expects separate maps.
 const p=data.pe[m];if(p?.stats){p.pbr={...Object.fromEntries(Object.entries(p.stats).filter(([,v])=>v.pb>0).map(([c,v])=>[c,v.pb])),...(p.pbr||{})};p.yields={...Object.fromEntries(Object.entries(p.stats).filter(([,v])=>Number.isFinite(v.yield)).map(([c,v])=>[c,v.yield])),...(p.yields||{})};}
}));
const [industry,foreign]=await Promise.all([isolated(fetchIndustries),isolated(fetchForeignDirectory)]);
if(industry)data.industries=industry;
if(foreign)data.foreignDirectory=foreign;
for(const code of Object.keys(foreign||data.foreignDirectory||{})){
 const n=data.nav?.[code];
 if(n?.source==='投信投顧公會'&&n.value>0)mergeForeign(code,{nav:{value:n.value,date:n.date,source:'投信投顧公會'}});
}
await checkpoint();
console.log('Global snapshots:',Object.keys(data.financial).length,'foreign NAV',Object.values(data.foreign).filter(x=>x.nav).length);
// Fixed public analysis sample plus a slow, deterministic rotation from the
// entire ordinary listed/OTC stock universe. Budget is bounded per run.
// The rotation is independent of any visitor's saved holdings.
const samples=['2002','2105','2327','2330','2356','2382','2412','2534','2610','2838','3033','3037','3045','4904','5007','6207','6226','8150'];
const universe=[...new Set(Object.values(data.markets).flatMap(m=>m.rows.map(row=>row[0])).filter(c=>/^[1-9]\d{3}$/.test(c)))].sort();
const cursor=(Number(data.rotationCursor)||0)%Math.max(universe.length,1);
const rotation=universe.slice(cursor,cursor+12);data.rotationCursor=(cursor+12)%Math.max(universe.length,1);
const codes=[...new Set([...samples,...rotation])];
const forecastCodes=['2327','2330','2356','2382','3037','8150'];
const tasks=[
 group(codes,3,async code=>{const r=await isolated(()=>fetchFundamentals(code));if(r?.result)mergeFinancial(code,r.result)}),
 group(codes,2,async code=>{const r=await isolated(()=>fetchAnnual(code));if(r)mergeAnnual(code,r)}),
 group(forecastCodes,2,async code=>{const r=await isolated(()=>fetchPublicForecast(code,year));if(r?.result&&dateOK(r.result.date)&&(!data.forecast[code]||data.forecast[code].year!==year||r.result.date>=data.forecast[code].date))data.forecast[code]=r.result}),
 group(['00646','00662','00661','009829','009833','00735','009828','009826'],2,async code=>{const r=await isolated(()=>refreshForeign(code));if(r)mergeForeign(code,r)})
];
await Promise.allSettled(tasks);
data.extraUpdated=today;
await checkpoint();
console.log('Published snapshot ready:',Object.keys(data.financial).length,Object.keys(data.annual).length,Object.keys(data.foreign).length);
