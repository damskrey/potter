# Potter - Polygon Cutter - QGIS plugin
# SPDX-License-Identifier: GPL-3.0-or-later
import math
import os
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon, QColor
from qgis.PyQt.QtWidgets import (QDialog, QFormLayout, QLineEdit, QCheckBox,
                                 QDialogButtonBox, QLabel, QVBoxLayout, QComboBox,
                                 QToolButton, QMenu)
try:                                    # Qt6 (QGIS 4): QAction lives in QtGui
    from qgis.PyQt.QtGui import QAction
except ImportError:                     # Qt5 (QGIS 3.x): QAction lives in QtWidgets
    from qgis.PyQt.QtWidgets import QAction
from qgis.core import (Qgis, QgsProject, QgsVectorLayer, QgsGeometry, QgsPointXY, QgsFeatureRequest,
                       QgsExpression, QgsExpressionContext, QgsExpressionContextUtils,
                       QgsVectorLayerUtils, QgsWkbTypes, QgsCoordinateTransform, QgsSettings,
                       QgsPointLocator, QgsMessageLog)
from qgis.gui import QgsMapTool, QgsRubberBand, QgsSnapIndicator


def log_exc(where, ex):
    """Non-fatal problem: write it to the QGIS log (tab "Potter") instead of hiding it."""
    QgsMessageLog.logMessage("%s: %s" % (where, ex), "Potter")


try:
    POLY = Qgis.GeometryType.Polygon
    LINE = Qgis.GeometryType.Line
except Exception:
    POLY = QgsWkbTypes.PolygonGeometry
    LINE = QgsWkbTypes.LineGeometry

try:
    LV = {0: Qgis.MessageLevel.Info, 1: Qgis.MessageLevel.Warning, 2: Qgis.MessageLevel.Critical}
except Exception:
    LV = {0: Qgis.Info, 1: Qgis.Warning, 2: Qgis.Critical}

MIN_AREA = 1e-9  # discard microscopic slivers
S = "potter_polygon_cutter/"

def hint_text(ctrl_line):
    if ctrl_line:
        l, p = "hold Ctrl + click", "plain click"
    else:
        l, p = "plain click", "hold Ctrl + click"
    return ("Potter: points 1 & 2 = LINE | %s on point 3+ = continue the LINE | "
            "%s on point 3+ = POLYGON mode | right-click = finish | Backspace = remove point | Esc = cancel"
            % (l, p))


def ctrl_is_line():
    """True: Ctrl+click continues the line, plain click switches to polygon (default).
    False: Ctrl+click switches to polygon, plain click continues the line."""
    return QgsSettings().value(S + "ctrl_line", True, type=bool)


# ----------------------------------------------------------------------
# geometry utilities
# ----------------------------------------------------------------------
def is_poly_layer(lyr):
    return isinstance(lyr, QgsVectorLayer) and lyr.isSpatial() and \
        QgsWkbTypes.geometryType(lyr.wkbType()) == POLY


def min_area_for(layer):
    """Sliver threshold in the layer CRS area units: 1e-9 deg^2 (~12 m^2) is far too
    large for a geographic layer, so a much smaller threshold is used there."""
    return 1e-14 if layer.crs().isGeographic() else MIN_AREA


def poly_parts(geom, min_area=MIN_AREA):
    """List of valid single-part polygons from any geometry."""
    out = []
    if geom is None or geom.isNull() or geom.isEmpty():
        return out
    if not geom.isGeosValid():
        geom = geom.makeValid()
        if geom is None or geom.isNull():
            return out

    def walk(g):
        if g.isMultipart():
            for p in g.asGeometryCollection():
                walk(p)
        elif QgsWkbTypes.geometryType(g.wkbType()) == POLY and g.area() > min_area:
            if g.isGeosValid():
                out.append(g)
            else:
                fixed = g.makeValid()
                if fixed is not None and not fixed.isNull():
                    out.extend(poly_parts(fixed, min_area))
    walk(geom)
    return out


def parent_parts(geom):
    """Valid single-part pieces of a parent geometry."""
    return poly_parts(geom, 0.0)


def union(geoms):
    return geoms[0] if len(geoms) == 1 else QgsGeometry.unaryUnion(geoms)


def fit_type(layer, geom):
    """Match single/multi geometry to the layer type."""
    if QgsWkbTypes.isMultiType(layer.wkbType()):
        geom = QgsGeometry(geom)
        geom.convertToMultiType()
    return geom


