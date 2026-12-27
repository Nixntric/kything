"""3D model of the 8BitDo Ultimate, in mm: x right, y up out of the face, z towards the player. Proportions measured from photos.
Shapes are described as distance functions and turned into meshes at start-up, then drawn with OpenGL (desktop or ES 3)."""
import ctypes, math
import numpy as np
import cairo
import OpenGL
OpenGL.ERROR_CHECKING = False
from OpenGL import GL

ON = (0.16, 0.70, 1.0)
SKINS = {'white': dict(body=(.60, .60, .635), small=(.66, .66, .69), dark=(.035, .035, .04)),
         'black': dict(body=(.075, .075, .082), small=(.10, .10, .11), dark=(.03, .03, .034))}
FACE = {'north': (44.7, -27.3), 'south': (44.7, -5.5), 'west': (33.7, -16.4), 'east': (55.7, -16.4)}
LETTERS = {'nintendo': dict(north='X', south='B', west='Y', east='A'), 'xbox': dict(north='Y', south='A', west='X', east='B')}
STICKS = {'l': (-44.8, -16.3), 'r': (21.8, 7.6)}
DPAD = (-20.9, 8.8)


# --- shapes ---
def smax(a, b, k): h = np.clip(k - np.abs(a - b), 0, None) / k; return np.maximum(a, b) + h * h * k / 4  # maximum with a rounded edge


def smooth(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t)


def outline():
    half = [(0, -41), (18, -41), (36, -41), (50, -39), (60, -34), (67, -25), (71.5, -10), (73.5, 8), (73.5, 28), (72, 45), (67.5, 57), (60, 62.5), (54, 58),
            (50, 49), (46, 40), (41, 33), (33, 29), (18, 28), (0, 28)]
    p = np.array(half + [(-x, z) for x, z in half[-2:0:-1]], float); n = len(p); out = []
    for i in range(n):  # Catmull-Rom
        a, b, c, d = p[i - 1], p[i], p[(i + 1) % n], p[(i + 2) % n]
        for t in np.linspace(0, 1, 10, endpoint=False):
            out.append(.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3))
    return np.array(out)


G0, GS = np.array([-82., -50.]), 1.0


def distance_grid():
    """Distance to the outline (positive inside) on a 1 mm grid."""
    p = outline(); q = np.roll(p, -1, 0); X, Z = np.meshgrid(G0[0] + np.arange(165) * GS, G0[1] + np.arange(122) * GS, indexing='ij')
    pt = np.stack([X, Z], -1).reshape(-1, 1, 2); e = q - p; w = pt - p
    t = np.clip((w * e).sum(-1) / (e * e).sum(-1), 0, 1); d = np.sqrt(((w - t[..., None] * e) ** 2).sum(-1)).min(1)
    px, pz = pt[..., 0], pt[..., 1]; cr = (p[:, 1] > pz) != (q[:, 1] > pz); dz = np.where(e[:, 1] == 0, 1e-9, e[:, 1])
    inside = (cr & (px < e[:, 0] * (pz - p[:, 1]) / dz + p[:, 0])).sum(1) % 2 == 1
    return np.where(inside, d, -d).reshape(X.shape)


def top(x, z, bumps=False):
    y = -5 * (x / 73) ** 2 - 17 * np.clip((z - 8) / 55, 0, None) ** 2
    if bumps:
        for sx, sz in STICKS.values(): y = y + 2.6 * (1 - smooth(np.hypot(x - sx, z - sz), 12, 19))
        y = y - 0.8 * (1 - smooth(np.hypot(x - DPAD[0], z - DPAD[1]), 13, 15))
    return y


def bottom(x, z): return -29 - 16 * smooth(np.abs(x), 28, 58) * smooth(z, -25, 35)


def body():
    D = distance_grid()

    def f(p):
        x, y, z = p.T; u = np.clip((x - G0[0]) / GS, 0, D.shape[0] - 1.001); v = np.clip((z - G0[1]) / GS, 0, D.shape[1] - 1.001)
        i, j = u.astype(int), v.astype(int); a, b = u - i, v - j
        d = D[i, j] * (1 - a) * (1 - b) + D[i + 1, j] * a * (1 - b) + D[i, j + 1] * (1 - a) * b + D[i + 1, j + 1] * a * b
        hi, lo = top(x, z, True), bottom(x, z); m, h = (hi + lo) / 2, (hi - lo) / 2
        k = 2.5; s = (np.clip(1 - d / 15, 0, None) ** k + (np.abs(y - m) / h) ** k) ** (1 / k); s = (s - 1) * 13
        for sx, sz in STICKS.values():  # sockets
            r = np.hypot(x - sx, z - sz); s = smax(s, 11.4 - r, 1.6) * (y > -9) + s * (y <= -9)
        for sx in (-50, 50):  # recess for bumper and trigger
            s = smax(s, -rbox(p - np.array([sx, -24., -44.]), (12.6, 20.5, 9.5), 4), 1.2)
        return s
    return f, (-78, -50, -46), (78, 6, 68), 1.1


