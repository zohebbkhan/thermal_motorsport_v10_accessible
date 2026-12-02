"""Unvalidated demonstration data source, NOT motor physics, an LPTN, MPC, or real sensors."""
from dataclasses import dataclass
from math import exp

STRATEGIES = {
    'Balanced': 0.,
    'Conservative': 8.,
    'Performance': -5.,
}
PROFILE = {
    'position_pct': [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100],
    'speed_pct': [20, 45, 75, 90, 65, 35, 70, 100, 65, 85, 20],
    'torque_pct': [15, 65, 90, 55, 20, 15, 80, 95, 25, 75, 15],
    'duration_s': 60.,
}
DEMO_PEAK_TORQUE_NM = 8.0
DEMO_CONTINUOUS_TORQUE_NM = 5.0

def lerp(xs, ys, x):
    if x <= xs[0]: return float(ys[0])
    if x >= xs[-1]: return float(ys[-1])
    for j in range(1, len(xs)):
        if x <= xs[j]:
            f=(x-xs[j-1])/(xs[j]-xs[j-1])
            return float(ys[j-1]+f*(ys[j]-ys[j-1]))
    return float(ys[-1])

@dataclass
class Sample:
    time_s:float
    progress_pct:float
    target_speed_rpm:float
    speed_rpm:float
    winding_temp_c:float
    iron_temp_c:float
    magnet_temp_c:float
    torque_demand_pct:float
    requested_torque_nm:float
    permitted_torque_nm:float
    available_torque_nm:float
    restriction_pct:float
    boost_pct:float

class MotorDemo:
    def __init__(self):
        self.strategy='Balanced'
        self.ambient_c=24.0
        self.demo_derating_margin_c=0.0
        self.reset()
    def reset(self):
        self.t=0.
        self.speed=0.
        self.magnet=30.
        self.winding=30.
        self.iron=30.
        self.running=False
        self.finished=False
    def step(self,dt):
        if not self.running: return None
        dt=max(0.,min(.25,float(dt)))
        self.t=min(self.t+dt, PROFILE['duration_s'])
        pct=100*self.t/PROFILE['duration_s']
        torque_pct=lerp(PROFILE['position_pct'],PROFILE['torque_pct'],pct)
        speed_pct=lerp(PROFILE['position_pct'],PROFILE['speed_pct'],pct)
        target=4000*speed_pct/100.
        requested=DEMO_PEAK_TORQUE_NM*torque_pct/100.
        self.speed+=(target-self.speed)*(1-exp(-dt/.9))
        # Deliberately qualitative GUI demo, unrelated to the team's physical LPTN.
        base=30.+(self.ambient_c-24.)
        f=(torque_pct/100.)**2
        self.magnet+=(base+65*f-self.magnet)*(1-exp(-dt/10.))
        self.winding+=(base+85*f-self.winding)*(1-exp(-dt/5.))
        self.iron+=(base+52*f-self.iron)*(1-exp(-dt/16.))
        pseudo_limit=70.-STRATEGIES[self.strategy]-self.demo_derating_margin_c
        frac=max(.4,min(1.,(pseudo_limit-self.magnet)/20.))
        available=DEMO_PEAK_TORQUE_NM*frac
        permitted=min(requested,available)
        reduction=100.*(requested-permitted)/max(requested,1e-9)
        boost=max(0.,100.*(available-DEMO_CONTINUOUS_TORQUE_NM)/DEMO_CONTINUOUS_TORQUE_NM)
        if self.t>=PROFILE['duration_s']:
            self.running=False;self.finished=True
        return Sample(self.t,pct,target,self.speed,self.winding,self.iron,self.magnet,
                      torque_pct,requested,permitted,available,reduction,boost)