def vkey(v, nd):
    """Rounded vertex key, so tiny float differences are not treated as a new vertex."""
    return (round(v.x(), nd), round(v.y(), nd))


def op_success(res):
    try:
        return res == Qgis.GeometryOperationResult.Success
    except Exception:
        return res == 0


def passes(feat, expr, ctx):
    if expr is None:
        return True
    ctx.setFeature(feat)
    return bool(expr.evaluate(ctx))


def verify(base, untouched, created, allowed_loss, ma):
    """Check the result BEFORE writing to the layer:
    - every new polygon is valid, non-empty and single-part;
    - all results (untouched parts + new parts) do not overlap each other;
    - nothing lies outside the parent polygon;
    - no parent area is lost (except what is intended: allowed_loss)."""
    try:
        for g in created:
            if g is None or g.isNull() or g.isEmpty() or g.isMultipart() or not g.isGeosValid():
                return False
            if g.area() <= ma:
                return False
        allg = list(untouched) + list(created)
        if not allg:
            return abs(base.area() - allowed_loss) <= max(ma * 10, base.area() * 1e-6)
        total = sum(g.area() for g in allg)
        u = union(allg)
        if u is None or u.isNull():
            return False
        tol = max(ma * 10, base.area() * 1e-6)
        if abs(u.area() - total) > tol:                       # overlapping
            return False
        if u.difference(base).area() > tol:                   # outside the parent
            return False
        if abs(base.area() - u.area() - allowed_loss) > tol:  # lost / extra area
            return False
        return True
    except Exception:
        return False


