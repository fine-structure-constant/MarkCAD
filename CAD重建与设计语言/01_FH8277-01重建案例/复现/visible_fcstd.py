"""Persist FreeCAD GUI visibility and the initial view in a native document."""

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import FreeCAD as App


_qt_app = None


def initialize_gui():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import FreeCADGui as Gui
    from PySide import QtWidgets

    global _qt_app
    _qt_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    Gui.showMainWindow()
    return Gui


def set_display(doc, final_name, gui):
    final = doc.getObject(final_name)
    if final is None or final.Shape.isNull():
        raise ValueError(f"Missing displayable result: {final_name}")
    for obj in doc.Objects:
        obj.ViewObject.Visibility = obj.Name == final_name
    final.ViewObject.ShapeColor = (0.65, 0.76, 0.86)
    final.ViewObject.LineColor = (0.20, 0.25, 0.30)
    final.ViewObject.DisplayMode = "Flat Lines"
    view = gui.activeDocument().activeView()
    view.viewIsometric()
    view.fitAll()


def save_visible(doc, final_name, path, gui):
    set_display(doc, final_name, gui)
    doc.saveAs(str(path))
    with ZipFile(path) as native:
        if "GuiDocument.xml" not in native.namelist():
            raise RuntimeError("FreeCAD did not persist its GUI view state.")


def repair(path, final_name, screenshot=None):
    gui = initialize_gui()
    path = path.resolve()
    doc = App.openDocument(str(path))
    with TemporaryDirectory(prefix="fc-visible-", dir=path.parent) as scratch:
        staged = Path(scratch) / path.name
        try:
            save_visible(doc, final_name, staged, gui)
        finally:
            App.closeDocument(doc.Name)
        doc = App.openDocument(str(staged))
        try:
            result = doc.getObject(final_name)
            if not result.ViewObject.Visibility or not result.Shape.isValid():
                raise RuntimeError("The saved GUI document reopened with a hidden or invalid solid.")
            if screenshot:
                _qt_app.processEvents()
                gui.activeDocument().activeView().saveImage(str(screenshot.resolve()), 980, 820, "Current")
                if not screenshot.is_file() or not screenshot.stat().st_size:
                    raise RuntimeError("The FreeCAD viewport did not produce a screenshot.")
        finally:
            App.closeDocument(doc.Name)
        staged.replace(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--result", default="Housing")
    parser.add_argument("--screenshot", type=Path, help="Capture the reopened native viewport.")
    args = parser.parse_args()
    repair(args.native, args.result, args.screenshot)
    print(f"Saved and reopened with a visible solid: {args.native}")
