// Supply the ScreenSaver contract in a nested session without logind.
const {Gio, GLib} = imports.gi;
const path = '/org/gnome/ScreenSaver';
const name = 'org.gnome.ScreenSaver';
const xml = `
<node><interface name="${name}">
  <method name="GetActive"><arg type="b" direction="out"/></method>
  <method name="SetActive"><arg type="b" direction="in"/></method>
  <signal name="ActiveChanged"><arg type="b"/></signal>
</interface></node>`;
let active = false;
const adapter = Gio.DBusExportedObject.wrapJSObject(xml, {
    GetActive() {
        return active;
    },
    SetActive(value) {
        active = value;
        adapter.emit_signal('ActiveChanged', new GLib.Variant('(b)', [value]));
    },
});
const loop = new GLib.MainLoop(null, false);
Gio.bus_own_name(Gio.BusType.SESSION, name, Gio.BusNameOwnerFlags.NONE,
    connection => adapter.export(connection, path), null, () => loop.quit());
loop.run();
