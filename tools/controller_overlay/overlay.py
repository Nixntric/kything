#!/usr/bin/env python3
"""Controller Overlay: a live 3D controller in a window, for OBS.

Tilt, sticks, triggers, buttons and back paddles follow the real pad. The pad is only read, never grabbed.
In OBS: Window Capture plus a Chroma Key (press G for the green background).

Mouse: drag to look around, scroll to zoom, double-click to reset the view.
Settings are in the menu at the top, which also shows their keys. Pressing both sticks in on the pad faces it forward again.
overlay.py --replay FILE plays a recording instead of the real pad."""
import json, os, sys, threading
os.environ.setdefault('PYOPENGL_PLATFORM', 'egl')
import gi
gi.require_version('Gtk', '4.0'); gi.require_version('Gdk', '4.0')
from gi.repository import Gtk, Gdk, Gio, GLib
from OpenGL import GL
import model3d, padinput

CONF = os.path.join(GLib.get_user_config_dir(), 'controller-overlay.json')
HOME = [0.0, 52.0, 1.0]
BEHIND = (180.0, 12.0, 1.0)


class Overlay(Gtk.ApplicationWindow):
    def __init__(self, app, state):
        super().__init__(application=app, title='Controller Overlay', default_width=720, default_height=520)
        self.state, self.cam, self.r, self.shown, self.both = state, list(HOME), None, None, False
        self.opt = dict(skin='white', green=False, motion=True)
        try: self.opt |= {k: v for k, v in json.load(open(CONF)).items() if type(v) is type(self.opt.get(k))}
        except (OSError, ValueError, AttributeError): pass
        if self.opt['skin'] not in model3d.SKINS: self.opt['skin'] = 'white'
        self.area = Gtk.GLArea(hexpand=True, vexpand=True); self.area.set_auto_render(False); self.set_child(self.area)
        self.area.connect('realize', self.realize_gl); self.area.connect('unrealize', self.unrealize_gl); self.area.connect('render', self.render_gl); self.area.connect('resize', lambda *_: self.touch())
        self.area.add_tick_callback(self.tick); self.build_menu(app)
        k = Gtk.EventControllerKey(); k.connect('key-pressed', self.key); self.add_controller(k)
        d = Gtk.GestureDrag(); d.connect('drag-begin', lambda *_: setattr(self, 'grab', tuple(self.cam))); d.connect('drag-update', self.drag); self.area.add_controller(d)
        c = Gtk.GestureClick(); c.connect('pressed', lambda _g, n, *_: n == 2 and self.look(*HOME)); self.area.add_controller(c)
        w = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL); w.connect('scroll', self.scroll); self.area.add_controller(w)

    def touch(self): self.shown = None

    def look(self, *cam): self.cam = list(cam); self.touch()

    def drag(self, _g, dx, dy):
        a, b, z = self.grab; self.look(a - dx * .4, max(-89, min(89, b + dy * .4)), z)

    def scroll(self, _c, _dx, dy): self.look(*self.cam[:2], max(.4, min(3, self.cam[2] * .9 ** dy))); return True

    def build_menu(self, app):
        def toggle(name, key, on, off):
            """A checkable setting: on/off are the values stored in self.opt."""
            act = Gio.SimpleAction.new_stateful(name, None, GLib.Variant('b', self.opt[key] == on))
            def change(a, v): a.set_state(v); self.opt[key] = on if v.get_boolean() else off; self.save(); self.touch()
            act.connect('change-state', change); self.add_action(act)

        def command(name, f): a = Gio.SimpleAction.new(name, None); a.connect('activate', lambda *_: f()); self.add_action(a)
        toggle('motion', 'motion', True, False); toggle('black', 'skin', 'black', 'white'); toggle('green', 'green', True, False)
        command('forward', self.face_forward); command('behind', lambda: self.look(*(HOME if abs(self.cam[0]) > 90 else BEHIND)))
        command('reset', lambda: self.look(*HOME)); command('quit', self.close)
        menu = Gio.Menu()
        for rows in ((('Follow motion', 'motion', 'm'), ('Black controller', 'black', 'c'), ('Green background', 'green', 'g')),
                     (('Face forward', 'forward', 'r'), ('Front / behind', 'behind', 'v'), ('Reset view', 'reset', '0')), (('Quit', 'quit', 'q'),)):
            part = Gio.Menu(); menu.append_section(None, part)
            for label, name, k in rows: part.append(label, 'win.' + name); app.set_accels_for_action('win.' + name, [k])
        self.menu = Gtk.MenuButton(icon_name='open-menu-symbolic', menu_model=menu, tooltip_text='Settings', primary=True)
        bar = Gtk.HeaderBar(); bar.pack_end(self.menu); self.set_titlebar(bar)

    def face_forward(self): self.state.recentre(); self.touch()

    def save(self):
        try:
            with open(CONF, 'w') as f: json.dump(self.opt, f)
        except OSError: pass

    def key(self, _c, val, *_):
        if val != Gdk.KEY_Escape or self.menu.get_active(): return False
        self.close(); return True

    def tick(self, *_):
        s = self.state.snapshot(); both = {'l3', 'r3'} <= s['btn']
        if both and not self.both: self.state.recentre(); s = self.state.snapshot()
        self.both = both
        s['q'] = tuple(round(c, 3) for c in s['q']) if self.opt['motion'] else (1.0, 0.0, 0.0, 0.0)  # sensor noise alone should not cause redraws
        if s != self.shown: self.shown = s; self.area.queue_render()
        return True

    def realize_gl(self, a):
        a.make_current()
        if a.get_error(): sys.exit('OpenGL is not available: ' + a.get_error().message)
        self.r = model3d.Renderer(); self.touch()

    def unrealize_gl(self, _a): self.r = None

    def render_gl(self, a, _ctx):
        s = self.shown or self.state.snapshot(); k = a.get_scale_factor(); fb = int(GL.glGetIntegerv(GL.GL_FRAMEBUFFER_BINDING))
        self.r.draw(max(1, a.get_width() * k), max(1, a.get_height() * k), s, fb, (0, 1, 0) if self.opt['green'] else (0, 0, 0), self.opt['skin'], self.cam); return True


def main():
    state = padinput.State(); app = Gtk.Application(application_id='local.nick.ControllerOverlay')
    app.connect('activate', lambda a: (a.get_active_window() or Overlay(a, state)).present())
    if '--replay' in sys.argv:
        i = sys.argv.index('--replay') + 1
        if i >= len(sys.argv): sys.exit('--replay needs a file')
        job, args = padinput.replay, (state, sys.argv[i], lambda: None)
    else: job, args = padinput.run, (state, lambda: None)
    threading.Thread(target=job, args=args, daemon=True).start(); sys.exit(app.run([]))


if __name__ == '__main__': main()