def rbox(p, half, r):
    q = np.abs(p) - np.array(half) + r; return np.sqrt((np.maximum(q, 0) ** 2).sum(1)) + np.minimum(q.max(1), 0) - r


def disc(r, h, e):
    """Upright cylinder with rounded edges, base at y = 0."""
    def f(p):
        a = np.hypot(p[:, 0], p[:, 2]) - r + e; b = np.abs(p[:, 1] - h / 2) - h / 2 + e
        return np.hypot(np.maximum(a, 0), np.maximum(b, 0)) + np.minimum(np.maximum(a, b), 0) - e
    return f, (-r - 1, -1, -r - 1), (r + 1, h + 1, r + 1), max(.35, r / 22)


def dome(r, h, sag):
    f0, lo, hi, st = disc(r, h, 1.0); R = (r * r + sag * sag) / (2 * sag)
    return (lambda p: np.maximum(f0(p), np.sqrt(p[:, 0] ** 2 + p[:, 2] ** 2 + (p[:, 1] - h + R) ** 2) - R)), lo, hi, st


def stick():
    """Pivot at the origin, cap on top with a hollow."""
    def f(p):
        r = np.hypot(p[:, 0], p[:, 2]); y = p[:, 1]
        stem = np.maximum(r - 4.6, np.maximum(-y, y - 14)); ball = np.sqrt(r * r + (y + 1) ** 2) - 9.5
        a, b = r - 9.8 + 2, np.abs(y - 15.2) - 2.7 + 2; cap = np.hypot(np.maximum(a, 0), np.maximum(b, 0)) + np.minimum(np.maximum(a, b), 0) - 2
        cap = np.maximum(cap, 24 - np.sqrt(r * r + (y - 40.4) ** 2))
        return np.minimum(np.minimum(stem, np.maximum(ball, y - 6)), cap)
    return f, (-11, -11, -11), (11, 19, 11), .6


def dpad():
    def f(p):
        q = p - np.array([0, 2.0, 0]); a = rbox(q, (12.6, 2.6, 4.3), 1.1); b = rbox(q, (4.3, 2.6, 12.6), 1.1)
        return np.maximum(np.minimum(a, b), 9 - np.sqrt(p[:, 0] ** 2 + p[:, 2] ** 2 + (p[:, 1] - 12.8) ** 2))
    return f, (-14, -2, -14), (14, 6, 14), .5


def bumper():
    return (lambda p: rbox(p, (11.8, 7.6, 7), 3)), (-13, -9, -8), (13, 9, 8), .7


def trigger():
    """Hinge at the origin; hangs down, narrower and curved outwards at the tip."""
    def f(p):
        x, y, z = p.T; t = np.clip(-y / 23, 0, 1); w = 11.6 - 3.6 * t ** 2.2
        q = np.stack([x * 11.6 / w, y + 11.2, z + 4.5 * np.sin(t * 2.4) - 5.0 * t ** 3], 1); return rbox(q, (11.6, 11.6, 5.6), 4) * .8
    return f, (-13, -25, -14), (13, 2, 9), .7


def paddle():
    def f(p):
        x, y, z = p.T; t = np.clip((z + 14) / 28, 0, 1); w = 4.2 + 3.2 * np.sin(t * math.pi * .8 + .3)
        return rbox(np.stack([x * 7 / w, y + 2.2 * (2 * t - 1) ** 2, z], 1), (7, 2.7, 14), 2.6) * .7
    return f, (-9, -7, -15), (9, 5, 15), .6


def pill(a, r, h):
    f0, *_ = disc(r, h, .7)
    return (lambda p: f0(np.stack([p[:, 0] - np.clip(p[:, 0], -a, a), p[:, 1], p[:, 2]], 1))), (-a - r - 1, -1, -r - 1), (a + r + 1, h + 1, r + 1), .35


