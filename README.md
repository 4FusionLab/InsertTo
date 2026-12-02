# InsertTo

Insert SVG artwork into an Autodesk Fusion sketch at its physical size or scale it to a selected frame.

[Русская версия](README.ru.md) · [Report an issue](https://github.com/4FusionLab/InsertTo/issues)

## Insert an SVG

1. Edit a sketch and open **Insert → Smart Insert → SVG**.
2. Choose the SVG file. For **Frame**, select a shaded profile or a closed sketch contour. You can select one edge of an isolated closed chain or select the segments individually.
3. Choose a scale mode and check the preview and dimensions. Click **Insert** to keep the curves, or **Cancel** to discard the preview.

| Scale | Placement |
| --- | --- |
| Fit | Centers the SVG page and scales it proportionally until one dimension meets the frame. |
| Stretch | Scales width and height independently to fill the frame. |
| Original size | Preserves the SVG page size. Choose one of nine anchors to align matching corners, edge midpoints or centers on the page and frame. |

A rectangular frame follows its sketch edges, including rotated rectangles. Other closed contours supply their bounding rectangle along the sketch axes. Curves can extend outside an irregular contour. Placement includes blank margins in the SVG page. A 50 mm page stays 50 mm wide in **Original size**. SVGs using pixels use 96 px per inch. The result consists of the vector curves supported by Fusion’s SVG importer.

## Verified in Fusion

On macOS, Fusion 2706.1.17 produced a 50 × 50 mm sketch from a 50 mm medallion SVG. A 50 × 20 mm test drawing in an 80 × 60 mm frame measured 80 × 32 mm in **Fit** and 80 × 60 mm in **Stretch**. Native Windows acceptance is pending.

## Install from source

In Fusion, open **Scripts and Add-Ins**, add the repository’s inner `InsertTo` folder (the folder containing `InsertTo.manifest`), and start **InsertTo**. For a local ZIP and the automated checks, see [Development](docs/DEVELOPMENT.md).
