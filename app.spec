# -*- mode: python ; coding: utf-8 -*-
import os
import sys

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[('modules.py', '.')],
    hiddenimports=[
        'tkinter',
        'PIL.Image',
        'PIL.JpegImagePlugin',
        # These are required by PIL.ImagePalette (line 24) for relative imports
        'PIL.GimpGradientFile',
        'PIL.GimpPaletteFile',
        'PIL.PaletteFile',
        'PIL.ImageColor',
        'PIL.ImageOps',
        'PIL.ImageChops',
        'pypdf',
        # reportlab modules - pdfutils is needed by pdfdoc.py (canvas import chain)
        # and may not be detected by static analysis
        'reportlab.pdfbase.pdfutils',
    ],
    hookspath=['hooks'],
    hooksconfig={},
    runtime_hooks=['hooks/rthook_pil.py', 'hooks/rthook_reportlab.py'],
    excludes=[
        # ============================
        # Testing & docs (waste space)
        # ============================
        'tkinter.test', 'tkinter.tests',
        'pydoc', 'doctest', 'unittest', 'idlelib', 'turtle',
        'IPython', 'notebook', 'qtconsole',
        
        # ============================
        # GUI frameworks we don't use
        # ============================
        'PyQt5', 'PyQt6', 'PySide2', 'PySide6',
        'wx', 'gtk', 'gi', 'dbus',
        'tkinterdnd2', 'tkinter.ttkthemes', 'tkinterdnd2.ttkDND',
        
        # ============================
        # PIL plugins - ALL collected by custom hook, no exclusions needed
        # The custom hook uses collect_submodules('PIL') to get everything
        # We only exclude C extensions we don't need (~10MB savings)
        # ============================
        
        # ============================
        # PIL C extensions we DON'T need (~10MB savings)
        # Only _imaging (core), _imagingft (freetype for fonts) are needed
        # ============================
        'PIL._webp',               # WebP support not needed
        'PIL._avif',               # AVIF support not needed
        'PIL._imagingcms',         # Color management not needed
        
        # ============================
        # pymupdf - COMPLETELY REMOVED (replaced by pypdf)
        # pymupdf core DLLs are ~38MB alone!
        # ============================
        'pymupdf', 'pymupdf.*',
        
        # ============================
        # reportlab unused modules (~5MB savings)
        # Only need basic canvas, not full layout engine
        # ============================
        'reportlab.platypus',      # Platypus layout engine not used
        'reportlab.graphics',      # Graphics module not used
        # reportlab.pdfbase modules - ttfonts and cidfonts ARE needed by canvas.py
        # 'reportlab.pdfbase.cidfonts',  # CID fonts not used
        # 'reportlab.pdfbase.ttfonts',   # TT fonts needed by canvas import
        'reportlab.lib.fonts',         # Extra fonts not used
        
        # ============================
        # Scientific & ML (not needed)
        # numpy is NOT used by our app
        # ============================
        'numpy', 'numpy.*',
        'scipy', 'matplotlib', 'sklearn', 'pandas',
        'cv2', 'moviepy', 'soundfile',
        
        # ============================
        # AI/ML frameworks (not needed)
        # ============================
        'onnxruntime', 'onnx',
        'torch', 'tensorflow', 'keras',
        
        # ============================
        # Other bloat
        # ============================
        'jinja2', 'setuptools', 'pkg_resources',
        'win32api', 'win32con',
        'importlib.metadata',
        # 'email', 'html', 'xml'  # pypdf needs xml (XMP parsing), email, html
        'curses', 'msilib', 'msvcrt',
        'asyncio', 'concurrent',
        'charset_normalizer',      # Not used by our app
        'psutil',                  # Not used - pulls in _psutil_windows.pyd
        'google',                  # protobuf not needed
        'networkx',                # ~15MB - not used
        
        # ============================
        # tcl/tk timezone data (hundreds of files, ~2MB)
        # ============================
        '_tcl_data.tzdata',
        
        # ============================
        # reportlab test/sample data
        # ============================
        'reportlab.graphics.samples',
    ],
    noarchive=True,
    optimize=2,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='book_process_x86',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# Filter out problematic DLLs from non-standard locations
# (e.g., Minecraft JRE in PATH, Windows system DLLs already in System32)
def filter_binaries(binaries):
    """Filter out DLLs from non-standard locations."""
    filtered = []
    for item in binaries:
        path = item[0] if isinstance(item, tuple) else item
        basename = os.path.basename(path).lower()
        
        # Skip api-ms-win-*.dll (Windows system DLLs already in System32)
        if basename.startswith('api-ms-win-'):
            continue
        
        # Skip ucrtbase.dll (already in Windows)
        if basename == 'ucrtbase.dll':
            continue
        
        filtered.append(item)
    return filtered

# Apply filter to binaries before EXE creation
a.binaries = filter_binaries(a.binaries)