def mesh(f, lo, hi, step):
    """Naive surface nets. Returns vertices (position, normal) and triangle indices."""
    ax = [np.arange(a - step, b + 2 * step, step) for a, b in zip(lo, hi)]; g = np.stack(np.meshgrid(*ax, indexing='ij'), -1); n = g.shape[:3]
    V = f(g.reshape(-1, 3)).reshape(n); S = V < 0; cells = tuple(k - 1 for k in n); acc = np.zeros(cells + (3,)); cnt = np.zeros(cells); quads = []
    for a in range(3):
        b, c = (a + 1) % 3, (a + 2) % 3
        s0 = [slice(None)] * 3; s1 = list(s0); s0[a] = slice(0, -1); s1[a] = slice(1, None); v0, v1 = V[tuple(s0)], V[tuple(s1)]
        idx = np.argwhere((v0 < 0) != (v1 < 0)); idx = idx[(idx[:, b] > 0) & (idx[:, c] > 0) & (idx[:, b] < n[b] - 1) & (idx[:, c] < n[c] - 1)]
        k = tuple(idx.T); A, B = v0[k], v1[k]; pos = idx.astype(float); pos[:, a] += A / (A - B); ring = []
        for db, dc in ((0, 0), (1, 0), (1, 1), (0, 1)):
            cell = idx.copy(); cell[:, b] -= db; cell[:, c] -= dc; t = tuple(cell.T); np.add.at(acc, t, pos); np.add.at(cnt, t, 1); ring.append(cell)
        r = np.stack(ring, 1); r[A < 0] = r[A < 0][:, ::-1]; quads.append(r)
    ids = np.full(cells, -1); used = cnt > 0; ids[used] = np.arange(used.sum())
    P = acc[used] / cnt[used][:, None] * step + np.array([x[0] for x in ax]); q = np.concatenate(quads); q = ids[q[..., 0], q[..., 1], q[..., 2]]
    e = step * .4; N = np.stack([f(P + d) - f(P - d) for d in np.eye(3) * e], 1); N /= np.linalg.norm(N, axis=1)[:, None] + 1e-9
    T = q[:, [0, 2, 1, 0, 3, 2]].reshape(-1, 3); a, b, c = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    if (np.cross(b - a, c - a) * N[T[:, 0]]).sum() < 0: T = T[:, ::-1]
    return np.hstack([P, N]).astype('f4'), T.astype('u4')


# --- matrices (column vectors) ---
def move(x, y, z): m = np.eye(4); m[:3, 3] = x, y, z; return m


def turn(axis, ang):
    x, y, z = np.array(axis, float) / (np.linalg.norm(axis) or 1); c, s = math.cos(ang), math.sin(ang); C = 1 - c; m = np.eye(4)
    m[:3, :3] = [[c + x*x*C, x*y*C - z*s, x*z*C + y*s], [y*x*C + z*s, c + y*y*C, y*z*C - x*s], [z*x*C - y*s, z*y*C + x*s, c + z*z*C]]; return m


def quat(q):
    w, x, y, z = q; m = np.eye(4)
    m[:3, :3] = [[1 - 2*(y*y + z*z), 2*(x*y - w*z), 2*(x*z + w*y)], [2*(x*y + w*z), 1 - 2*(x*x + z*z), 2*(y*z - w*x)], [2*(x*z - w*y), 2*(y*z + w*x), 1 - 2*(x*x + y*y)]]; return m


def seat(x, z, lift=0.0):
    """Frame sitting on the top surface at x, z."""
    e = .5; n = np.array([-(top(x + e, z) - top(x - e, z)) / (2 * e), 1, -(top(x, z + e) - top(x, z - e)) / (2 * e)]); n /= np.linalg.norm(n)
    ax = np.cross([0, 1, 0], n); s = np.linalg.norm(ax); m = move(x, float(top(np.float64(x), np.float64(z))), z)
    if s > 1e-6: m = m @ turn(ax, math.asin(min(1, s)))
    return m @ move(0, lift, 0)


