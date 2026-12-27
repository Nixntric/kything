import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {Magnet} from './magnet.js';

// 1. When a text field asks for the OSK, GNOME's Keyboard.open() never updates
//    Main.layoutManager.keyboardIndex, so the keyboard stays on the primary
//    monitor. Keep that index pointed at the focused window's monitor.
// 2. D-Bus org.nick.OskToggle.Toggle() shows/hides the keyboard right away
//    (used by ~/Apps/kything on L2). The a11y "screen keyboard" setting is
//    only switched on while the keyboard is showing, so it never pops up on
//    its own; when it hides (for any reason) the setting goes back off.
// 3. D-Bus org.nick.KythingMagnet (magnet.js): focused-window geometry, pointer
//    position/warp, a target highlight and screenshots for Kything's magnetic
//    pointer.
const IFACE = `<node><interface name="org.nick.OskToggle">
  <method name="Toggle"/>
  <method name="Show"/>
  <method name="Hide"/>
</interface></node>`;
const SCHEMA = 'org.gnome.desktop.a11y.applications';
const KEY = 'screen-keyboard-enabled';

export default class OskFollowFocus extends Extension {
    enable() {
        this._a11y = new Gio.Settings({schema_id: SCHEMA});
        this._displayId = global.display.connect('notify::focus-window', () => this._sync());
        this._monitorsId = Main.layoutManager.connect('monitors-changed', () => this._sync());
        this._kbdId = Main.keyboard.connect('visibility-changed', () => this._onVisibility());
        this._sync();

        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, this);
        this._dbus.export(Gio.DBus.session, '/org/nick/OskToggle');
        this._owner = Gio.bus_own_name(Gio.BusType.SESSION, 'org.nick.OskToggle',
            Gio.BusNameOwnerFlags.REPLACE, null, null, null);
        this._magnet = new Magnet();
    }

    disable() {
        this._magnet?.destroy();
        this._magnet = null;
        global.display.disconnect(this._displayId);
        Main.layoutManager.disconnect(this._monitorsId);
        Main.keyboard.disconnect(this._kbdId);
        this._dbus?.unexport();
        this._dbus = null;
        if (this._owner)
            Gio.bus_unown_name(this._owner);
        this._owner = 0;
        if (this._offId)
            GLib.source_remove(this._offId);
        this._offId = 0;
        this._a11y = null;
    }

    _sync() {
        const win = global.display.focus_window;
        if (!win)
            return;
        const monitor = win.get_monitor();
        if (monitor >= 0 && monitor !== Main.layoutManager.keyboardIndex)
            Main.layoutManager.keyboardIndex = monitor;
    }

    Toggle() {
        if (Main.keyboard.visible)
            this.Hide();
        else
            this.Show();
    }

    Show() {
        if (this._offId) {
            GLib.source_remove(this._offId);
            this._offId = 0;
        }
        if (!this._a11y.get_boolean(KEY))
            this._a11y.set_boolean(KEY, true);
        if (!Main.keyboard.keyboardActor)
            Main.keyboard._syncEnabled(); // create it now rather than on the settings signal
        this._sync();
        Main.keyboard.keyboardActor?.open(true);
    }

    Hide() {
        Main.keyboard.close();
        this._scheduleOff();
    }

    _onVisibility() {
        if (Main.keyboard.visible)
            this._sync();
        else
            this._scheduleOff();
    }

    // Turn the setting off after the slide-down animation, so text fields
    // don't pop the keyboard up by themselves until it's asked for again.
    _scheduleOff() {
        if (this._offId)
            return;
        this._offId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => {
            this._offId = 0;
            if (!Main.keyboard.visible && this._a11y.get_boolean(KEY))
                this._a11y.set_boolean(KEY, false);
            return GLib.SOURCE_REMOVE;
        });
    }
}
