import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

// Desktop side of Kything's "magnetic" pointer: a flick of the stick jumps to
// the nearest clickable thing. ~/Apps/kything/magnet.py finds the targets
// (accessibility tree, or a screenshot + detector); it needs a few things only
// the shell knows on Wayland: where the focused window is, where the pointer
// is, a way to put the pointer somewhere, and screenshots.
export const IFACE = `<node><interface name="org.nick.KythingMagnet">
  <method name="FocusInfo"><arg type="s" direction="out"/></method>
  <method name="Pointer">
    <arg type="d" name="x" direction="out"/>
    <arg type="d" name="y" direction="out"/>
  </method>
  <method name="Warp">
    <arg type="d" name="x" direction="in"/>
    <arg type="d" name="y" direction="in"/>
  </method>
  <method name="Highlight">
    <arg type="i" name="x" direction="in"/>
    <arg type="i" name="y" direction="in"/>
    <arg type="i" name="width" direction="in"/>
    <arg type="i" name="height" direction="in"/>
  </method>
  <method name="Screenshot">
    <arg type="i" name="x" direction="in"/>
    <arg type="i" name="y" direction="in"/>
    <arg type="i" name="width" direction="in"/>
    <arg type="i" name="height" direction="in"/>
    <arg type="s" name="path" direction="out"/>
  </method>
</interface></node>`;

const rect = r => [r.x, r.y, r.width, r.height];

export class Magnet {
    constructor() {
        const seat = global.stage.context.get_backend().get_default_seat();
        this._ptr = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        this._shotPath = GLib.build_filenamev([GLib.get_user_runtime_dir(), 'kything-magnet.png']);
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, this);
        this._dbus.export(Gio.DBus.session, '/org/nick/KythingMagnet');
        this._owner = Gio.bus_own_name(Gio.BusType.SESSION, 'org.nick.KythingMagnet',
            Gio.BusNameOwnerFlags.REPLACE, null, null, null);
    }

    destroy() {
        this._dbus?.unexport();
        this._dbus = null;
        if (this._owner)
            Gio.bus_unown_name(this._owner);
        this._owner = 0;
        this._box?.destroy();
        this._box = null;
        this._ptr = null;
    }

    FocusInfo() {
        const win = global.display.focus_window;
        const mon = global.display.get_current_monitor();
        const info = {monitor: rect(global.display.get_monitor_geometry(mon))};
        if (win) {
            Object.assign(info, {
                pid: win.get_pid(),
                title: win.get_title() ?? '',
                wmclass: win.get_wm_class() ?? '',
                x11: win.get_client_type() === Meta.WindowClientType.X11,
                fullscreen: win.is_fullscreen(),
                frame: rect(win.get_frame_rect()),
                buffer: rect(win.get_buffer_rect()),
                window_monitor: rect(global.display.get_monitor_geometry(win.get_monitor())),
            });
        }
        return JSON.stringify(info);
    }

    Pointer() {
        const [x, y] = global.get_pointer();
        return [x, y];
    }

    Warp(x, y) {
        // A real motion event (not seat.warp_pointer), so apps update hover states.
        this._ptr.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
    }

    Highlight(x, y, width, height) {
        if (!this._box) {
            this._box = new St.Widget({
                reactive: false,
                style: 'border: 3px solid rgba(120, 190, 255, 0.95); border-radius: 6px;' +
                       'background-color: rgba(120, 190, 255, 0.12);',
            });
            Main.uiGroup.add_child(this._box);
        }
        const pad = 3;
        const box = this._box;
        box.remove_all_transitions();
        Main.uiGroup.set_child_above_sibling(box, null);
        box.set_position(x - pad, y - pad);
        box.set_size(width + 2 * pad, height + 2 * pad);
        box.opacity = 255;
        box.show();
        box.ease({
            opacity: 0,
            delay: 250,
            duration: 300,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => box.hide(),
        });
    }

    async ScreenshotAsync([x, y, width, height], invocation) {
        try {
            this._box?.hide();
            const file = Gio.File.new_for_path(this._shotPath);
            const stream = file.replace(null, false, Gio.FileCreateFlags.NONE, null);
            try {
                const shooter = new Shell.Screenshot();
                await new Promise((resolve, reject) => {
                    shooter.screenshot_area(x, y, width, height, stream, (o, res) => {
                        try {
                            o.screenshot_area_finish(res);
                            resolve();
                        } catch (e) {
                            reject(e);
                        }
                    });
                });
            } finally {
                stream.close(null);
            }
            invocation.return_value(new GLib.Variant('(s)', [this._shotPath]));
        } catch (e) {
            invocation.return_dbus_error('org.nick.KythingMagnet.Error', `Screenshot failed: ${e.message}`);
        }
    }
}
