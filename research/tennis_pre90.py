"""Pre-match 90-97c tennis favourites: why the dollar-weighted edge is informed flow (Nov 15 2026).
Run from the repo root: python research/tennis_pre90.py   (reads /var/tmp/lag_tennis from sport_links.py + ktrades_par.py)"""
import sqlite3, numpy as np, pandas as pd
pd.set_option("display.width", 220)
S="/var/tmp/lag_tennis"
SPLIT = pd.Timestamp("2026-10-13 14:24", tz="UTC").timestamp()
L=pd.read_parquet(f"{S}/links.parquet"); L=L[L.agree].reset_index(drop=True)
con=sqlite3.connect("copytrade_tennis.db")
st=pd.read_sql("select condition_id,start_ts from poly_matches",con).set_index("condition_id").start_ts
L["start_ts"]=L.condition_id.map(st)
side=pd.concat([L[["condition_id","ticker0","poly_winner","start_ts","event_ticker"]].rename(columns={"ticker0":"ticker"}).assign(i=0),
                L[["condition_id","ticker1","poly_winner","start_ts","event_ticker"]].rename(columns={"ticker1":"ticker"}).assign(i=1)])
k=pd.read_parquet(f"{S}/kalshi_trades.parquet").merge(side,on="ticker")
yes=k.taker_side=="yes"
k["j"]=np.where(yes,k.i,1-k.i); k["a"]=np.where(yes,k.yes_price,1-k.yes_price)
k["won"]=(k.j==k.poly_winner).astype(int)
inplay_any=k[k.ts>=k.start_ts].groupby("condition_id").size()
last_ts=k.groupby("condition_id").ts.max()
d=k[(k.ts<k.start_ts)&(k.a>0.9)&(k.a<=0.97)].copy()
d["n"]=d["count"].clip(upper=100); d["usd"]=d.n*(d.a+0.07*d.a*(1-d.a)); d["pnl"]=d.n*d.won-d.usd
d["mins_before"]=(d.start_ts-d.ts)/60
d["has_inplay"]=d.condition_id.map(inplay_any).fillna(0)>100
d["tour"]=d.event_ticker.str.split("-").str[0]
def s(x):
    g=x.groupby("condition_id").agg(pnl=("pnl","sum"),usd=("usd","sum"))
    return pd.Series({"matches":len(g),"usd":g.usd.sum(),"ROI":g.pnl.sum()/g.usd.sum(),"t":g.pnl.mean()/(g.pnl.std()/np.sqrt(len(g))),
                      "win%":x.groupby("condition_id").won.mean().mean(),"avg px":np.average(x.a,weights=x.n),
                      "lost matches":int((g.pnl<0).sum())})
print("all:"); print(s(d).round(3).to_string())
print("\nby whether the match traded in-play (>100 in-play prints) [walkover/retirement check]:"); print(d.groupby("has_inplay").apply(s,include_groups=False).round(3))
print("\nby minutes before scheduled start:"); print(d.groupby(pd.cut(d.mins_before,[0,15,60,180,720,1e6])).apply(s,include_groups=False).round(3))
print("\nby tour:"); print(d.groupby("tour").apply(s,include_groups=False).round(3))
print("\nby price:"); print(d.groupby(pd.cut(d.a,[.9,.93,.95,.97])).apply(s,include_groups=False).round(3))
g=d.groupby("condition_id").agg(pnl=("pnl","sum"),usd=("usd","sum"))
print("\ntop 5 matches share of profit:", round(g.pnl.nlargest(5).sum()/g.pnl.sum(),3), " dollars/day:", round(g.usd.sum()/63,0), "pnl/day", round(g.pnl.sum()/63,1))
# price of the favourite side's last pre-match print vs first in-play print
pd.set_option("display.max_columns", 20)
print("\n=== equal weight: one 1-contract buy per match, at its FIRST pre-match print priced 90-97c ===")
first=d.sort_values("ts").groupby("condition_id").first()
cost=first.a+0.07*first.a*(1-first.a); r=first.won/cost-1
for name,m in (("all",r.index==r.index),("train",first.start_ts<SPLIT),("test",first.start_ts>=SPLIT)):
    x=r[m]; print(f"{name}: matches {len(x)}, win {first.won[m].mean():.3f} vs avg price {first.a[m].mean():.3f}, ROI {x.mean():+.3f}, t {x.mean()/(x.std()/np.sqrt(len(x))):.2f}")
print("\n=== equal weight, every minute a 90-97c side traded (one 1-contract buy per market-minute) ===")
d["minute"]=(d.ts//60).astype(int)
mm=d.sort_values("ts").drop_duplicates(["condition_id","j","minute"])
mm=mm.assign(ret=mm.won/(mm.a+0.07*mm.a*(1-mm.a))-1)
pm=mm.groupby("condition_id").agg(ret=("ret","mean"),st=("start_ts","first"))
for name,x in (("train",pm[pm.st<SPLIT].ret),("test",pm[pm.st>=SPLIT].ret)):
    print(f"{name}: matches {len(x)}, ROI {x.mean():+.3f}, t {x.mean()/(x.std()/np.sqrt(len(x))):.2f}")
print("\n=== dollar-weighted ROI by how busy the match was (90c+ pre-match prints) ===")
busy=d.groupby("condition_id").size()
d["busy"]=pd.qcut(d.condition_id.map(busy),4,duplicates="drop")
print(d.groupby("busy",observed=True).apply(s,include_groups=False).round(3)[["matches","usd","ROI","t","win%","avg px"]])
print("\n=== causal burst test: at each 90-97c pre-match print, how many 90c+ prints on that side in the PRIOR 10 min ===")
d=d.sort_values(["condition_id","j","ts"]).reset_index(drop=True)
key=d.condition_id.astype("category").cat.codes.to_numpy()*2+d.j.to_numpy()
comb=key*1e10+d.ts.to_numpy()
prior=np.arange(len(d))-np.searchsorted(comb, comb-600, side="left")   # prints in the previous 10 min (same side)
d["prior10"]=prior
d["minute"]=(d.ts//60).astype(int)
mm=d.drop_duplicates(["condition_id","j","minute"]).copy()      # one 1-contract buy per side-minute
mm["ret"]=mm.won/(mm.a+0.07*mm.a*(1-mm.a))-1
mm["burst"]=pd.cut(mm.prior10,[-1,0,5,20,50,1e9])
rows=[]
for b,x in mm.groupby("burst",observed=True):
    for name,y in (("train",x[x.start_ts<SPLIT]),("test",x[x.start_ts>=SPLIT])):
        pm=y.groupby("condition_id").ret.mean()
        rows.append({"prior prints (10 min)":str(b),"half":name,"matches":len(pm),"ROI":round(pm.mean(),3),
                     "t":round(pm.mean()/(pm.std()/np.sqrt(len(pm))),2) if len(pm)>2 else np.nan,"win":round(y.won.mean(),3),"avg px":round(y.a.mean(),3)})
print(pd.DataFrame(rows).to_string(index=False))