# --- drawing ---
VS = """
layout(location=0) in vec3 p; layout(location=1) in vec3 n;
uniform mat4 M, VP; uniform vec4 uvr; out vec3 N, W; out vec2 uv;
void main(){ vec4 w = M*vec4(p,1.); W = w.xyz; N = mat3(M)*n; uv = mix(uvr.xy, uvr.zw, p.xz+.5); gl_Position = VP*w; }"""
FS = """
uniform vec3 col, eye; uniform float glow, alpha, gloss; uniform int decal; uniform sampler2D tex; in vec3 N, W; in vec2 uv; out vec4 o;
void main(){
  vec3 n = normalize(N), v = normalize(eye-W); vec3 c;
  if(decal==1){ o = vec4(col, texture(tex, uv).r*alpha); o.rgb = pow(o.rgb, vec3(1./2.2)); return; }
  vec3 L1 = normalize(vec3(-.45,.85,.35)), L2 = normalize(vec3(.8,.25,.5)); float hemi = .5+.5*n.y;
  float d = max(dot(n,L1),0.)*.75 + max(dot(n,L2),0.)*.22 + mix(.10,.30,hemi);
  float s = pow(max(dot(n,normalize(L1+v)),0.), 60.)*gloss + pow(max(dot(n,normalize(L2+v)),0.), 25.)*gloss*.25;
  float rim = pow(1.-max(dot(n,v),0.),3.)*.16;
  c = col*d + s + rim*vec3(.75,.85,1.); c = mix(c, col*(.55+.55*d), glow); o = vec4(pow(c, vec3(1./2.2)), alpha); }"""
GLYPHS = 'ABXY-+*^'


