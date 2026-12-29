"""Tennis: do Kalshi trades (exact times, sampled matches) follow a 3c+ jump on Polymarket US? Descriptive. lead.py OUT"""
import sys,glob,pickle,numpy as np,pandas as pd
from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parent))
from look import at
from pathlib import Path
o=Path(sys.argv[1]); R=[];S=[]
for f in glob.glob(str(o/'tape/*.0.parquet')):
    s=Path(f).name[:-10]; d=pickle.loads((o/'dev'/f'{s}.pkl').read_bytes())
    a,b=(pd.read_parquet(x).astype(dict(yes=bool,p=float,q=float)) for x in (f,f.replace('.0.','.1.')))
    if a.empty or b.empty: continue
    # ask someone paid: taker yes on 0 at p -> ask0; taker yes on 1 at p -> bid0 hit at 1-p ; taker no on 0 -> bid0 at p; taker no on 1 -> ask0 at 1-p
    ask=pd.concat([a[a.yes][['ts','p','q']],b[~b.yes].assign(p=lambda x:1-x.p)[['ts','p','q']]]).sort_values('ts'); 
    bid=pd.concat([a[~a.yes][['ts','p','q']],b[b.yes].assign(p=lambda x:1-x.p)[['ts','p','q']]]).sort_values('ts')
    t=pd.concat([a[['ts','p']],b.assign(p=1-b.p)[['ts','p']]]).sort_values('ts',kind='stable'); kt,kp=t.ts.to_numpy(),t.p.to_numpy()
    u=d['us']; um=(u[:,2]+u[:,12])/2; ut=u[:,0]
    mv=um-at(ut,um,ut-2); last=0
    for i in np.flatnonzero((abs(mv)>=.03)&(ut>d['start'])&(um>.1)&(um<.9)):
        if ut[i]-last<10: continue
        last=ut[i]; sg=np.sign(mv[i]); old=at(kt,kp,ut[i]-3)
        w=t[(t.ts>ut[i]-3)&(t.ts<ut[i]+5)]
        x=ask if sg>0 else bid
        # contracts traded on kalshi AFTER the US move, in the move's direction, at a price still 2c+ better than US's new mid
        z=x[(x.ts>ut[i])&(x.ts<ut[i]+5)&(sg*(um[i]-x.p)>=.02)]
        S.append((s,len(z),z.q.sum(),(z.ts-ut[i]).median() if len(z) else np.nan))
        R.append([sg*100*(at(kt,kp,ut[i]+h)-old) for h in (-1,-.5,-.25,0,.1,.25,.5,1,2,5)]+[abs(mv[i])*100])
R=np.array(R,float); print(len(R),'US jumps of 3c+; Kalshi last trade moved (c) at -1,-.5,-.25,0,.1,.25,.5,1,2,5s:',np.nanmean(R,0).round(2))
S=pd.DataFrame(S,columns=['s','n','q','lag']); print('share with a stale Kalshi trade after:',(S.n>0).mean().round(3),'median lag',S.lag.median(),'mean contracts',S.q.mean())
