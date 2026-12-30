"""Tab groups and independent windows for the same terminal views."""

from itertools import count

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QSizePolicy,
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from .models import one_line
from .shell import button, label, literal
from .window_geometry import watch_window


def shortcut(owner, name, sequence, callback):
    action = QAction(name, owner)
    action.setShortcut(QKeySequence(sequence))
    action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
    action.triggered.connect(callback)
    owner.addAction(action)
    return action


def hint(control, sequence):
    control.setToolTip(f"{control.text()} ({QKeySequence(sequence).toString(QKeySequence.NativeText)})")


def endpoint(host):
    if host.protocol == "serial":
        return f"Serial  {host.address} · {host.baud_rate} baud · {host.serial_format}"
    address = f"[{host.address}]" if ":" in host.address else host.address
    return f"{host.protocol.upper()}  {address}:{host.port}"


class Address(QLabel):
    """Keep both ends of a long device address visible at the smallest split."""

    def __init__(self, text, details):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setObjectName("sessionAddress")
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setToolTip(literal(details))
        self.setAccessibleName(details)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.address = text

    def resizeEvent(self, event):
        super().resizeEvent(event)
        metrics = self.fontMetrics()
        protocol, separator, address = self.address.partition("  ")
        if separator and metrics.horizontalAdvance(self.address) > self.width():
            self.setText(protocol + "\n" + metrics.elidedText(address, Qt.ElideMiddle, self.width()))
        else:
            self.setText(metrics.elidedText(self.address, Qt.ElideMiddle, self.width()))


class SessionView(QWidget):
    """Common identity and window actions, also used before a connection exists."""

    def __init__(self, main, host):
        super().__init__()
        self.main = main
        self.find_focused = False
        self.number = next(main.session_area.numbers) if hasattr(main, "session_area") else 1
        self.profile_id = host.id if host else None
        self.name = one_line(host.name) if host else "Unavailable device"
        address = endpoint(host) if host else "No saved device"
        self.details = f"#{self.number}  {self.name}\n{address}"
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)
        row = QHBoxLayout()
        row.setContentsMargins(8, 6, 8, 0)
        row.setSpacing(6)
        self.badge = label(f"#{self.number}", "sessionBadge")
        row.addWidget(self.badge)
        row.addWidget(Address(address, self.details), 1)
        self.move_button = button("Split right", self.move_other, kind="compact")
        self.pop_button = button("Pop out", self.toggle_window, kind="compact")
        self.close_button = button("Close session", self.close_view, kind="compact")
        for control in (self.move_button, self.pop_button, self.close_button):
            row.addWidget(control)
        self.close_button.hide()
        self.body.addLayout(row)
        shortcut(self, "Move to other pane", "Ctrl+Shift+M", self.move_other)
        shortcut(self, "Pop out or dock back", "Ctrl+Shift+O", self.toggle_window)
        shortcut(self, "Close session", "Ctrl+Shift+W", self.close_view)
        hint(self.close_button, "Ctrl+Shift+W")

    def configure(self, detached, move_text=""):
        self.move_button.setVisible(not detached)
        self.close_button.setVisible(detached)
        self.move_button.setText(move_text or "Split right")
        self.move_button.setEnabled(bool(move_text))
        self.pop_button.setText("Dock back" if detached else "Pop out")
        hint(self.pop_button, "Ctrl+Shift+O")
        if move_text:
            hint(self.move_button, "Ctrl+Shift+M")
        else:
            self.move_button.setToolTip("Open another session to split the view.")

    def indicate_focus(self, focus):
        here = focus is not None and self.isAncestorOf(focus) and self.window().isActiveWindow()
        status = " FOCUS" if here else ""
        if here and focus is getattr(self, "find_input", None):
            self.find_focused = True
        elif here and focus is getattr(self, "terminal", None):
            self.find_focused = False
            if self.terminal.connected and self.terminal.accepts_input():
                status = " INPUT"
        self.badge.setText(f"#{self.number}{status}")
        if bool(self.badge.property("active")) != here:
            self.badge.setProperty("active", here)
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # An inactive pane's status or background is not a typing target.
            self.setFocus()
        super().mousePressEvent(event)

    def move_other(self):
        self.main.session_area.move_other(self)

    def toggle_window(self):
        area = self.main.session_area
        if self in area.detached:
            area.dock(self)
        else:
            area.pop_out(self)

    def close_view(self):
        self.main.close_pane(self)

    def focus_view(self):
        # A layout command in Find must not send the next character to the host.
        if self.find_focused and not self.find_bar.isHidden():
            self.find_input.setFocus()
        else:
            self.terminal.setFocus()


