# Book Process

A modular image-to-PDF book processing pipeline with a visual, node-based workflow editor.

- **`modules.py`** — pure Python processing modules (no GUI), usable standalone or as building blocks
- **`app.py`** — tkinter-based drag-and-drop workflow editor for chaining the modules into pipelines

## Features

- Load images from a folder and chain them through cleanup/transform steps
- Trim uniform borders, split wide two-page scans into left/right halves
- Extract pages from PDFs as JPG images (embedded-image extraction via `pypdf`)
- Generate a single PDF book with a uniform page size (pages fitted & centered)
- Visual editor: drag nodes on a canvas, connect output → input ports, pan/zoom, undo/redo, execute the whole graph
- Package into a single-file Windows executable (< 15 MB) via `build.cmd`

## Requirements

- Python 3.8+ (developed with Python 3.12)
- Dependencies:

```bash
pip install pillow reportlab pypdf
```

> `opencv-python` is **not** required. The build pipeline deliberately uses pure-Python libraries (`pypdf` instead of PyMuPDF, no numpy) to keep the packaged executable small.

## Quick Start (GUI)

```bash
python app.py
```

Typical workflow:

```
[Load Images] → [PDF to JPG] → [Trim Images] → [Split Images] → [Generate PDF]
                     ↓                                   ↓
              (image_files)                    (output_folder, book_name)
```

Editor basics:

- **Left sidebar**: list of available modules; drag onto the canvas to add nodes
- **Connect**: drag from an output port (yellow) to an input port (green)
- **Move / Pan**: drag a node to move it; drag empty space to pan
- **Delete**: select a node and press Delete, or use the right-click context menu
- **Execute**: click ▶ Execute to run the workflow (long jobs support stop requests)
- **Undo/Redo**: full support for all graph changes

## Using Modules Standalone

Each module is an independent class with `set_param()` / `execute()`:

```python
from modules import LoadImages, TrimImages, SplitImages, GeneratePDF

load = LoadImages()
load.set_param("folder_path", r"C:\path\to\images")
result = load.execute()
print(result["image_files"])

trim = TrimImages()
trim.set_param("folder_path", r"C:\path\to\images")
trim.execute()

split = SplitImages()
split.set_param("input_folder", r"C:\path\to\images")
split.set_param("output_folder", r"C:\path\to\images")
split_result = split.execute()   # -> output_folder, book_name

pdf = GeneratePDF()
pdf.set_param("image_folder", split_result["output_folder"])
pdf.set_param("output_pdf", r"C:\path\to\output.pdf")
pdf_result = pdf.execute()       # -> output_pdf, page_count
```

## Processing Modules

| Module | Class | Description | Inputs | Outputs |
|--------|-------|-------------|--------|---------|
| Load Images | `LoadImages` | Load all image files from a directory | folder_path, extensions | image_files, folder_name |
| PNG to JPG | `ConvertPng2Jpg` | Convert .png to .jpg, delete originals | folder_path, quality | folder_path, converted_count |
| Trim Images | `TrimImages` | Trim uniform borders from images | folder_path, quality | folder_path, trimmed_count |
| Split Images | `SplitImages` | Split wide images into left/right halves (aspect-ratio based) | input_folder, output_folder, aspect_ratio | output_folder, max_width, max_height, book_name |
| PDF to JPG | `PdfToJpg` | Extract pages from PDFs as JPG images, one folder per PDF | folder_path, output_folder_name, quality | output_folder, extracted_count |
| Sanitize Filename | `SanitizeFilename` | Remove `{}`/`()`/`[]` segments, strip `libgen.li`, collapse duplicate spaces in filenames | folder_path, output_folder_name | output_folder, renamed_count |
| Generate PDF | `GeneratePDF` | Convert images to a single PDF book (uniform page size; pages fitted & centered) | image_folder, output_pdf | output_pdf, page_count |
| Display | `Display` | Terminal node: print a value received from upstream | value | — |

Base classes: `Module`, `PathOutputModule`, `FolderInput` — modules that emit folder paths can be chained automatically.

## Testing

```bash
python tests\run_e2e.py
```

Runs the end-to-end test suite (`tests/test_e2e.py`) over the sample data in `examples/` and writes results to `tests/test_e2e_results.txt`.

## Building a Windows Executable

```bat
build.cmd
```

Produces a single-file, windowed (no console) executable at `build\win32\book_process_x86.exe`, compressed with UPX. Size optimizations: pure-Python PDF handling (`pypdf`), excluded numpy / AI frameworks / unused PIL plugins and reportlab modules. See `app.spec` and `hooks/` for PyInstaller configuration.

## Project Structure

```
book_process/
├── app.py              # Visual workflow editor (tkinter GUI)
├── modules.py          # Processing pipeline modules (no GUI)
├── app.spec            # PyInstaller spec
├── build.cmd           # One-click Windows exe build (UPX-compressed)
├── clear_temp.cmd      # Temp-file cleanup helper
├── hooks/              # PyInstaller hooks (PIL, pypdf, reportlab)
├── tests/              # End-to-end tests + runner
├── utils/              # Dev helpers: backup, spec generation, temp cleanup, size analysis
├── examples/           # Sample pipeline stages (original → trimmed → split → PDF)
└── backup/             # Version backups (excluded from git by default)
```

## Migration from Original Script

The original `books_utils.py` has been refactored into:

1. **Modular classes** in `modules.py` — each function is now a class with explicit inputs/outputs
2. **Visual editor** in `app.py` — drag-and-drop workflow builder
3. **Backward compatibility** — the original script still works but is deprecated

To use the new system:
- For quick scripts: import from `modules.py` and call methods directly
- For complex pipelines: build and execute workflows in the `app.py` visual editor