# InsertTo

<p align="center"><img src="docs/assets/logo.png" width="104" alt="InsertTo logo"></p>

Place SVGs and trace photos, logos and drawings into closed Autodesk Fusion sketch outlines.

[Download InsertTo](https://github.com/4FusionLab/InsertTo/releases/latest) · [Русская версия](README.ru.md) · [Report an issue](https://github.com/4FusionLab/InsertTo/issues)

## Install

For the tracing preview, use the supplied 1.1.0 candidate ZIP. The published 1.0.0 release contains the SVG command.

1. Extract the supplied ZIP. Stable builds are available on the [releases page](https://github.com/4FusionLab/InsertTo/releases).
2. In Autodesk Fusion, open **Scripts and Add-Ins → Add-Ins** and add the extracted `InsertTo` folder containing `InsertTo.manifest`.
3. Select **InsertTo** and click **Run**.

The add-in supports macOS and Windows. The SVG workflow was tested in Fusion on macOS. Native Fusion testing on Windows is pending.

## Insert an SVG

1. On the **Sketch** tab, open **Insert → Smart Insert → SVG** and choose the file. While editing a sketch, the curves go into that sketch. If you launch the command outside sketch editing, select a construction plane or planar face in **Sketch plane** to create a sketch, or select a profile or contour in an existing sketch to insert there.
2. Choose **Use bounds of → SVG page** to include the file’s blank margins. Choose **Artwork** to position and scale the extents of the curves Fusion can import.
3. For free placement, leave **Frame (optional)** empty. The selected bounds start at their original size, centered on the sketch origin. Use **Transform** to move, rotate or uniformly scale the drawing with the handles or numeric inputs. Construction lines outline the selected bounds.
4. To fit the SVG to a frame, select a shaded profile or a closed sketch contour. One edge selects an isolated closed chain. You can also select its segments individually. Choose **Fit to frame** and, if needed, set an equal **Inset** on all four sides.
5. Check the preview and the dimensions beside **Insert** in the dialog. Click **Insert** to keep the curves or **Cancel** to discard the preview.

In **Original size** and when placing without a frame, **Width** and **Height** set the size of the selected SVG bounds before rotation. The chain links these fields using the original aspect ratio. Unlock it to set both dimensions independently. **Scale Plane XY** multiplies both dimensions last. For example, 40 × 20 mm at a factor of 1.5 inserts at 60 × 30 mm.

| Fit to frame | Result before manual transforms |
| --- | --- |
| Fit | Preserves proportions and fits the selected bounds inside the inset frame. If there is spare space, **Align** offers three positions along that axis. |
| Stretch | Sets width and height independently to fill the inset frame. |
| Original size | Preserves the SVG’s physical dimensions. Use **Align from** to match any of nine points on the selected bounds to the corresponding point on the inset frame. |

In **Fit** and **Stretch**, **Link to frame** is enabled by default. InsertTo creates fixed splines for the SVG. Move the frame to move the drawing with it, or edit the frame dimensions to resize it. Fusion records the frame edit and the automatic SVG update as two undo steps. Keep InsertTo running so it can update the splines after the edit. For individually editable SVG curves, turn off **Link to frame** before inserting. To link a drawing inserted with an earlier version, insert it again with the option enabled.

For example, fitting a 50 × 20 mm page in an 80 × 60 mm frame gives 80 × 32 mm. With **Align → Center**, there is 14 mm above and below. With **Align → Top**, the upper edges coincide and the 28 mm of spare space is below. This example uses a zero inset.

A rectangular frame follows the direction of its sketch edges. Other closed contours use their bounding rectangle along the sketch axes, so the SVG can extend outside an irregular outline. A page declared 50 mm wide stays 50 mm wide at original size and scale 1. SVG pixel dimensions use 96 px per inch.

## Trace a PNG or JPEG

In a sketch, open **Insert → Smart Insert → Trace Image** and choose an image. For a new sketch, select its plane. The command suggests a mode and shows the outline over the source.

- **Object in photo** starts with the main subject. Move **Outline detail** right to preserve smaller bends. To trace a different object, activate **Pick object** and click inside it, for example in the middle of a tree trunk. Move **Object coverage** right to include more of the adjoining area with similar colours. Inspect the outline where the subject blends into the background. **Use automatic outline** returns to the main subject.
- **Logo or drawing** traces all the symbols and lettering on a sheet. For gold logos on a black background it selects the light shapes. For transparent PNGs it uses opacity. Increase **Ink coverage** to include faint strokes. Opaque artwork also offers **Switch light and dark** under **Size and preview**.

To check holes in letters and disconnected shapes, select **Size and preview → Preview → Filled result**. **Image width** sets the width of the whole image. **Insert** creates closed chains of editable sketch lines at the previewed position. Above 3,000 lines the dialog shows the count and asks for confirmation. Longer insertions show their progress. Trace Image accepts PNG and JPEG files up to 16,777,216 pixels.

## Verified in Fusion

On macOS, Fusion 2706.1.17 produced a 50 × 50 mm sketch from a 50 mm medallion SVG. A 50 × 20 mm test drawing in an 80 × 60 mm frame measured 80 × 32 mm in **Fit** and 80 × 60 mm in **Stretch**. With **Stretch** and **Link to frame**, changing an 80 × 50 mm rectangular frame to 100 × 50 mm resized the linked ellipse after the edit. The 5 mm inset was preserved, and a 10 mm extrusion based on that profile updated from 21.99 to 28.27 cm³. Moving the frame 12 mm right and 4 mm down moved both linked drawings by the same amounts. The preview and inserted curves had matching bounds in **Fit** and **Stretch**, as well as after using the scale handle during free placement.

In Fusion 2706.1.17 on macOS, tracing the deer produced one closed profile with 221 lines. A sheet of nine gold logos with lettering automatically opened in **Logo or drawing**. Fusion inserted 1,305 lines and created 157 profiles in 1.4–3.6 seconds across two runs on the test machine. In a sketch with an existing rectangle, cancelling preserved its four sides. After insertion, **Undo** restored the original rectangle and **Redo** restored the trace.

In an earlier macOS test, Trace Image inserted a transparent logo as eight editable lines with a hole. Cancelling removed all preview graphics and preserved the selected frame.

## Resources

[Release notes](https://github.com/4FusionLab/InsertTo/releases) · [Development and local builds](docs/DEVELOPMENT.md)