class Renderer:
    def __init__(self):
        ver = GL.glGetString(GL.GL_VERSION).decode(); es = 'OpenGL ES' in ver
        head = '#version 300 es\nprecision highp float;\n' if es else '#version 330 core\n'
        self.prog = GL.glCreateProgram()
        for kind, src in ((GL.GL_VERTEX_SHADER, VS), (GL.GL_FRAGMENT_SHADER, FS)):
            s = GL.glCreateShader(kind); GL.glShaderSource(s, head + src); GL.glCompileShader(s)
            if not GL.glGetShaderiv(s, GL.GL_COMPILE_STATUS): raise RuntimeError(GL.glGetShaderInfoLog(s).decode())
            GL.glAttachShader(self.prog, s)
        GL.glLinkProgram(self.prog)
        if not GL.glGetProgramiv(self.prog, GL.GL_LINK_STATUS): raise RuntimeError(GL.glGetProgramInfoLog(self.prog).decode())
        self.u = {k: GL.glGetUniformLocation(self.prog, k) for k in ('M', 'VP', 'uvr', 'col', 'eye', 'glow', 'alpha', 'gloss', 'decal', 'tex')}
        shapes = dict(body=body(), face=dome(5.5, 3.4, 1.1), small=disc(3.8, 2.0, .7), home=disc(4.2, 1.8, .7), ring=disc(5.2, .9, .4), led=disc(.75, .5, .2),
                      pill=pill(1.8, 2.2, 1.8), stick=stick(), dpad=dpad(), bumper=bumper(), trigger=trigger(), paddle=paddle())
        self.vao = {k: self.upload(*mesh(*s)) for k, s in shapes.items()}
        q = np.array([[-.5, 0, -.5], [.5, 0, -.5], [.5, 0, .5], [-.5, 0, .5]]); self.vao['quad'] = self.upload(np.hstack([q, [[0, 1, 0]] * 4]).astype('f4'), np.array([[0, 2, 1], [0, 3, 2]], 'u4'))
        self.tex = self.glyphs(); self.fbo = None; self.size = None

    def upload(self, v, t):
        a = GL.glGenVertexArrays(1); GL.glBindVertexArray(a); b, e = GL.glGenBuffers(2)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, b); GL.glBufferData(GL.GL_ARRAY_BUFFER, v.nbytes, v, GL.GL_STATIC_DRAW)
        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, e); GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, t.nbytes, np.ascontiguousarray(t), GL.GL_STATIC_DRAW)
        for i in (0, 1): GL.glEnableVertexAttribArray(i); GL.glVertexAttribPointer(i, 3, GL.GL_FLOAT, False, 24, ctypes.c_void_p(12 * i))
        GL.glBindVertexArray(0); return a, t.size

    def glyphs(self):
        n = 128; sf = cairo.ImageSurface(cairo.FORMAT_A8, n * len(GLYPHS), n); c = cairo.Context(sf); c.select_font_face('Sans', 0, 1); c.set_font_size(104)
        for i, g in enumerate(GLYPHS):
            x, y = i * n + n / 2, n / 2
            if g in '-+':
                c.rectangle(x - 36, y - 7, 72, 14); c.fill()
                if g == '+': c.rectangle(x - 7, y - 36, 14, 72); c.fill()
            elif g == '*':
                for k in range(10): r = 44 if k % 2 == 0 else 19; a = -math.pi / 2 + k * math.pi / 5; (c.line_to if k else c.move_to)(x + r * math.cos(a), y + r * math.sin(a))
                c.close_path(); c.fill()
            elif g == '^': c.move_to(x, y - 34); c.line_to(x + 40, y + 28); c.line_to(x - 40, y + 28); c.close_path(); c.set_line_width(8); c.stroke()
            else: e = c.text_extents(g); c.move_to(x - e.width / 2 - e.x_bearing, y - e.height / 2 - e.y_bearing); c.show_text(g); c.new_path()
        sf.flush(); a = np.frombuffer(sf.get_data(), 'u1').reshape(n, sf.get_stride())[:, :n * len(GLYPHS)].copy(); t = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, t); GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1); GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_R8, a.shape[1], n, 0, GL.GL_RED, GL.GL_UNSIGNED_BYTE, a)
        GL.glGenerateMipmap(GL.GL_TEXTURE_2D); GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR); GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR); return t

    def part(self, name, m, col, on=0.0, gloss=.10, alpha=1.0):
        c = [a + (b - a) * on for a, b in zip(col, ON)]; u = self.u
        GL.glUniformMatrix4fv(u['M'], 1, True, m.astype('f4')); GL.glUniform3f(u['col'], *c); GL.glUniform1f(u['glow'], on); GL.glUniform1f(u['gloss'], gloss); GL.glUniform1f(u['alpha'], alpha)
        a, n = self.vao[name]; GL.glBindVertexArray(a); GL.glDrawElements(GL.GL_TRIANGLES, n, GL.GL_UNSIGNED_INT, None)

    def glyph(self, g, m, size, col, alpha=1.0):
        i = GLYPHS.index(g); k = len(GLYPHS); GL.glUniform1i(self.u['decal'], 1); GL.glUniform4f(self.u['uvr'], i / k, 0, (i + 1) / k, 1)
        self.part('quad', m @ np.diag([size, 1, size, 1]), col, alpha=alpha); GL.glUniform1i(self.u['decal'], 0)

    def buffers(self, w, h):
        if self.size == (w, h): return
        if self.fbo: GL.glDeleteFramebuffers(1, [self.fbo]); GL.glDeleteRenderbuffers(2, self.rb)
        n = min(8, GL.glGetIntegerv(GL.GL_MAX_SAMPLES)); self.fbo = GL.glGenFramebuffers(1); self.rb = GL.glGenRenderbuffers(2); GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.fbo)
        for r, fmt, at in ((self.rb[0], GL.GL_RGBA8, GL.GL_COLOR_ATTACHMENT0), (self.rb[1], GL.GL_DEPTH_COMPONENT24, GL.GL_DEPTH_ATTACHMENT)):
            GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, r); GL.glRenderbufferStorageMultisample(GL.GL_RENDERBUFFER, n, fmt, w, h); GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, at, GL.GL_RENDERBUFFER, r)
        self.size = (w, h)

    def draw(self, w, h, s, target=0, bg=(0, 0, 0), skin='white', cam=(0.0, 52.0, 1.0)):
        """s: a State.snapshot(). cam: orbit angle, height angle (degrees), zoom."""
        self.buffers(w, h); GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.fbo); GL.glViewport(0, 0, w, h); GL.glDisable(GL.GL_SCISSOR_TEST)
        GL.glClearColor(*bg, 1); GL.glDepthMask(True); GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glEnable(GL.GL_DEPTH_TEST); GL.glDepthFunc(GL.GL_LEQUAL); GL.glEnable(GL.GL_CULL_FACE); GL.glEnable(GL.GL_BLEND); GL.glBlendFuncSeparate(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA, GL.GL_ZERO, GL.GL_ONE)
        yaw, pitch, zoom = math.radians(cam[0]), math.radians(cam[1]), cam[2]; asp = w / max(1, h); f = 1 / math.tan(math.radians(13)); D = 345 / zoom * max(1, 1.4 / asp)
        view = move(0, 0, -D) @ turn((1, 0, 0), pitch) @ turn((0, 1, 0), -yaw); near, far = max(5, D - 150), D + 150; P = np.zeros((4, 4))
        P[0, 0], P[1, 1], P[2, 2], P[2, 3], P[3, 2] = f / asp, f, (far + near) / (near - far), 2 * far * near / (near - far), -1
        eye = np.linalg.inv(view)[:3, 3]; GL.glUseProgram(self.prog); GL.glUniformMatrix4fv(self.u['VP'], 1, True, (P @ view).astype('f4')); GL.glUniform3f(self.u['eye'], *eye)
        GL.glUniform1i(self.u['tex'], 0); GL.glActiveTexture(GL.GL_TEXTURE0); GL.glBindTexture(GL.GL_TEXTURE_2D, self.tex)
        C = SKINS[skin]; btn = s['btn']; on = lambda n: 1.0 if n in btn else 0.0; B = quat(s['q']) @ move(0, 14, -8); white = (.9, .9, .9); mark = (.45, .45, .5) if skin == 'white' else (.4, .4, .43)
        self.part('body', B, C['body'])
        for n, (x, z) in FACE.items():
            m = B @ seat(x, z, -.4 - 1.5 * on(n)); self.part('face', m, C['dark'], on(n), .5); self.glyph(LETTERS[s['labels']][n], m @ move(0, 3.5, 0), 8.2, white)
        for n, x, g in (('select', -11.9, '-'), (None, 0, '*'), ('start', 11.8, '+')):
            m = B @ seat(x, -16, -.5 - .9 * on(n)); self.part('small', m, C['small'], on(n)); self.glyph(g, m @ move(0, 2.06, 0), 5, mark)
        self.part('ring', B @ seat(0, -28.7, -.5), (.75, .85, 1.0) if s['name'][:7] != 'waiting' else mark, 0); self.part('home', B @ seat(0, -28.7, -.4 - .7 * on('home')), C['small'], on('home'))
        self.part('pill', B @ seat(0, -4.7, -.5), C['small'])
        for z in (5.4, 8.4, 11.4): self.part('led', B @ seat(0, z, -.2), mark)
        for k, (x, z) in STICKS.items():
            a, b = s[k + 'x'], s[k + 'y']; r = min(1.0, math.hypot(a, b)); n = k + '3'
            m = B @ move(x, -4.5 - 1.6 * on(n), z) @ (turn((b, 0, -a), math.radians(21) * r) if r > .004 else np.eye(4)); self.part('stick', m, C['dark'], on(n), .12)
        hx, hz = s['hat']; m = B @ seat(*DPAD, -1.0) @ (turn((hz, 0, -hx), math.radians(7)) if (hx or hz) else np.eye(4)); self.part('dpad', m, C['dark'], 0, .25)
        for dx, dz, a in ((0, -1, 0), (1, 0, -90), (0, 1, 180), (-1, 0, 90)):
            hit = (dx and dx == hx) or (dz and dz == hz); self.glyph('^', m @ move(dx * 8.6, 4.68, dz * 8.6) @ turn((0, 1, 0), math.radians(a)), 7 if hit else 5.5, ON if hit else (.35, .35, .38))
        hidden = []
        for sgn, t, b, p in ((-1, 'lt', 'lb', 'pl'), (1, 'rt', 'rb', 'pr')):
            v = s[t]; hidden += [('bumper', B @ move(sgn * 50, -12.5, -34.6 + 1.2 * on(b)) @ turn((0, 1, 0), -sgn * .10), on(b)),
                                 ('trigger', B @ move(sgn * 50, -21, -35.6) @ turn((0, 1, 0), -sgn * .10) @ turn((1, 0, 0), -math.radians(20) * v), v),
                                 ('paddle', B @ move(sgn * 35, -33.6 + 1.4 * on(p), 6) @ turn((0, 1, 0), sgn * .30) @ turn((0, 0, 1), sgn * .42) @ turn((1, 0, 0), .10), on(p))]
        for n, m, v in hidden: self.part(n, m, C['dark'] if n == 'paddle' else C['small'], v, .15)
        GL.glDepthFunc(GL.GL_GREATER); GL.glDepthMask(False)  # active triggers, bumpers and paddles shine through the body
        for n, m, v in hidden:
            if v > .02: self.part(n, m, ON, 1.0, 0, .18 + .37 * v)
        GL.glDepthFunc(GL.GL_LEQUAL); GL.glDepthMask(True); GL.glBindVertexArray(0); GL.glUseProgram(0)
        GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, self.fbo); GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, target)
        GL.glBlitFramebuffer(0, 0, w, h, 0, 0, w, h, GL.GL_COLOR_BUFFER_BIT, GL.GL_NEAREST); GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, target)
        for c in (GL.GL_DEPTH_TEST, GL.GL_CULL_FACE, GL.GL_BLEND): GL.glDisable(c)
