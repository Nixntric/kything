"""Does the gyro agree with gravity in a recording? Gravity seen by the pad must turn opposite to its rotation: da/dt = a x w."""
import math, os, struct, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import padinput as P
R = [(float(a), bytes.fromhex(b)) for a, b in (l.split() for l in open(sys.argv[1]).read().split('\n')[1:] if l.strip())]
T = np.array([t for t, _ in R]); V = np.array([struct.unpack_from('<6h', r, 15) for _, r in R], float)
A = np.array([P.sdl_axes(*v[:3]) for v in V]) / 4096; G = np.array([P.sdl_axes(*v[3:]) for v in V]) * P.GYRO
n = 12; k = np.ones(n) / n; sm = lambda x: np.stack([np.convolve(x[:, i], k, 'valid') for i in range(3)], 1); a, g = sm(A), sm(G)
dt = (T[-1] - T[0]) / (len(T) - 1); d = np.gradient(a, dt, axis=0); e = np.cross(a, g)
ok = (abs(np.linalg.norm(a, axis=1) - 1) < .08) & (np.linalg.norm(g, axis=1) > .3); print('samples used', ok.sum())
for i, s in enumerate('xyz'): print(s, 'correlation %.2f' % np.corrcoef(d[ok, i], e[ok, i])[0, 1], 'slope %.2f' % (np.dot(d[ok, i], e[ok, i]) / np.dot(e[ok, i], e[ok, i])))
st = P.State(); err = []
for (t, r), acc in zip(R, A):
    st.report(r, t); q = st.motion.q; m = np.linalg.norm(acc)
    if abs(m - 1) < .03: err.append(math.degrees(math.acos(max(-1, min(1, float(np.dot(P.qrot((q[0], *(-c for c in q[1:])), (0, 1, 0)), acc / m)))))))
print('tilt error vs gravity: median %.1f deg, 95%% %.1f deg' % (np.median(err), np.percentile(err, 95)))
st.recentre(); print('heading after recentre', [round(c, 3) for c in P.qrot(st.motion.q, (0, 0, -1))])
