"""Qt side of the per-area font sizes: the base font, the area fonts and the menu classes."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import (
    QApplication, QMenu, QMenuBar, QProxyStyle, QStyle, QStyleOptionMenuItem,
)

from . import fonts


_base_font = None


def process_base_font():
    """The application font as the OS gave it; taken once per process, before any setFont."""
    global _base_font
    if _base_font is None:
        font = QFont(QApplication.font())
        if font.pointSizeF() <= 0:
            font.setPointSizeF(fonts.FALLBACK_BASE_PT)
        _base_font = font
    return QFont(_base_font)


def reset_base_font():
    """Forget the stored base font (for tests that fix their own base)."""
    global _base_font
    _base_font = None


class AreaFonts:
    """Resolve the shared family, per-area overrides and sizes against the system font."""

    def __init__(self, base, preferences):
        self.base = QFont(base)
        self.preferences = preferences

    def base_font(self):
        return self._with_families(self.preferences.data[fonts.COMMON_FAMILY])

    def _with_families(self, *families):
        font = QFont(self.base)
        available = [name for name in families if name and QFontDatabase.hasFamily(name)]
        # Set both attributes explicitly so widgets do not inherit the dialog font.
        font.setFamilies(list(dict.fromkeys(available + self.base.families())))
        font.setPointSizeF(self.base.pointSizeF())
        return font

    def percent(self, area):
        return self.preferences.data[fonts.AREA_BY_ID[area].key]

    def pt(self, area, percent=None):
        spec = fonts.AREA_BY_ID[area]
        return fonts.effective_pt(self.base.pointSizeF(), self.percent(area) if percent is None else percent,
                                  spec.floored)

    def font(self, area, percent=None, *, family=None, common_family=None):
        if family is None:
            family = self.preferences.data[fonts.FAMILY_BY_AREA[area]]
        if common_family is None:
            common_family = self.preferences.data[fonts.COMMON_FAMILY]
        font = self._with_families(family, common_family)
        font.setPointSizeF(self.pt(area, percent))
        return font

    def edge(self):
        return fonts.icon_edge(self.percent("toolbar"))


class AreaMenu(QMenu):
    """A menu that carries the menu area's font (popups do not inherit one from their parent)."""

    def __init__(self, fonts_, parent):
        super().__init__(parent)
        self.fonts = fonts_
        self.setFont(fonts_.font("menu"))

    def addMenu(self, *args):
        return add_area_menu(self, *args)


class MenuBarFontStyle(QProxyStyle):
    """Qt 6.12's windows11 style draws menu bar items at a fixed size and ignores the widget's font.

    This style lets the base style draw the item without its text, then draws the text itself with the
    widget's font, centred in the item.
    """

    def drawControl(self, element, option, painter, widget=None):
        if element != QStyle.ControlElement.CE_MenuBarItem or widget is None:
            super().drawControl(element, option, painter, widget)
            return
        item = QStyleOptionMenuItem(option)
        text, item.text = item.text, ""
        super().drawControl(element, item, painter, widget)
        painter.save()
        painter.setFont(widget.font())
        self.drawItemText(painter, item.rect, int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextShowMnemonic),
                          item.palette, bool(item.state & QStyle.StateFlag.State_Enabled), text,
                          QPalette.ColorRole.WindowText)
        painter.restore()


class AreaMenuBar(QMenuBar):
    def __init__(self, fonts_, parent):
        super().__init__(parent)
        self.fonts = fonts_
        self.proxy_style = None  # setStyle does not take ownership, so the style is kept here
        self.apply_font()

    def apply_font(self):
        font = self.fonts.font("menu")
        self.setFont(font)
        # The Windows 11 style draws its own text font, so use the proxy for any visible font change.
        base = self.fonts.base
        custom = font.pointSizeF() != base.pointSizeF() or font.family() != base.family()
        wanted = QApplication.style().objectName() == "windows11" and custom
        if wanted and self.proxy_style is None:
            self.proxy_style = MenuBarFontStyle("windows11")
            self.setStyle(self.proxy_style)
        elif not wanted and self.proxy_style is not None:
            self.setStyle(None)
            self.proxy_style = None
        # The menu Qt makes for the items that do not fit is a popup too; it takes the menu area's font.
        for menu in self.findChildren(QMenu, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if not isinstance(menu, AreaMenu):
                menu.setFont(font)

    def addMenu(self, *args):
        return add_area_menu(self, *args)


def fit_dialog_font(dialog, fonts_, parent):
    """Lower the dialog's font from the dialog area's size until its smallest size fits the screen.

    The floor is 7 pt. The dialog is also resized to the available space, so it can always be reached
    and saved even at 300%. Decided once, when the dialog opens.
    """
    available = parent.screen().availableGeometry()
    frame, inner = parent.frameGeometry(), parent.geometry()
    limit = QSize(available.width() - (frame.width() - inner.width()),
                  available.height() - (frame.height() - inner.height()))
    pt = fonts_.pt("dialog")
    font = fonts_.font("dialog")
    while True:
        font.setPointSizeF(pt)
        dialog.setFont(font)
        dialog.layout().activate()
        hint = dialog.minimumSizeHint()
        if (hint.width() <= limit.width() and hint.height() <= limit.height()) or pt <= fonts.FLOOR_PT:
            break
        pt = max(fonts.FLOOR_PT, pt - .5)
    dialog.resize(min(dialog.width(), limit.width()), min(dialog.height(), limit.height()))
    return pt


def add_area_menu(owner, *args):
    """addMenu(title) and addMenu(icon, title) create an AreaMenu; addMenu(menu) passes through."""
    if args and isinstance(args[0], QMenu):
        return QMenu.addMenu(owner, args[0]) if isinstance(owner, QMenu) else QMenuBar.addMenu(owner, args[0])
    menu = AreaMenu(owner.fonts, owner)
    if len(args) == 1:
        menu.setTitle(args[0])
    else:
        menu.setIcon(args[0])
        menu.setTitle(args[1])
    (QMenu if isinstance(owner, QMenu) else QMenuBar).addMenu(owner, menu)
    return menu