# ----------------------------------------------------------------------
# settings dialog
# ----------------------------------------------------------------------
class SettingsDlg(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Potter - Settings")
        s = QgsSettings()
        lay = QVBoxLayout(self)
        form = QFormLayout()
        lay.addLayout(form)
        self.ed = QLineEdit(s.value(S + "filter", "", type=str))
        self.ed.setPlaceholderText("empty = all polygons; e.g. \"class\" = 'Garden'")
        form.addRow("Parent polygon filter (QGIS expression):", self.ed)
        self.c_keep = QCheckBox("Polygon / rectangle / circle: keep the cut-out polygon as a new feature "
                                "(if off, the cut area is left empty)")
        self.c_keep.setChecked(s.value(S + "keep", True, type=bool))
        self.c_copy = QCheckBox("Polygon / rectangle / circle: copy attributes from the parent polygon")
        self.c_copy.setChecked(s.value(S + "copy", True, type=bool))
        self.c_form = QCheckBox("Polygon / rectangle / circle: open the attribute form after cutting")
        self.c_form.setChecked(s.value(S + "form", True, type=bool))
        for c in (self.c_keep, self.c_copy, self.c_form):
            form.addRow(c)
        self.cb_ctrl = QComboBox()
        self.cb_ctrl.addItem("Ctrl+click = continue the LINE, plain click = POLYGON (default)", True)
        self.cb_ctrl.addItem("Ctrl+click = POLYGON, plain click = continue the LINE", False)
        self.cb_ctrl.setCurrentIndex(0 if ctrl_is_line() else 1)
        form.addRow("Ctrl key function on point 3 and later (default tool):", self.cb_ctrl)
        lay.addWidget(QLabel(
            "How to use (works like Split Features):\n"
            "  - Points 1 and 2 = LINE. From point 3 on, one click type (set by the Ctrl option above)\n"
            "    continues the LINE (polyline), the other switches to POLYGON mode.\n"
            "    Right-click = finish.\n"
            "  - The line must pass through the polygon from edge to edge; every polygon the line\n"
            "    crosses is split and its attributes are copied.\n\n"
            "Rectangle: click 2 points for one side (any angle), move the cursor to set the width,\n"
            "  click to finish. Circle: click the centre, then a point on the circle.\n"
            "  Both cut like polygon mode. Backspace = remove point, right-click / Esc = cancel.\n\n"
            "Keyboard shortcut: Settings > Keyboard Shortcuts, search for \"Potter\".\n\n"
            "Polygons that lie entirely inside the cut area (polygon mode),\n"
            "e.g. buildings, are left unchanged and are not treated as parents."))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def save(self):
        s = QgsSettings()
        s.setValue(S + "filter", self.ed.text().strip())
        s.setValue(S + "keep", self.c_keep.isChecked())
        s.setValue(S + "copy", self.c_copy.isChecked())
        s.setValue(S + "form", self.c_form.isChecked())
        s.setValue(S + "ctrl_line", bool(self.cb_ctrl.currentData()))


# ----------------------------------------------------------------------
# map tool
# ----------------------------------------------------------------------
class CutTool(QgsMapTool):
    """Digitising works like Split Features: left-click adds a point, right-click finishes.
    - Points 1 and 2 are always part of the LINE.
    - Point 3 onwards: one click type continues the LINE, the other switches to POLYGON mode.
      Which is which is set in Settings (ctrl_line):
      ctrl_line=True  -> Ctrl+click = line, plain click = polygon (default)
      ctrl_line=False -> Ctrl+click = polygon, plain click = line."""

    def __init__(self, canvas, plugin):
        super().__init__(canvas)
        self.plugin = plugin
        self.pts = []
        self.flags = []      # True if the click on point i means 'continue the line'
        self.ctrl_line = ctrl_is_line()
        self.cur = None      # last cursor position (snapped)
        self.ctrl = False
        self.rb = QgsRubberBand(canvas, POLY)
        self.rb.setColor(QColor(255, 193, 7, 90))
        self.rb.setStrokeColor(QColor(255, 160, 0))
        self.rb.setWidth(2)
        self.rl = QgsRubberBand(canvas, LINE)
        self.rl.setColor(QColor(220, 30, 30))
        self.rl.setWidth(2)
        self.ind = QgsSnapIndicator(canvas)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def activate(self):
        super().activate()
        try:
            self.ctrl_line = ctrl_is_line()
            self.plugin.iface.mainWindow().statusBar().showMessage(hint_text(self.ctrl_line), 20000)
        except Exception as ex:
            log_exc("show status bar hint", ex)

    def polygon_mode(self):
        """Polygon mode if any point from the 3rd on was clicked as a 'polygon' click."""
        return any(not f for f in self.flags[2:])

    def _refresh(self):
        self.rb.reset(POLY)
        self.rl.reset(LINE)
        if not self.pts:
            return
        if self.polygon_mode():
            pts = list(self.pts) + ([self.cur] if self.cur is not None else [])
            for i, p in enumerate(pts):
                self.rb.addPoint(p, i == len(pts) - 1)
        else:
            pts = list(self.pts)
            # the segment to the cursor is only shown if the next click would continue the line
            if self.cur is not None and (len(pts) == 1 or self.ctrl == self.ctrl_line):
                pts.append(self.cur)
            for i, p in enumerate(pts):
                self.rl.addPoint(p, i == len(pts) - 1)

    def reset(self):
        self.pts = []
        self.flags = []
        self.rb.reset(POLY)
        self.rl.reset(LINE)

    def canvasMoveEvent(self, e):
        self.ind.setMatch(e.mapPointMatch())
        self.cur = QgsPointXY(e.snapPoint())
        self.ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if self.pts:
            self._refresh()

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            p = QgsPointXY(e.snapPoint())
            self.ind.setMatch(e.mapPointMatch())
            if self.pts and p.compare(self.pts[-1], 1e-12):
                return                                  # duplicate point ignored
            ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.pts.append(p)
            self.flags.append(ctrl == self.ctrl_line)   # True = click continues the line
            self.cur = p
            self.ctrl = ctrl
            self._refresh()
        elif e.button() == Qt.MouseButton.RightButton:
            self._finish()

    def _finish(self):
        pts = list(self.pts)
        poly = self.polygon_mode()
        self.reset()
        if poly:
            self.plugin.cut(pts)                        # polygon mode (>= 3 points)
        elif len(pts) >= 2:
            self.plugin.cut_line(pts)                   # line mode (2 or more points)
        elif pts:
            self.plugin.msg("At least 2 points are needed to cut with a line.", 1)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.reset()
            e.accept()
        elif e.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            if self.pts:
                self.pts.pop()
                self.flags.pop()
                self._refresh()
            e.accept()
        elif e.key() == Qt.Key.Key_Control:
            self.ctrl = True
            if self.pts:
                self._refresh()
            e.accept()

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_Control:
            self.ctrl = False
            if self.pts:
                self._refresh()
            e.accept()

    def deactivate(self):
        self.reset()
        self.ind.setMatch(QgsPointLocator.Match())
        super().deactivate()

    def cleanup(self):
        """Remove the rubber bands from the canvas scene (called on plugin unload)."""
        self.reset()
        try:
            scene = self.canvas().scene()
            for rb in (self.rb, self.rl):
                scene.removeItem(rb)
        except Exception as ex:
            log_exc("remove rubber bands", ex)


class ShapeTool(QgsMapTool):
    """Rectangle / circle cutter. After the last click it cuts exactly like polygon mode.
    - rect  : click 1 + click 2 = one side (any direction, so the rectangle can be rotated);
              then move the cursor to set the width (either side of that line);
              click 3 = finish.
    - circle: click 1 = centre, click 2 = a point on the circle.
    Right-click / Esc cancels; Backspace removes the last point."""

    def __init__(self, canvas, plugin, kind):
        super().__init__(canvas)
        self.plugin = plugin
        self.kind = kind            # "rect" or "circle"
        self.p0 = None
        self.p1 = None              # rect only: second point of the first side
        self.cur = None
        self.rb = QgsRubberBand(canvas, POLY)
        self.rb.setColor(QColor(255, 193, 7, 90))
        self.rb.setStrokeColor(QColor(255, 160, 0))
        self.rb.setWidth(2)
        self.rl = QgsRubberBand(canvas, LINE)
        self.rl.setColor(QColor(220, 30, 30))
        self.rl.setWidth(2)
        self.ind = QgsSnapIndicator(canvas)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def activate(self):
        super().activate()
        try:
            if self.kind == "rect":
                t = "click 2 points = one side | move to set the width, click = finish"
            else:
                t = "click the centre, then a point on the circle"
            self.plugin.iface.mainWindow().statusBar().showMessage(
                "Potter (%s): %s | Backspace = remove point | right-click / Esc = cancel"
                % (self.kind, t), 20000)
        except Exception as ex:
            log_exc("show status bar hint", ex)

    def shape_points(self, cur):
        """Vertex list (canvas CRS, ring not closed) for the shape under the cursor, or []."""
        p0 = self.p0
        if p0 is None:
            return []
        if self.kind == "rect":
            p1 = self.p1
            if p1 is None:
                return []
            dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
            length = math.hypot(dx, dy)
            if length == 0:
                return []
            nx, ny = -dy / length, dx / length              # unit normal of the first side
            w = (cur.x() - p1.x()) * nx + (cur.y() - p1.y()) * ny   # signed width
            if abs(w) <= length * 1e-9:
                return []
            return [QgsPointXY(p0.x(), p0.y()), QgsPointXY(p1.x(), p1.y()),
                    QgsPointXY(p1.x() + nx * w, p1.y() + ny * w),
                    QgsPointXY(p0.x() + nx * w, p0.y() + ny * w)]
        r = p0.distance(cur)
        if r <= 0:
            return []
        ring = QgsGeometry.fromPointXY(p0).buffer(r, 32).asPolygon()
        return list(ring[0][:-1]) if ring and ring[0] else []

    def _refresh(self):
        self.rb.reset(POLY)
        self.rl.reset(LINE)
        if self.p0 is None or self.cur is None:
            return
        if self.kind == "rect" and self.p1 is None:
            # step 1: only the first side (a line from point 1 to the cursor)
            self.rl.addPoint(self.p0, False)
            self.rl.addPoint(self.cur, True)
            return
        pts = self.shape_points(self.cur)
        if pts:
            for i, p in enumerate(pts):
                self.rb.addPoint(p, i == len(pts) - 1)
        elif self.kind == "rect":
            # width still zero: keep showing the first side
            self.rl.addPoint(self.p0, False)
            self.rl.addPoint(self.p1, True)

    def reset(self):
        self.p0 = None
        self.p1 = None
        self.cur = None
        self.rb.reset(POLY)
        self.rl.reset(LINE)

    def canvasMoveEvent(self, e):
        self.ind.setMatch(e.mapPointMatch())
        self.cur = QgsPointXY(e.snapPoint())
        if self.p0 is not None:
            self._refresh()

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            p = QgsPointXY(e.snapPoint())
            self.ind.setMatch(e.mapPointMatch())
            if self.p0 is None:                          # first point
                self.p0 = p
                self.cur = p
                return
            if self.kind == "rect" and self.p1 is None:  # rectangle: second point of the side
                if p.compare(self.p0, 1e-12):
                    return                               # duplicate point ignored
                self.p1 = p
                self.cur = p
                self._refresh()
                return
            pts = self.shape_points(p)                   # last click: finish
            if len(pts) < 3:
                self.plugin.msg("The shape is empty - move the cursor away from the line "
                                "(or the centre) before the last click.", 1)
                return
            self.reset()
            self.plugin.cut(pts)
        elif e.button() == Qt.MouseButton.RightButton:
            self.reset()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.reset()
            e.accept()
        elif e.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            if self.p1 is not None:
                self.p1 = None
            else:
                self.p0 = None
            self._refresh()
            e.accept()

    def deactivate(self):
        self.reset()
        self.ind.setMatch(QgsPointLocator.Match())
        super().deactivate()

    def cleanup(self):
        """Remove the rubber bands from the canvas scene (called on plugin unload)."""
        self.reset()
        try:
            scene = self.canvas().scene()
            for rb in (self.rb, self.rl):
                scene.removeItem(rb)
        except Exception as ex:
            log_exc("remove rubber bands", ex)


# ----------------------------------------------------------------------
# plugin
# ----------------------------------------------------------------------
class Potter:
    def __init__(self, iface):
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.act_tool = None        # default: line / polygon (combined)
        self.act_rect = None
        self.act_circle = None
        self.act_set = None
        self.tool = None
        self.tool_rect = None
        self.tool_circle = None
        self.menu = None
        self.plugin_menu = None
        self.btn = None
        self.btn_action = None
        self._modes = []

    def _icon(self, name):
        return QIcon(os.path.join(os.path.dirname(__file__), name))

    def initGui(self):
        win = self.iface.mainWindow()
        self.tool = CutTool(self.canvas, self)
        self.tool_rect = ShapeTool(self.canvas, self, "rect")
        self.tool_circle = ShapeTool(self.canvas, self, "circle")

        # (action, tool, object name, text, icon file)
        self.act_tool = QAction(self._icon("icon.png"), "Potter - Default (line / polygon)", win)
        self.act_rect = QAction(self._icon("icon_rect.png"), "Potter - Rectangle (polygon cutter)", win)
        self.act_circle = QAction(self._icon("icon_circle.png"), "Potter - Circle (polygon cutter)", win)
        # object names are required to appear in Keyboard Shortcuts
        self.act_tool.setObjectName("potterPolygonCutterTool")
        self.act_rect.setObjectName("potterPolygonCutterRect")
        self.act_circle.setObjectName("potterPolygonCutterCircle")
        self._modes = [(self.act_tool, self.tool), (self.act_rect, self.tool_rect),
                       (self.act_circle, self.tool_circle)]
        for act, tool in self._modes:
            act.setCheckable(True)
            tool.setAction(act)
            act.triggered.connect(lambda checked=False, t=tool, a=act: self.activate_tool(t, a))

        self.act_set = QAction("Potter - Settings (polygon cutter)", win)
        self.act_set.setObjectName("potterPolygonCutterSettings")
        self.act_set.triggered.connect(self.settings)

        # toolbar button with a drop-down menu (like the QGIS digitizing technique button);
        # the button shows - and re-triggers - the mode that was chosen last
        self.menu = QMenu(win)
        for act, _ in self._modes:
            self.menu.addAction(act)
        self.btn = QToolButton()
        self.btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.btn.setAutoRaise(True)
        self.btn.setMenu(self.menu)
        last = QgsSettings().value(S + "last_tool", "potterPolygonCutterTool", type=str)
        default = next((a for a, _ in self._modes if a.objectName() == last), self.act_tool)
        self.btn.setDefaultAction(default)
        self.menu.triggered.connect(self._remember)
        try:
            bar = self.iface.pluginToolBar()
            self.btn.setIconSize(bar.iconSize())
            bar.iconSizeChanged.connect(self.btn.setIconSize)
        except Exception as ex:
            log_exc("toolbar icon size", ex)
        self.btn_action = self.iface.addToolBarWidget(self.btn)

        self.plugin_menu = QMenu("Potter - Polygon Cutter", win)
        for act, _ in self._modes:
            self.plugin_menu.addAction(act)
        self.plugin_menu.addAction(self.act_set)
        self._add_to_vector_menu()
        # Register in Settings > Keyboard Shortcuts (no default key, to avoid clashes;
        # the user assigns one there). Shortcuts are stored by QGIS per action name.
        for act in [a for a, _ in self._modes] + [self.act_set]:
            try:
                self.iface.registerMainWindowAction(act, "")
            except Exception as e:   # one failing action must not hide the others
                QgsMessageLog.logMessage("Potter: cannot register shortcut for %s: %s"
                                         % (act.objectName(), e), "Potter")

    def _add_to_vector_menu(self):
        """Put the Potter submenu in the Vector menu, in alphabetical order like QGIS
        does. The menu is created here (not by addPluginToVectorMenu) so its title keeps
        its capital letters."""
        vm = self.iface.vectorMenu()
        try:
            key = self.plugin_menu.title().replace("&", "").lower()
            before = None
            for a in vm.actions():
                m = a.menu()
                if m is not None and m.title().replace("&", "").lower() > key:
                    before = a
                    break
            if before is not None:
                vm.insertMenu(before, self.plugin_menu)
                return
        except Exception as ex:
            log_exc("order Vector menu entry", ex)
        vm.addMenu(self.plugin_menu)

    def unload(self):
        for _, tool in self._modes:
            if self.canvas.mapTool() is tool:
                self.canvas.unsetMapTool(tool)
        for _, tool in self._modes:
            tool.cleanup()
        for act, _ in self._modes:
            self.iface.unregisterMainWindowAction(act)
        self.iface.unregisterMainWindowAction(self.act_set)
        if self.plugin_menu is not None:
            self.iface.vectorMenu().removeAction(self.plugin_menu.menuAction())
            self.plugin_menu.deleteLater()
        if self.btn_action is not None:
            self.iface.removeToolBarIcon(self.btn_action)
        if self.btn is not None:
            self.btn.deleteLater()
        if self.menu is not None:
            self.menu.deleteLater()
        for act in (self.act_tool, self.act_rect, self.act_circle, self.act_set):
            if act is not None:
                act.deleteLater()
        self._modes = []
        self.tool = self.tool_rect = self.tool_circle = None
        self.act_tool = self.act_rect = self.act_circle = self.act_set = None
        self.btn = self.menu = self.btn_action = self.plugin_menu = None

    def _remember(self, action):
        """Drop-down choice: the button now shows this mode; remember it for the next session."""
        self.btn.setDefaultAction(action)
        QgsSettings().setValue(S + "last_tool", action.objectName())

    def msg(self, text, level=0):
        self.iface.messageBar().pushMessage("Potter", text, level=LV.get(level, level), duration=8)

    def activate_tool(self, tool, action):
        self.canvas.setMapTool(tool)
        action.setChecked(True)   # keep the button checked when triggered by a shortcut

    def settings(self):
        d = SettingsDlg(self.iface.mainWindow())
        if d.exec() == QDialog.DialogCode.Accepted:
            d.save()
            self.tool.ctrl_line = ctrl_is_line()
            for _, tool in self._modes:
                tool.reset()

    # ------------------------------------------------------------------
    # shared setup
    # ------------------------------------------------------------------
    def _setup(self):
        layer = self.iface.activeLayer()
        if not is_poly_layer(layer):
            self.msg("Select a polygon layer in the Layers panel first.", 1)
            return None
        s = QgsSettings()
        flt = s.value(S + "filter", "", type=str).strip()
        expr = ctx = None
        if flt:
            expr = QgsExpression(flt)
            if expr.hasParserError():
                self.msg("Invalid filter: " + expr.parserErrorString(), 2)
                return None
            ctx = QgsExpressionContext()
            ctx.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
        return layer, s, expr, ctx

    def _to_layer(self, layer, canvas_pts):
        tr = QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(),
                                    layer.crs(), QgsProject.instance())
        return [tr.transform(p) for p in canvas_pts]

    def _fail_validation(self):
        self.msg("The result failed validation (invalid / overlapping / missing area). "
                 "Nothing was changed.", 2)

    # ------------------------------------------------------------------
    # writing to the layer (used by both modes)
    # ------------------------------------------------------------------
    def _commit(self, layer, plans, known, nd, select_extras, title):
        """plans: list of dict(pf, attrs, untouched, rest, new, new_attrs).
        Returns the list of selected new feature ids, or None on failure (already rolled back)."""
        if not layer.isEditable() and not layer.startEditing():
            self.msg("The layer cannot be edited.", 2)
            return None
        multi = QgsWkbTypes.isMultiType(layer.wkbType())
        sel_ids, check_ids, topo_geoms = [], [], []

        layer.beginEditCommand(title)
        try:
            for pl in plans:
                pf = pl["pf"]
                keep_parts = list(pl["untouched"]) + list(pl["rest"][:1])
                extras = list(pl["rest"][1:])
                if not multi and len(keep_parts) > 1:
                    extras = keep_parts[1:] + extras
                    keep_parts = keep_parts[:1]

                if not keep_parts:
                    layer.deleteFeature(pf.id())
                else:
                    g = keep_parts[0] if len(keep_parts) == 1 else QgsGeometry.collectGeometry(keep_parts)
                    if not layer.changeGeometry(pf.id(), fit_type(layer, g)):
                        raise RuntimeError("changeGeometry failed")
                    check_ids.append(pf.id())
                topo_geoms.extend(pl["rest"])

                for extra in extras:
                    nf = QgsVectorLayerUtils.createFeature(layer, fit_type(layer, extra), pl["attrs"])
                    if not layer.addFeature(nf):
                        raise RuntimeError("addFeature failed")
                    check_ids.append(nf.id())
                    if select_extras:
                        sel_ids.append(nf.id())

                for part in pl["new"]:
                    nf = QgsVectorLayerUtils.createFeature(layer, fit_type(layer, part), pl["new_attrs"])
                    if not layer.addFeature(nf):
                        raise RuntimeError("addFeature failed")
                    check_ids.append(nf.id())
                    sel_ids.append(nf.id())
                    topo_geoms.append(part)

            # New vertices (cut points) must also exist in NEIGHBOURING polygons whose edge is
            # split. Otherwise the neighbour keeps one straight segment while the result polygon
            # bends through that vertex: in another CRS (e.g. UTM) a gap would appear.
            seen = set()
            for g in topo_geoms:
                for v in g.vertices():
                    k = vkey(v, nd)
                    if k in known or k in seen:
                        continue
                    seen.add(k)
                    layer.addTopologicalPoints(QgsPointXY(v.x(), v.y()))

            # final check: every resulting feature must be valid
            for fid in check_ids:
                f = layer.getFeature(fid)
                if not f.isValid():
                    continue
                gg = f.geometry()
                if gg is None or gg.isNull() or not gg.isGeosValid():
                    raise RuntimeError("result is not valid")
        except Exception as ex:
            layer.destroyEditCommand()
            self.msg("Cut failed, changes were rolled back: %s" % ex, 2)
            return None
        layer.endEditCommand()

        layer.removeSelection()
        if sel_ids:
            layer.selectByIds(sel_ids)
        layer.triggerRepaint()
        return sel_ids

    # ------------------------------------------------------------------
    # MODE 1: cut with a line (2 or more points)
    # ------------------------------------------------------------------
    def cut_line(self, canvas_pts):
        st = self._setup()
        if st is None:
            return
        layer, s, expr, ctx = st
        ma = min_area_for(layer)
        pts = self._to_layer(layer, canvas_pts)
        line = QgsGeometry.fromPolylineXY(pts)
        if line is None or line.isNull() or line.length() <= 0:
            self.msg("Invalid line.", 1)
            return

        rect = line.boundingBox()
        rect.grow(max(rect.width(), rect.height()) * 1e-3)
        near = [f for f in layer.getFeatures(QgsFeatureRequest().setFilterRect(rect))]
        nd = 10 if layer.crs().isGeographic() else 6
        known = {vkey(v, nd) for f in near if f.hasGeometry() for v in f.geometry().vertices()}

        pk = set(layer.primaryKeyAttributes())
        nfields = len(layer.fields())
        plans = []
        for pf in near:
            g = pf.geometry()
            if g is None or g.isNull() or not g.intersects(line):
                continue
            if not passes(pf, expr, ctx):
                continue
            parts = parent_parts(g)
            if not parts:
                continue
            untouched, pieces = [], []
            for part in parts:
                if part.intersects(line):
                    h = QgsGeometry(part)
                    out = h.splitGeometry(pts, False)
                    res, newg = out[0], out[1]
                    if op_success(res) and newg:
                        pieces.extend(poly_parts(h, ma))
                        for ng in newg:
                            pieces.extend(poly_parts(ng, ma))
                        continue
                untouched.append(part)
            if len(pieces) < 2:
                continue            # the line does not really split this polygon

            base = union(parts)
            if not verify(base, untouched, pieces, 0.0, ma):
                self._fail_validation()
                return
            plans.append({"pf": pf,
                          "attrs": {i: pf[i] for i in range(nfields) if i not in pk},
                          "untouched": untouched, "rest": pieces,
                          "new": [], "new_attrs": {}})

        if not plans:
            self.msg("The line did not split any polygon. The line must pass through the polygon "
                     "from edge to edge (both ends outside the polygon).", 1)
            return

        sel = self._commit(layer, plans, known, nd, True, "Potter (line)")
        if sel is None:
            return
        self.msg("Done: %d polygon(s) split, %d new polygon(s). The layer is still in edit mode - "
                 "remember to Save Edits." % (len(plans), len(sel)))

    # ------------------------------------------------------------------
    # MODE 2: cut with a polygon (switch from point 3 on)
    # ------------------------------------------------------------------
    def cut(self, canvas_pts):
        st = self._setup()
        if st is None:
            return
        layer, s, expr, ctx = st
        keep = s.value(S + "keep", True, type=bool)
        copy_attr = s.value(S + "copy", True, type=bool)
        open_form = s.value(S + "form", True, type=bool)

        pts = self._to_layer(layer, canvas_pts)
        ma = min_area_for(layer)
        parts_drawn = poly_parts(QgsGeometry.fromPolygonXY([pts]), ma)
        if not parts_drawn:
            self.msg("The drawn polygon is not valid (self-crossing lines?).", 1)
            return
        drawn = union(parts_drawn)

        # find parent polygons & other polygons
        cands, others = [], []
        for f in layer.getFeatures(QgsFeatureRequest().setFilterRect(drawn.boundingBox())):
            g = f.geometry()
            if g is None or g.isNull() or not g.intersects(drawn):
                continue
            is_cand = not drawn.contains(g)
            if is_cand:
                is_cand = passes(f, expr, ctx)
            if is_cand and g.intersection(drawn).area() <= ma:
                is_cand = False
            (cands if is_cand else others).append(f)
        if not cands:
            self.msg("No parent polygon in that area "
                     "(or all are filtered out / lie entirely inside the cut area).", 1)
            return
        other_geoms = [f.geometry() for f in others]

        # vertices that exist before cutting (to find NEW vertices later)
        nd = 10 if layer.crs().isGeographic() else 6
        known = {vkey(v, nd) for f in cands + others for v in f.geometry().vertices()}

        pk = set(layer.primaryKeyAttributes())
        nfields = len(layer.fields())
        plans = []
        for pf in cands:
            pg = pf.geometry()
            parts = parent_parts(pg)
            if not parts:
                continue
            base = union(parts)
            inter = poly_parts(base.intersection(drawn), ma)
            if not inter:
                continue
            raw = union(inter)
            attrs = {i: pf[i] for i in range(nfields) if i not in pk}

            # 1) the parent gets a hole exactly the size of the intersection. Parts of a
            #    multipart parent NOT touched by the cut area stay intact in the original feature.
            untouched, rest = [], []
            for part in parts:
                if part.intersection(drawn).area() > ma:
                    rest.extend(poly_parts(part.difference(raw), ma))
                else:
                    untouched.append(part)

            # 2) new polygon = intersection minus other objects in the layer (buildings etc.)
            new_parts = []
            if keep:
                piece = raw
                hit = [g for g in other_geoms
                       if g.intersects(raw) and g.intersection(raw).area() > ma]
                if hit:
                    piece = raw.difference(union(hit))
                new_parts = poly_parts(piece, ma)
            new_area = sum(g.area() for g in new_parts)

            if not verify(base, untouched, rest + new_parts, raw.area() - new_area, ma):
                self._fail_validation()
                return
            plans.append({"pf": pf, "attrs": attrs,
                          "untouched": untouched, "rest": rest,
                          "new": new_parts, "new_attrs": attrs if copy_attr else {}})

        if not plans:
            self.msg("Nothing to cut.", 1)
            return

        new_ids = self._commit(layer, plans, known, nd, False, "Potter (polygon)")
        if new_ids is None:
            return
        self.msg("Done: %d parent polygon(s) cut, %d new polygon(s). "
                 "The layer is still in edit mode - remember to Save Edits."
                 % (len(plans), len(new_ids)))

        if keep and open_form and len(new_ids) == 1:
            try:
                self.iface.openFeatureForm(layer, layer.getFeature(new_ids[0]), True)
            except Exception as ex:
                log_exc("open feature form", ex)
