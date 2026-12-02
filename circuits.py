"""Embedded circuit centre-lines from f1-circuits (MIT); geometry is for illustration."""
import json
from pathlib import Path
import numpy as np

DATA_FILE=Path(__file__).resolve().parent/'circuits.json'
CIRCUITS=json.loads(DATA_FILE.read_text(encoding='utf-8'))
CIRCUITS_BY_NAME={f"{r['name']} ({r['loc']})":r for r in CIRCUITS}
DEFAULT_CIRCUIT=next((n for n in CIRCUITS_BY_NAME if 'Red Bull Ring' in n),sorted(CIRCUITS_BY_NAME)[0])

def path_for(name, n=720):
    r=CIRCUITS_BY_NAME[name]
    coords=np.asarray(r['c'],dtype=float)
    lat0=np.mean(coords[:,1])
    x=(coords[:,0]-np.mean(coords[:,0]))*np.cos(np.deg2rad(lat0))*111320.
    y=(coords[:,1]-np.mean(coords[:,1]))*110540.
    pts=np.column_stack([x,y]);pts=np.vstack([pts,pts[0]])
    dist=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(pts,axis=0),axis=1))]
    total=max(dist[-1],1.)
    tgt=np.linspace(0.,total,n+1)
    return np.interp(tgt,dist,pts[:,0]),np.interp(tgt,dist,pts[:,1])
