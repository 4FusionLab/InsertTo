# 4FusionLab add-in development

[Русская версия](DEVELOPMENT.ru.md)

## Architecture

- `InsertTo/InsertTo.py`: Autodesk Fusion entry point, command and event lifecycle. This module imports `adsk`, so **do not import it in offline unit tests**.
- `InsertTo/config.py`: stable command identifier and product metadata. Generated once.
- `InsertTo/svg_geometry.py` resolves SVG units, normalizes paths and computes page and artwork placement in millimetres. It runs without Fusion.
- `InsertTo/fusion_import.py` reads sketch contours, measures imported curves and converts between page, frame and sketch coordinates.
- `InsertTo/frame_link.py` stores the frame reference and placement settings on the sketch. After a frame edit, it updates the existing fixed splines so downstream features can keep their references.
- `InsertTo/dialog.py` manages file and frame selections, inputs, preview and execution.
- `InsertTo/InsertTo.manifest`: Autodesk Fusion add-in metadata; the release builder stamps the computed version into the ZIP without rewriting the checkout.
- `scripts/build.py`: deterministic archive, SHA-256, secret/symlink guardrails.
- `.github/release-paths.txt`: reviewed allowlist of files that affect the shipped runtime.

## Local build

```bash
python scripts/check_project.py
python -m unittest discover -s tests -v
python scripts/build.py --version 0.1.0
```

The archive in `dist/` contains the installable InsertTo folder. For development, register that folder or the source package via **Scripts and Add-Ins**. Edit a sketch and open **Insert → Smart Insert → SVG**.

## Trace Image verification cycle

1. Reproduce the report using the same image type, polarity and final size. Make a small original fixture for the regression. Keep user-supplied photographs in local acceptance runs.
2. Run the tests and validator in **Local build**. The reference `tests/fixtures/artwork-sheet.jpg` has nine signs, each with a hole, and 27 separate marks. Expect 45 outline rings. The transparent PNG should keep its outer outline and hole.
3. Build a candidate, then run the command below with its ZIP filename. It checks the checksum and manifest version, extracts the package into a clean directory, and traces a PNG and a JPEG using the installed code.
4. In a separate Fusion document, check the automatic subject, picking a different object, light lettering on a dark background, and holes in the filled preview. Click **Insert**, compare the counts of lines, arcs, circles and ellipses with the preview, and check **Undo**, **Redo** and a separate **Cancel**. Check the confirmation and progress display on a dense trace. Record the OS and Fusion version for each native run.
5. For any mismatch, add a reproducer and repeat with the corrected build. Publish through the repository's existing checks and packaging workflow.

```bash
python scripts/check_trace_package.py --archive dist/InsertTo-0.1.0.zip
```

## Native acceptance checklist

- Install, start, stop and restart without duplicated controls or leaking handlers.
- In a separate design, verify that Smart Insert appears when editing a new or existing sketch and disappears after Finish Sketch. Try SVG and Trace Image from command search or a shortcut outside sketch edit mode. Neither should start. Switch documents and repeat.
- Import a 50 × 20 mm SVG in an 80 × 60 mm rectangle. Fit should produce 80 × 32 mm. At **Align → Top**, the upper edges should meet and the lower gap should be 28 mm. Stretch should produce 80 × 60 mm.
- Insert with **Link to frame** enabled and finish the edit. Change the frame from 80 × 60 mm to 100 × 60 mm, keeping InsertTo running. The linked 50 × 20 mm SVG should become 100 × 40 mm in Fit or 100 × 60 mm in Stretch. Confirm the same fixed splines update and the frame dimensions remain editable. Repeat with the option off and check that the SVG keeps its inserted size.
- Repeat Fit with a 5 mm inset on every side. The fitted SVG should measure 70 × 28 mm, with 5 mm at the top when aligned there.
- Select an SVG with unequal blank margins. Compare placement using the page and the artwork, and repeat in a rotated rectangular frame. Check each result against the selected bounds.
- Insert without a frame. Check the original physical size, rotate and scale about an anchor and move the artwork in sketch coordinates. Compare the preview with the committed curves.
- Cancel with a preview active and verify the original sketch geometry and curve count. Execute, undo and redo a separate insertion.
- Active document changes, missing documents and model deletion do not cause unsafe writes.
- Test parametric and direct modeling as applicable; verify timeline updates, units, undo and redo.
- CAD API interactions, UI event order, preview lifecycle and performance are checked inside Fusion.
- Release ZIP has a valid manifest, matching GitVersion-derived version and checksum.
- Review operating system/native dependency portability and any required signing.
- Keep EN/RU documentation accurate and publish real limitations.

## Release policy

The shared Actions are pinned to 4FusionLab/.github commit `ad9d60ba4aabc494b4f2c85d6c566a50ca423751`. The org's [RELEASE_PLATFORM.md](https://github.com/4FusionLab/.github/blob/main/RELEASE_PLATFORM.md) is authoritative. Product code changes are eligible when their filenames match `.github/release-paths.txt`; all required cross-platform tests and ZIP validation must pass before publication.

After a project is created, choose and review its distribution/license strategy. The template does not impose a default project license. Before distributing code or binaries, explicitly choose a license compatible with your product strategy (for example, GPL-3.0 for reciprocal open source, MIT for permissive open source, or an appropriate proprietary license for commercial distribution). See [licensing guide](LICENSING.md).

