"""A single optional arrangement inside the existing encrypted workspace."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from .connect_dialog import saved_choices
from .session_area import SessionView, SessionWindow, endpoint
from .shell import button, label
from .window_geometry import restore_position, save_position


KEY = "session_layout"


def device(workspace, profile_id):
    matches = [host for host in workspace.hosts if host.id == profile_id]
    if len(matches) == 1 and matches[0].protocol in ("ssh", "telnet", "serial"):
        return matches[0]
    return None


def _target(workspace, host):
    if host.protocol == "ssh":
        return saved_choices(workspace, host.protocol, host.address).get(host.id)
    return host.name, host.group, endpoint(host), host.flow_control


class Placeholder(SessionView):
    """No transport, timer, resolved credentials or recording until Connect."""

    def __init__(self, main, profile_id):
        host = device(main.workspace, profile_id)
        super().__init__(main, host)
        self.body.addStretch()
        self.body.addWidget(label("Disconnected", "section"), alignment=Qt.AlignCenter)
        self.target = _target(main.workspace, host) if host else None
        if self.target:
            title = self.target.title if host.protocol == "ssh" else f"{host.group} / {host.name}"
            description = f"{title}\n{endpoint(host)}"
            self.action = button("Connect", self.connect_device, True)
        else:
            if host:
                description = (f"{host.group} / {host.name}\n{endpoint(host)}\n"
                               "Give these saved logins different device names in the vault.")
            else:
                description = ("This device is no longer available." if profile_id else
                               "One-off sessions have no saved device.")
            self.action = button("Open vault", self.open_vault, True)
        summary = label(description, "muted")
        summary.setWordWrap(True)
        summary.setAlignment(Qt.AlignCenter)
        summary.setMinimumWidth(1)
        summary.setContentsMargins(12, 8, 12, 8)
        self.body.addWidget(summary)
        self.body.addWidget(self.action, alignment=Qt.AlignCenter)
        self.body.addStretch()

    def focus_view(self):
        self.action.setFocus()

    def open_vault(self):
        self.main.show_page(0)
        self.main.session_area.bring_forward(self.main)

    def connect_device(self):
        host = device(self.main.workspace, self.profile_id)
        if not host or not self.target or self.target != _target(self.main.workspace, host):
            QMessageBox.warning(self.window(), "Saved device changed",
                                "Check the current device in the vault and open a new session there.")
            return
        self.main.open_terminal(host, placeholder=self)


def snapshot(area):
    # A quick connect, including a Desktop request, has no persistent device ID.
    def reference(pane):
        return pane.profile_id if device(area.main.workspace, pane.profile_id) else None

    groups = []
    for side in range(2):
        tabs = area.splitter.widget(side)
        groups.append({"tabs": [reference(tabs.widget(i)) for i in range(tabs.count())],
                       "current": tabs.currentIndex()})
    windows = [{"profile": reference(pane), "side": area.splitter.indexOf(window.origin),
                "index": window.index, "rect": save_position(window)}
               for pane, window in area.detached.items()]
    return {"version": 1, "groups": groups, "widths": area.splitter.sizes(),
            "main": save_position(area.main), "windows": windows}


def valid(data):
    """Check shape and bound widget allocation before creating any views."""
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        return False
    groups, windows, widths = data.get("groups"), data.get("windows"), data.get("widths")
    if not isinstance(groups, list) or len(groups) != 2 or not isinstance(windows, list):
        return False
    if (not isinstance(widths, list) or len(widths) != 2
            or any(type(w) is not int or not 0 <= w <= 1_000_000 for w in widths)):
        return False
    # An imported workspace must not open an unbounded number of native windows.
    if len(windows) > 32:
        return False
    ids = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("tabs"), list) or len(group["tabs"]) > 128:
            return False
        current = group.get("current")
        if type(current) is not int or not -1 <= current < len(group["tabs"]):
            return False
        ids.extend(group["tabs"])
    for window in windows:
        if (not isinstance(window, dict) or type(window.get("side")) is not int or window["side"] not in (0, 1)
                or type(window.get("index")) is not int or not 0 <= window["index"] <= 1_000_000):
            return False
        ids.append(window.get("profile"))
    return all(key is None or isinstance(key, str) for key in ids)


def change_layout(area, *, clear=False):
    main = area.main
    settings = main.workspace.settings
    previous = settings.get(KEY)
    if clear:
        if QMessageBox.question(main, "Forget layout", "Remove the saved layout? Open sessions will stay where they are.",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        settings.pop(KEY, None)
    else:
        data = snapshot(area)
        if not valid(data):
            QMessageBox.warning(main, "Layout too large",
                                "Save up to 128 tabs per side and 32 separate windows in a layout.")
            return
        settings[KEY] = data
    try:
        main.workspace.save()
    except Exception as exc:
        if previous is None:
            settings.pop(KEY, None)
        else:
            settings[KEY] = previous
        QMessageBox.warning(main, "Cannot save layout", str(exc))
        return
    area.forget_button.setVisible(not clear)
    message = "Saved layout removed" if clear else "Layout saved in the encrypted workspace · Sessions reopen disconnected"
    main.statusBar().showMessage(message)


def restore_layout(area):
    """Restore only inert views. Show detached windows when the main window opens."""
    main = area.main
    settings = main.workspace.settings
    area.forget_button.setVisible(KEY in settings)
    if KEY not in settings:
        return False
    data = settings[KEY]
    if not valid(data):
        main.statusBar().showMessage("Could not restore the saved terminal layout. The vault is available.")
        return False
    restore_position(main, data.get("main"))
    for side, group in enumerate(data["groups"]):
        tabs = area.splitter.widget(side)
        for profile in group["tabs"]:
            area.insert(Placeholder(main, profile), tabs)
        tabs.setCurrentIndex(group["current"])
    if area.split():
        widths = data["widths"]
        area.splitter.setSizes(widths if all(widths) else [1000, 1000])
    for entry in data["windows"]:
        pane = Placeholder(main, entry.get("profile"))
        origin = area.splitter.widget(entry["side"])
        window = SessionWindow(area, pane, origin, entry["index"])
        restore_position(window, entry.get("rect"))
        area.detached[pane] = window
    area.refresh()
    return True
