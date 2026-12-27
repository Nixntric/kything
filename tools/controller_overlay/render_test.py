"""Draw the model without a window and save a contact sheet: render_test.py out.png"""
import os, sys, time
os.environ['PYOPENGL_PLATFORM'] = 'egl'; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from OpenGL import EGL  # before model3d, which turns PyOpenGL's error checks off
import numpy as np, cairo, model3d as M, padinput as P
from OpenGL import GL
d = EGL.eglGetDisplay(EGL.EGL_DEFAULT_DISPLAY); EGL.eglInitialize(d, None, None); EGL.eglBindAPI(EGL.EGL_OPENGL_API)
c = (EGL.EGLConfig * 1)(); n = EGL.EGLint(); EGL.eglChooseConfig(d, [EGL.EGL_RENDERABLE_TYPE, EGL.EGL_OPENGL_BIT, EGL.EGL_NONE], c, 1, n)
x = EGL.eglCreateContext(d, c[0], EGL.EGL_NO_CONTEXT, [EGL.EGL_CONTEXT_MAJOR_VERSION, 3, EGL.EGL_CONTEXT_MINOR_VERSION, 3, EGL.EGL_CONTEXT_OPENGL_PROFILE_MASK, 1, EGL.EGL_NONE])
EGL.eglMakeCurrent(d, EGL.EGL_NO_SURFACE, EGL.EGL_NO_SURFACE, x)
t = time.time(); R = M.Renderer(); print(GL.glGetString(GL.GL_RENDERER).decode(), 'start-up %.2f s' % (time.time() - t))
W, H = 720, 500; tex = GL.glGenTextures(1); GL.glBindTexture(GL.GL_TEXTURE_2D, tex); GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, W, H, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, None)
fb = GL.glGenFramebuffers(1); GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, fb); GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0, GL.GL_TEXTURE_2D, tex, 0)
def shot(cam=(0, 52, 1), skin='white', bg=(0, 0, 0), q=(1, 0, 0, 0), btn=(), **k):
    s = P.State().snapshot() | dict(name='test', q=q, btn=frozenset(btn)) | k; R.draw(W, H, s, fb, bg, skin, cam); GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, fb)
    return np.frombuffer(GL.glReadPixels(0, 0, W, H, GL.GL_BGRA, GL.GL_UNSIGNED_BYTE), 'u1').reshape(H, W, 4)[::-1]
r = lambda ax, a: (np.cos(np.radians(a / 2)), *(np.array(ax) * np.sin(np.radians(a / 2))))
a = [shot(cam=(0, 89, 1)), shot(), shot(cam=(180, 8, 1)), shot(cam=(0, -60, 1)), shot(btn=('pl', 'rb', 'south', 'l3', 'select'), rt=1.0, lt=.5, rx=1.0, ry=-.7, hat=(1, 0)),
     shot(cam=(180, 8, 1), btn=('pl', 'rb'), rt=1.0), shot(q=r((0, 0, 1), 40), skin='black'), shot(q=r((1, 0, 0), 60), bg=(0, 1, 0), btn=('pr',)), shot(cam=(25, -35, 1), btn=('pr',), skin='black', bg=(.2, .2, .2))]
t = time.time()
for _ in range(200): shot(rt=1.0)
print('%.2f ms a frame including readback' % ((time.time() - t) * 5))
g = np.vstack([np.hstack(a[i:i + 3]) for i in range(0, 9, 3)]).copy(); cairo.ImageSurface.create_for_data(g, cairo.FORMAT_RGB24, g.shape[1], g.shape[0]).write_to_png(sys.argv[1])
