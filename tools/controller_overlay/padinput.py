"""Controller input for the overlay: a State that is always current, fed by a background thread.

The patched 8BitDo dongle (2dc8:6012) and plain D-Input (2dc8:6007) are read from hidraw, which also gives
paddles and motion. Anything else is read from evdev. Devices are only read, never grabbed, so games still see them.
Face buttons are stored by position (south/east/north/west), because the letters differ between makers."""
import fcntl, glob, math, os, select, struct, threading, time

GYRO = math.radians(2000) / 32767
REPORT_BTNS = {8: ('east', 'south', 'pr', 'north', 'west', 'pl', 'lb', 'rb'),  # A B PR X Y PL LB RB on this pad
               9: ('lt', 'rt', 'select', 'start', 'home', 'l3', 'r3')}
HATS = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))


def qmul(a, b):
    w, x, y, z = a; W, X, Y, Z = b
    return (w*W - x*X - y*Y - z*Z, w*X + x*W + y*Z - z*Y, w*Y - x*Z + y*W + z*X, w*Z + x*Y - y*X + z*W)


def qrot(q, v):
    w, x, y, z = q
    _, a, b, c = qmul(qmul(q, (0, *v)), (w, -x, -y, -z))
    return a, b, c


class Motion:
    """Gyro integration, pulled towards gravity. Axes: x right, y up out of the face, z towards the player.
    Without a compass, left/right heading can creep slowly; recentre() zeroes it."""
    def __init__(self):
        self.q = None; self.bias = [0.0] * 3; self.still = 0.0; self.lp = None

    def update(self, acc, gyr, dt):
        n = math.sqrt(sum(a * a for a in acc)) or 1.0
        if self.q is None:  # start upright from gravity alone
            ax, ay, az = (a / n for a in acc)
            q = (1 + ay, -az, 0.0, ax); m = math.sqrt(sum(c * c for c in q))
            self.q = tuple(c / m for c in q) if m > 1e-3 else (0.0, 1.0, 0.0, 0.0)
            return
        self.lp = acc if self.lp is None else tuple(p + (a - p) * min(1, dt * 5) for p, a in zip(self.lp, acc))
        calm = all(abs(g) < math.radians(3) for g in gyr) and all(abs(a - p) < 0.03 for a, p in zip(acc, self.lp))
        self.still = self.still + dt if calm else 0.0
        if self.still > 0.7:
            self.bias = [b + (g - b) * min(1, dt * 0.8) for b, g in zip(self.bias, gyr)]
        w = [g - b for g, b in zip(gyr, self.bias)]
        # gravity direction seen by the pad vs. where the current orientation says it should be
        q = self.q; up = qrot((q[0], -q[1], -q[2], -q[3]), (0, 1, 0)); a = [c / n for c in acc]
        k = 1.2 * max(0.0, 1 - abs(n - 1) * 4)  # ignore the accelerometer while being shaken
        w[0] += k * (a[1] * up[2] - a[2] * up[1]); w[1] += k * (a[2] * up[0] - a[0] * up[2]); w[2] += k * (a[0] * up[1] - a[1] * up[0])
        ang = math.sqrt(sum(c * c for c in w)) * dt
        if ang > 1e-9:
            s = math.sin(ang / 2) / ang * dt; q = qmul(q, (math.cos(ang / 2), w[0] * s, w[1] * s, w[2] * s))
        m = math.sqrt(sum(c * c for c in q)); self.q = tuple(c / m for c in q)

    def recentre(self):
        if self.q:
            fx, _, fz = qrot(self.q, (0, 0, -1)); uy = qrot(self.q, (0, 1, 0))
            if math.hypot(fx, fz) < 0.3: fx, _, fz = (c * (1 if qrot(self.q, (0, 0, -1))[1] < 0 else -1) for c in uy)  # pointing straight up or down
            h = math.atan2(-fx, -fz) / 2; self.q = qmul((math.cos(h), 0, -math.sin(h), 0), self.q)


def sdl_axes(x, y, z): return -y, z, -x


class State:
    def __init__(self):
        self.lock = threading.Lock(); self.motion = Motion(); self.clear('waiting for controller…')

    def clear(self, name, labels='nintendo', paddles=False):
        with self.lock:
            self.name, self.labels, self.has_paddles = name, labels, paddles
            self.lx = self.ly = self.rx = self.ry = self.lt = self.rt = 0.0
            self.hat = (0, 0); self.btn = set(); self.motion = Motion(); self.last = None

    def snapshot(self):
        with self.lock:
            return dict(lx=self.lx, ly=self.ly, rx=self.rx, ry=self.ry, lt=self.lt, rt=self.rt, hat=self.hat, btn=frozenset(self.btn),
                        q=self.motion.q or (1.0, 0.0, 0.0, 0.0), labels=self.labels, name=self.name)

    def recentre(self):
        with self.lock: self.motion.recentre()

    def report(self, r, t):
        """One D-Input report: 34 bytes with motion (patched dongle) or 11 without."""
        if len(r) < 10 or r[0] != 1: return
        with self.lock:
            stick = lambda b: 0.0 if b in (127, 128) else max(-1.0, min(1.0, (b - 127.5) / 127.5))
            self.lx, self.ly, self.rx, self.ry = map(stick, r[2:6]); self.rt, self.lt = r[6] / 255, r[7] / 255
            self.hat = HATS[r[1]] if r[1] < 8 else (0, 0)
            self.btn = {n for i, names in REPORT_BTNS.items() for b, n in enumerate(names) if r[i] >> b & 1}
            if len(r) >= 27:
                v = struct.unpack_from('<6h', r, 15); dt = 0.0 if self.last is None else max(0.0, min(0.05, t - self.last)); self.last = t
                self.motion.update(sdl_axes(*(c / 4096 for c in v[:3])), sdl_axes(*(c * GYRO for c in v[3:])), dt)


