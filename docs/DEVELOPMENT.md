# 4FusionLab add-in development

[Русская версия](DEVELOPMENT.ru.md)

## Architecture

- `InsertTo/InsertTo.py`: Autodesk Fusion entry point, command and event lifecycle. This module imports `adsk`, so **do not import it in offline unit tests**.
- `InsertTo/config.py`: stable command identifier and product metadata. Generated once.
- `InsertTo/svg_geometry.py`: plain Python, independently testable calculation and domain logic.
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

## Native acceptance checklist

- Install, start, stop and restart without duplicated controls or leaking handlers.
- Command can be opened, cancelled and executed; result is correct and safe.
- Active document changes, missing documents and model deletion do not cause unsafe writes.
- Test parametric and direct modeling as applicable; verify timeline updates, units, undo and redo.
- CAD API interactions, UI event order, preview lifecycle and performance are checked inside Fusion.
- Release ZIP has a valid manifest, matching GitVersion-derived version and checksum.
- Review operating system/native dependency portability and any required signing.
- Keep EN/RU documentation accurate and publish real limitations.

## Release policy

The shared Actions are pinned to 4FusionLab/.github commit `ad9d60ba4aabc494b4f2c85d6c566a50ca423751`. The org's [RELEASE_PLATFORM.md](https://github.com/4FusionLab/.github/blob/main/RELEASE_PLATFORM.md) is authoritative. Product code changes are eligible when their filenames match `.github/release-paths.txt`; all required cross-platform tests and ZIP validation must pass before publication.

After a project is created, choose and review its distribution/license strategy. The template does not impose a default project license. Before distributing code or binaries, explicitly choose a license compatible with your product strategy (for example, GPL-3.0 for reciprocal open source, MIT for permissive open source, or an appropriate proprietary license for commercial distribution). See [licensing guide](LICENSING.md).

