"""Descriptive, after the verdict: the same matches on Polymarket US with the same settings, and what global does around the fills.
Needs kalshi.py's fills.parquet in /var/tmp/kalshi_hedged."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from concurrent.futures import ProcessPoolExecutor
import numpy as np, pandas as pd
import budget as B, net as N, study as S
DIRS=[Path('/var/tmp/tri/first'),Path('/var/tmp/orderflow/esports')]
def day(a): return B.simulate_day(a,k=.03,lat=.25,rate=8,band=.01)[0]
def one(a):
    d,keep=a; ms=[m for m in N.load(d,'all',exchange_time=True) if m.cid in keep]
    by={}
    for m in ms: by.setdefault(int((m.start_ts-21600)//86400),[]).append(m)
    us=[r for v in by.values() for r in day(v)]
    f=pd.read_parquet('/var/tmp/kalshi_hedged/fills.parquet'); f=f[f.run=='the rule']; us=pd.DataFrame(us)
    out=[]
    for name,x in (('Kalshi',f),('Polymarket US',us)):
        g={m.cid:m.g for m in ms}; x=x[x.cid.isin(g)]
        for (c,t),y in x.groupby(['cid','team']):
            q=g[c][t]; ts=q.ts.to_numpy(float); mid=((q.bid.fillna(0)+q.ask.fillna(1))/2).to_numpy()
            z=y.copy(); z['venue']=name
            for h in (-5,0,5,60): z[f'g{h}']=mid[np.clip(np.searchsorted(ts,y.ts.to_numpy()+h,side='right')-1,0,None)]
            out.append(z)
    return pd.concat(out)
if __name__=='__main__':
    keep=set(pd.concat([pd.read_csv(d/'links.csv.gz') for d in DIRS]).cid)
    fk=pd.read_parquet('/var/tmp/kalshi_hedged/fills.parquet'); keep=set(fk.cid)
    with ProcessPoolExecutor(2) as ex: d=pd.concat(ex.map(one,[(x,keep) for x in DIRS]))
    for v,x in d.groupby('venue'):
        w=x.contracts; a=lambda c:np.average(100*(x[c]-x.price),weights=w)
        print(f"{v:14} {x.cid.nunique()} matches {w.sum():,.0f} contracts held {S.pct(S.q(x,'payout'))}; price paid vs global, cents: 5s before {a('g-5'):+.2f}, at fill {a('g0'):+.2f}, 5s after {a('g5'):+.2f}, 60s {a('g60'):+.2f}, 5 min {a('m300'):+.2f}, result {a('payout'):+.2f}")
