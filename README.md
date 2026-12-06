<p align="center">
  <img src="potter_polygon_cutter/icon.png" alt="Potter icon" width="128">
</p>

<h1 align="center">Potter – Polygon Cutter</h1>

<p align="center">
  A QGIS map tool that cuts polygons the way you digitise: with a line, a free polygon shape,
  a rectangle at any angle, or a circle.<br>
  Validated, topology-safe results. Works on QGIS 3.44 (Qt5) and QGIS 4.x (Qt6).
</p>

---

## Features

- **Four ways to cut**: line, free polygon shape, rotatable rectangle and circle, all from one toolbar button with a drop-down.
- **Digitises like *Split Features***: left-click adds a point, right-click finishes, Backspace removes the last point, Esc cancels.
- **Safe by design**: every result is checked *before* anything is written. If a check fails, nothing is changed.
- **Topology-aware**: new vertices are also added to neighbouring polygons, so shared edges stay consistent (no gaps in other CRSs).
- **Attributes handled for you**: split pieces and cut-out polygons can inherit the parent's attributes.
- **Filter**: limit which polygons can be cut with any QGIS expression.
- **One undo step**: each cut is a single edit command, so `Ctrl+Z` reverts it.
- **Keyboard shortcuts**: every tool is registered in *Settings ▸ Keyboard Shortcuts*.

## Requirements

| | |
|---|---|
| QGIS | 3.44 – 4.99 |
| Qt | Qt5 (QGIS 3.x) and Qt6 (QGIS 4.x) |
| Layer | An editable **polygon** vector layer |

## Installation

### From the QGIS Plugin Manager

1. *Plugins ▸ Manage and Install Plugins…*
2. Search for **Potter** and click *Install Plugin*.

### From a ZIP file

1. Download the latest `potter_polygon_cutter_*.zip` from the [Releases](../../releases) page.
2. *Plugins ▸ Manage and Install Plugins… ▸ Install from ZIP* and select the file.

### Manually from source

1. Copy the `potter_polygon_cutter` folder into your QGIS profile's `python/plugins` folder
   (open it via *Settings ▸ User Profiles ▸ Open Active Profile Folder*).
2. Restart QGIS and enable **Potter - Polygon Cutter** in the Plugin Manager.

## Usage

Select a polygon layer in the **Layers** panel, then pick a tool from the drop-down next to the Potter button
(or from *Vector ▸ Potter - Polygon Cutter*). The button remembers the tool you used last.

| Tool | How to use |
|---|---|
| **Default (line / polygon)** | Click points **1 and 2** to start a line. From point 3 on, one click type **continues the line**, the other **switches to polygon mode** (see below). Right-click to finish. |
| **Rectangle** | Click **2 points** to set one side (any direction, so the rectangle can be rotated), move the cursor to set the **width** (either side of the line), then click to finish. |
| **Circle** | Click the **centre**, then click a point on the circle. |

Common keys: **Right-click** = finish (default tool) / cancel (rectangle, circle) · **Backspace** = remove last point · **Esc** = cancel.
Snapping follows your project's snapping settings.

### Default tool: line mode

Hold **Ctrl** and click for points 3, 4, … to keep extending the line, then right-click.
Every polygon the line crosses **edge to edge** is split in two (or more), and the attributes are copied to every piece.
The new pieces are selected afterwards. Both ends of the line must lie outside the polygon.

### Default tool: polygon mode

After point 2, a plain click (no Ctrl) on point 3 or later switches to polygon mode. Right-click to finish.
The parent polygon gets a hole, and a new polygon fills it exactly (minus any other objects in the layer, such as buildings).
Polygons that lie entirely inside the cut area are left unchanged and are not treated as parents.

> The Ctrl behaviour can be swapped in *Settings* (Ctrl = polygon, plain click = line).

### Rectangle and circle

Both work like polygon mode: the shape you draw is cut out of the parent polygon, and the same options apply.
The circle is drawn as a 128-vertex polygon.

## Settings

Open *Vector ▸ Potter - Polygon Cutter ▸ Potter - Settings*.

| Option | Description |
|---|---|
| **Parent polygon filter** | A QGIS expression, e.g. `"class" = 'Garden'`. Empty = all polygons can be cut. |
| **Keep the cut-out polygon** | Keep the cut-out area as a new feature. If off, the cut area is left empty. |
| **Copy attributes from the parent** | New cut-out polygons inherit the parent's attributes. |
| **Open the attribute form** | Open the attribute form after cutting (when one polygon is created). |
| **Ctrl key function** | Choose whether Ctrl+click continues the line (default) or switches to polygon mode. |

The first three options apply to polygon, rectangle and circle cuts.

## Keyboard shortcuts

No default keys are assigned, to avoid clashes. Go to *Settings ▸ Keyboard Shortcuts*, search for **Potter**
and assign your own keys to the tools you use.

## How results are validated

Before writing to the layer, every result must pass all of these checks:

- every new polygon is valid, non-empty and single-part;
- results do not overlap each other;
- nothing lies outside the parent polygon;
- no parent area is lost (other than the area you intentionally cut out).

If any check fails, you get a message and **nothing is changed**.

## Notes

- The layer stays in **edit mode** after a cut. Remember to *Save Edits*.
- Shapes are drawn in the map canvas CRS and transformed to the layer CRS. For a layer in a different CRS, a circle may look slightly different from the preview but stays valid.
- Cutting needs the layer to be editable. If it is not, Potter switches it to edit mode.

## Development

```
potter/
├── potter_polygon_cutter/   # the plugin (this folder is what gets zipped)
│   ├── __init__.py
│   ├── plugin.py
│   ├── metadata.txt
│   ├── icon.png
│   ├── icon_rect.png
│   ├── icon_circle.png
│   └── LICENSE
├── README.md
└── LICENSE
```

Build an installable ZIP (the ZIP must contain the `potter_polygon_cutter` folder at its top level):

```bash
zip -r potter_polygon_cutter.zip potter_polygon_cutter -x "*__pycache__*"
```

## Issues and feedback

Found a bug or have an idea? Please [open an issue](https://github.com/damskrey/potter/issues).
When reporting a problem, include your QGIS version, the layer type and CRS, and the message shown in the message bar.

## License

Potter – Polygon Cutter is free software, released under the
**GNU General Public License v3.0 or later**. See [LICENSE](LICENSE).