class SessionWindow(QMainWindow):
    """The window manager's close action returns the view to its tab group."""

    def __init__(self, area, pane, origin, index):
        super().__init__()
        self.area, self.origin, self.index = area, origin, index
        self.resize(max(620, pane.width()), max(400, pane.height()))
        watch_window(self, fit_on_show=True)
        # Windows would otherwise treat e.g. Ctrl+Shift+J as a line feed.
        for key in ("Shift+J", "Shift+N", "Shift+S", "Shift+Left", "Shift+Right",
                    "PgUp", "PgDown", "Tab", "Shift+Tab"):
            shortcut(self, "Tab controls", f"Ctrl+{key}", lambda: None)
        self.install(pane)

    def install(self, pane):
        self.setWindowTitle(f"#{pane.number}  {pane.name}  ·  PiNT Terminal")
        self.setCentralWidget(pane)
        pane.configure(True)
        pane.show()  # Removing a tab explicitly hides the widget.

    def closeEvent(self, event):
        pane = self.centralWidget()
        if pane is not None and not self.area.dock(pane):
            event.ignore()
            return
        event.accept()


class SessionArea(QWidget):
    """Each pane belongs to one tab group or one window. Only MainWindow stops workers."""

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.numbers = count(1)
        self.detached = {}
        self._watching_quit = False
        self.swap_button = button("Swap sides", self.swap_sides)
        hint(self.swap_button, "Ctrl+Shift+S")
        self.windows_button = button("Windows")
        self.windows_menu = QMenu(self.windows_button)
        self.windows_button.setMenu(self.windows_menu)
        self.windows_menu.aboutToShow.connect(self.window_choices)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.empty = QFrame()
        self.empty.setObjectName("panel")
        empty = QVBoxLayout(self.empty)
        empty.setSpacing(12)
        empty.addStretch()
        self.message = label("", "section")
        self.help = label("", "muted")
        empty.addWidget(self.message, alignment=Qt.AlignCenter)
        empty.addWidget(self.help, alignment=Qt.AlignCenter)
        self.dock_all_button = button("Dock all", self.dock_all, True)
        empty.addWidget(self.dock_all_button, alignment=Qt.AlignCenter)
        empty.addWidget(button("Open vault", lambda: main.show_page(0), glyph="vault"), alignment=Qt.AlignCenter)
        empty.addStretch()
        layout.addWidget(self.empty)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setObjectName("sessions")
        self.splitter.setHandleWidth(9)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter)
        self.first = self.make_tabs()
        self.second = self.make_tabs()
        self.active_group = self.first
        shortcut(self, "Swap sides", "Ctrl+Shift+S", self.swap_sides)
        shortcut(self, "Focus other pane", "Ctrl+Shift+J", self.focus_other)
        shortcut(self, "Move divider left", "Ctrl+Shift+Left", lambda: self.adjust_split(-40))
        shortcut(self, "Move divider right", "Ctrl+Shift+Right", lambda: self.adjust_split(40))
        QApplication.instance().focusChanged.connect(self.focus_changed)
        self.refresh()

    def watch_quit(self):
        if self._watching_quit != bool(self.detached):
            self._watching_quit = bool(self.detached)
            app = QApplication.instance()
            if self._watching_quit:
                app.installEventFilter(self)
            else:
                app.removeEventFilter(self)

    def eventFilter(self, receiver, event):
        # Qt Quit closes top-level windows in arbitrary order. Resolve the
        # workspace first so a cancelled Quit cannot dock any of its windows.
        if event.type() == QEvent.Quit and receiver is QApplication.instance():
            if self.main.closing_workspace or not self.main.close():
                event.ignore()
                return True
        return False

    def make_tabs(self):
        tabs = QTabWidget()
        tabs.setTabsClosable(True)
        tabs.setMovable(True)
        tabs.setUsesScrollButtons(True)
        tabs.setElideMode(Qt.ElideRight)
        tabs.setMinimumWidth(356)
        tabs.tabCloseRequested.connect(lambda i: self.main.close_pane(tabs.widget(i)))
        tabs.currentChanged.connect(lambda _: self.tab_changed(tabs))
        tabs.tabBarClicked.connect(lambda i: self.click_tab(tabs, i))
        for name, key, step in (("Next tab", "PgDown", 1), ("Previous tab", "PgUp", -1)):
            action = shortcut(tabs, name, f"Ctrl+{key}", lambda checked=False, d=step: self.cycle(tabs, d))
            action.setShortcuts([action.shortcut(), QKeySequence("Ctrl+Tab" if step == 1 else "Ctrl+Shift+Tab")])
        bar = tabs.tabBar()
        bar.setContextMenuPolicy(Qt.CustomContextMenu)
        bar.customContextMenuRequested.connect(lambda pos: self.tab_menu(tabs, pos))
        self.splitter.addWidget(tabs)
        return tabs

    def tab_menu(self, tabs, position):
        bar = tabs.tabBar()
        pane = tabs.widget(bar.tabAt(position))
        if pane is None:
            return
        menu = QMenu(self)
        menu.addAction(pane.move_button.text(), pane.move_other).setEnabled(pane.move_button.isEnabled())
        menu.addAction("Pop out", pane.toggle_window)
        menu.addAction("Swap sides", self.swap_sides).setEnabled(self.split())
        menu.addSeparator()
        menu.addAction("Close session", pane.close_view)
        menu.exec(bar.mapToGlobal(position))
        menu.deleteLater()

    @staticmethod
    def click_tab(tabs, index):
        # macOS can leave focus in the opposite terminal on a tab click,
        # even if the clicked tab becomes current.
        if index >= 0 and QApplication.mouseButtons() & Qt.LeftButton:
            tabs.setCurrentIndex(index)
            tabs.currentWidget().focus_view()

    @staticmethod
    def cycle(tabs, step):
        if tabs.count():
            tabs.setCurrentIndex((tabs.currentIndex() + step) % tabs.count())
            tabs.currentWidget().focus_view()

    def tab_changed(self, tabs):
        self.refresh()
        if tabs.isVisible() and tabs.currentWidget() and tabs.tabBar().hasFocus():
            tabs.currentWidget().focus_view()

    def focus_changed(self, previous, focus):
        for tabs in (self.first, self.second):
            if focus is not None and tabs.isAncestorOf(focus):
                self.active_group = tabs
            if pane := tabs.currentWidget():
                pane.indicate_focus(focus)
        for pane in self.detached:
            pane.indicate_focus(focus)

    def tabs_for(self, pane):
        for tabs in (self.first, self.second):
            if tabs.indexOf(pane) >= 0:
                return tabs
        return None

    def split(self):
        return bool(self.first.count() and self.second.count())

    def surviving_group(self):
        if self.active_group.count():
            return self.active_group
        return self.second if self.second.count() else self.first

    def other(self, group):
        return self.second if group is self.first else self.first

    def refresh(self):
        self.watch_quit()
        groups = [tabs for tabs in (self.first, self.second) if tabs.count()]
        self.first.setVisible(bool(self.first.count()))
        self.second.setVisible(bool(self.second.count()))
        self.splitter.setVisible(bool(groups))
        self.empty.setVisible(not groups)
        self.swap_button.setVisible(self.split())
        self.windows_button.setVisible(bool(self.detached))
        self.windows_button.setText(f"Windows ({len(self.detached)})")
        self.dock_all_button.setVisible(bool(self.detached))
        if not groups:
            if self.detached:
                self.message.setText("All sessions are in separate windows")
                self.help.setText("Choose a session under Windows, or bring them all back here.")
            else:
                self.message.setText("No open sessions")
                self.help.setText("Choose an SSH, Telnet or serial device in the vault to connect.")
        for tabs in groups:
            if self.split():
                move = "Move right" if self.splitter.indexOf(tabs) == 0 else "Move left"
            else:
                move = "Split right" if tabs.count() > 1 else ""
            for i in range(tabs.count()):
                tabs.widget(i).configure(False, move)
        self.focus_changed(None, QApplication.focusWidget())

    def insert(self, pane, tabs=None, index=-1):
        tabs = tabs or self.surviving_group()
        title = pane.name.replace("&", "&&")
        index = tabs.insertTab(index, pane, f"#{pane.number}  {title}")
        tabs.setTabToolTip(index, literal(pane.details))
        tabs.setCurrentWidget(pane)
        self.refresh()

    def replace(self, placeholder, pane):
        if placeholder in self.detached:
            window = self.detached[placeholder]
            window.takeCentralWidget()
            # Dock all needs the original removal order, even after Connect.
            self.detached = {pane if item is placeholder else item: owner
                             for item, owner in self.detached.items()}
            window.install(pane)
        else:
            tabs = self.tabs_for(placeholder)
            index = tabs.indexOf(placeholder)
            self.insert(pane, tabs, index)
            tabs.removeTab(tabs.indexOf(placeholder))
        placeholder.deleteLater()
        self.refresh()

    def move_other(self, pane):
        source = self.tabs_for(pane)
        if source is None or (not self.split() and source.count() < 2):
            return
        target = self.other(source)
        splitting = not self.split()
        if splitting and self.splitter.indexOf(source) != 0:
            self.splitter.insertWidget(0, source)
        source.removeTab(source.indexOf(pane))
        self.insert(pane, target)
        if splitting:
            self.splitter.setSizes([1000, 1000])
        pane.focus_view()

    def swap_sides(self):
        if self.split():
            sizes = self.splitter.sizes()
            self.splitter.insertWidget(0, self.splitter.widget(1))
            self.splitter.setSizes(sizes)
            self.refresh()

    def focus_other(self):
        if self.split():
            self.other(self.active_group).currentWidget().focus_view()

    def adjust_split(self, delta):
        if self.split():
            left, right = self.splitter.sizes()
            self.splitter.setSizes([max(1, left + delta), max(1, right - delta)])

    def pop_out(self, pane):
        source = self.tabs_for(pane)
        if source is None:
            return
        index = source.indexOf(pane)
        source.removeTab(index)
        window = SessionWindow(self, pane, source, index)
        self.detached[pane] = window
        self.refresh()
        window.show()
        window.activateWindow()
        pane.focus_view()
        return window

    def take_window(self, pane):
        window = self.detached.pop(pane)
        window.takeCentralWidget()
        window.hide()
        window.deleteLater()
        self.drop_choices()
        return window

    def dock(self, pane, *, fallback_start=None):
        if pane not in self.detached or self.main.closing_workspace:
            return False
        # Qt deletes a question along with its window, so keep the window until it is answered.
        if any(question.isVisible() for question in self.detached[pane].findChildren(QDialog)):
            return False
        window = self.take_window(pane)
        target = window.origin if window.origin.count() else self.surviving_group()
        index = window.index
        if target is not window.origin:
            index = -1 if fallback_start is None else fallback_start + window.index
        self.insert(pane, target, index)
        self.main.show_page(1)
        self.bring_forward(self.main)
        pane.focus_view()
        return True

    def dock_all(self):
        # Undo removals in reverse within each group. Restore the surviving
        # group first so the collapsed group's indices follow its last tab.
        for origin in sorted((self.first, self.second), key=lambda tabs: not tabs.count()):
            start = self.surviving_group().count()
            for pane, window in reversed(list(self.detached.items())):
                if window.origin is origin:
                    self.dock(pane, fallback_start=start)

    @staticmethod
    def bring_forward(window):
        if window.isMinimized():
            window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
        window.raise_()
        window.activateWindow()

    def drop_choices(self):
        """QMenu.clear() leaves submenus behind, each holding a session that may since have closed."""
        for entry in self.windows_menu.findChildren(QMenu):
            entry.deleteLater()

    def window_choices(self):
        menu = self.windows_menu
        self.drop_choices()
        menu.clear()
        for pane, window in self.detached.items():
            name = f"#{pane.number}  {pane.name.replace('&', '&&')}"
            entry = menu.addMenu(menu.fontMetrics().elidedText(name, Qt.ElideRight, 320))
            entry.addAction("Show window", lambda checked=False, w=window: self.bring_forward(w))
            entry.addAction("Dock back", lambda checked=False, p=pane: self.dock(p))
        menu.addSeparator()
        menu.addAction("Dock all", self.dock_all)

    def remove(self, pane):
        if pane in self.detached:
            self.take_window(pane)
        elif tabs := self.tabs_for(pane):
            tabs.removeTab(tabs.indexOf(pane))
        pane.deleteLater()
        self.refresh()

    def shutdown(self):
        for window in self.detached.values():
            window.hide()
            window.deleteLater()
        self.detached.clear()
        self.watch_quit()