def find_hidraw():
    for h in glob.glob('/sys/class/hidraw/hidraw*'):
        try: ue = open(h + '/device/uevent').read().upper()
        except OSError: continue
        if any(f'00002DC8:0000{p}' in ue for p in ('6012', '6007')): return '/dev/' + os.path.basename(h), ue
    return None


def read_hidraw(state, path, ue, changed):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        name = next((l[9:] for l in ue.split('\n') if l.startswith('HID_NAME=')), '8BitDo').title()
        state.clear(name, 'nintendo', True); changed()
        while True:
            if select.select([fd], [], [], 1)[0]:
                r = os.read(fd, 64)
                if not r: raise OSError('gone')
                state.report(r, time.monotonic()); changed()
    finally: os.close(fd)


# --- evdev, for every other pad ---
EVENT = struct.Struct('llHHi')
AX, AY, AZ, ARX, ARY, ARZ, HX, HY = 0, 1, 2, 3, 4, 5, 0x10, 0x11
KEYS = {0x130: 'south', 0x131: 'east', 0x136: 'lb', 0x137: 'rb', 0x138: 'lt', 0x139: 'rt', 0x13A: 'select', 0x13B: 'start', 0x13C: 'home', 0x13D: 'l3', 0x13E: 'r3'}


def has_bit(mask, bit):
    words = mask.split()[::-1]; i, o = divmod(bit, 64)
    return i < len(words) and int(words[i], 16) >> o & 1


def find_evdev():
    def ok(path):
        base = f'/sys/class/input/{os.path.basename(path)}/device/capabilities'
        try: return has_bit(open(base + '/key').read(), 0x130) and has_bit(open(base + '/abs').read(), AX)
        except OSError: return False
    real = [os.path.realpath(p) for p in glob.glob('/dev/input/by-id/*-event-joystick')]
    return next((p for p in real + sorted(glob.glob('/dev/input/event*'), key=lambda p: int(p[16:])) if ok(p)), None)


def read_evdev(state, path, changed):
    fd = os.open(path, os.O_RDONLY)
    try:
        dev = f'/sys/class/input/{os.path.basename(path)}/device/'; rng = {}
        for c in (AX, AY, AZ, ARX, ARY, ARZ):
            buf = bytearray(24)
            try: fcntl.ioctl(fd, 2 << 30 | 24 << 16 | ord('E') << 8 | 0x40 + c, buf); rng[c] = struct.unpack('6i', buf)[1:3]
            except OSError: pass
        ven = open(dev + 'id/vendor').read().strip().lower()
        # Nintendo and Sony drivers report the top button as 0x133, Xbox-style ones as 0x134
        keys = KEYS | ({0x133: 'north', 0x134: 'west'} if ven in ('057e', '054c') else {0x133: 'west', 0x134: 'north'})
        analog = AZ in rng and rng[AZ][1] > rng[AZ][0]
        state.clear(open(dev + 'name').read().strip(), 'nintendo' if ven in ('057e', '2dc8') else 'xbox'); changed()
        while True:
            if not select.select([fd], [], [], 1)[0]:
                if find_hidraw(): return
                continue
            data = os.read(fd, EVENT.size * 64)
            if not data: raise OSError('gone')
            with state.lock:
                for _, _, typ, code, val in EVENT.iter_unpack(data):
                    if typ == 1 and code in keys:
                        n = keys[code]; (state.btn.add if val else state.btn.discard)(n)
                        if n in ('lt', 'rt') and not analog: setattr(state, n, float(bool(val)))
                    elif typ == 3 and code in rng and rng[code][1] > rng[code][0]:
                        lo, hi = rng[code]; v = (val - lo) / (hi - lo)
                        if code in (AZ, ARZ): setattr(state, 'lt' if code == AZ else 'rt', v)
                        else: setattr(state, {AX: 'lx', AY: 'ly', ARX: 'rx', ARY: 'ry'}[code], 2 * v - 1)
                    elif typ == 3 and code == HX: state.hat = (val, state.hat[1])
                    elif typ == 3 and code == HY: state.hat = (state.hat[0], val)
            changed()
    finally: os.close(fd)


def run(state, changed):
    while True:
        try:
            h = find_hidraw()
            if h: read_hidraw(state, *h, changed)
            e = find_evdev()
            if e: read_evdev(state, e, changed); continue
        except OSError: state.clear('waiting for controller…'); changed()
        time.sleep(1)


def replay(state, path, changed, speed=1.0):
    """Feed a recording (first line ignored, then "seconds hex-report" lines), in a loop."""
    rows = [(float(a), bytes.fromhex(b)) for a, b in (l.split() for l in open(path).read().split('\n')[1:] if l.strip())]
    while True:
        state.clear('replay ' + os.path.basename(path), 'nintendo', True); t0 = time.monotonic()
        for t, r in rows:
            d = t0 + t / speed - time.monotonic()
            if d > 0: time.sleep(d)
            state.report(r, t); changed()
