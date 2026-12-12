# -*- coding: utf-8 -*-
"""
Visual Node-Based Workflow Editor for Image-to-PDF Book Processing.

Features:
  - Left sidebar: list of all processing modules
  - Right canvas: drag-and-drop modules, arrange freely, connect outputs to inputs
  - Execute button: run the entire workflow
  - Undo/Redo support
  - Zoom in/out on canvas
  - Stop button with mid-module interruption
  - Mirror button to flip nodes horizontally
  - Grouped toolbar buttons
"""

import sys
import os
import threading
import ctypes

# ---------------------------------------------------------------------------
# Hide console window on Windows (Issue 1: no black py.exe window)
# ---------------------------------------------------------------------------
# This must happen BEFORE any imports that might create UI elements
# Get the console window handle FIRST, then hide it
try:
    if sys.platform == "win32":
        # Get the console window handle before doing anything else
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            # Hide the window (SW_HIDE = 0) and also minimize to be safe
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
            ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE (in case it reappears)
except Exception:
    pass

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import math
import copy
import json
import weakref

# --- Logging Setup: redirect to in-app console widget only (no app.log file) ---

# Redirect stdout/stderr to in-app console widget only (no log file generated)
class _ConsoleWriter:
    """Writes to an optional Tkinter Text widget only.
    
    Buffers incomplete lines so that partial writes from sys.stdout don't 
    create spurious blank lines in the console widget.
    Does NOT write to any log file.
    """
    def __init__(self, console_widget=None):
        self._console = console_widget
        self._buffer = ""

    def write(self, msg):
        if not msg:
            return
        # Buffer the message and only flush complete lines
        self._buffer += msg
        
        while '\n' in self._buffer:
            line, self._buffer = self._buffer.split('\n', 1)
            full_line = line + '\n'
            
            # Write only non-empty lines to console widget (skip blank lines)
            if self._console and full_line.strip():
                try:
                    self._console.after(0, self._append_to_console, full_line)
                except Exception:
                    pass

    def flush(self):
        # Flush any remaining buffered content
        if self._buffer:
            # Only write non-empty content to console widget
            if self._console and self._buffer.strip():
                try:
                    self._console.after(0, self._append_to_console, self._buffer)
                except Exception:
                    pass
            self._buffer = ""

    def isatty(self):
        return False

    def _append_to_console(self, msg):
        """Append text to the console widget (must be called from Tkinter thread)."""
        try:
            if self._console.winfo_exists():
                self._console.configure(state='normal')
                self._console.insert('end', msg)
                self._console.see('end')  # Auto-scroll to bottom
                self._console.configure(state='disabled')
        except Exception:
            pass


sys.stdout = _ConsoleWriter()
sys.stderr = _ConsoleWriter()

# ---------------------------------------------------------------------------
#  Module classes (top-level import for use in UI handlers)
# ---------------------------------------------------------------------------
from modules import PathOutputModule


def _set_console_widget(console_widget):
    """Update all _ConsoleWriter instances to write to the given console widget."""
    global sys
    new_stdout = _ConsoleWriter(console_widget)
    new_stderr = _ConsoleWriter(console_widget)
    sys.stdout = new_stdout
    sys.stderr = new_stderr


# ---------------------------------------------------------------------------
#  Constants
# ---------------------------------------------------------------------------

BG_COLOR = "#1e1e2e"
SIDEBAR_BG = "#181825"
CANVAS_BG = "#11111b"
NODE_BG = "#313244"
NODE_HEADER = "#45475a"
PORT_IN = "#a6e3a1"
PORT_OUT = "#f9e2af"
CONNECT_COLOR = "#89b4fa"
TEXT_COLOR = "#cdd6f4"
ACCENT = "#89b4fa"
SELECTED_BORDER = "#f38ba8"
GROUP_HEADER_COLOR = "#313244"

# Port type colors for visual feedback
PORT_TYPE_COLORS = {
    "path": "#f38ba8",  # Pink/red for file paths
    "str":  "#89b4fa",  # Blue for strings
    "int":  "#a6e3a1",  # Green for integers
    "float": "#fab387", # Orange for floats
    "list": "#cba6f7",  # Purple for lists
}
PORT_TYPE_DEFAULT_COLOR = "#6c7086"  # Gray for unknown types

NODE_WIDTH = 200
NODE_HEADER_HEIGHT = 30
PORT_RADIUS = 5       # Visible circle for ports
PORT_HIT_THRESHOLD = 18  # Large hit area so clicks on ports are reliably detected
DRAG_THRESHOLD = 5
CONNECT_CURVE = 50

# Sidebar width constant (must match the sidebar frame width)
SIDEBAR_WIDTH = 220


def _truncate_path(path, max_chars=15):
    """Truncate a file/folder path to show '...\\deepest_folder_name'.

    Example:
        'C:\\Users\\hpc\\Documents\\My Project\\Data'
        -> '...\\Data'  (if len('Data') <= max_chars)
        'C:\\a\\b\\c\\verylongfoldername'
        -> '...\\veryl...' (truncated if too long)
    """
    if not path:
        return ""
    
    parts = path.replace('\\', '/').split('/')
    deepest = parts[-1]
    
    if len(deepest) <= max_chars:
        return f"...\\{deepest}"
    else:
        # Truncate the deepest name to fit
        truncated = deepest[:max_chars - 3] + "..."
        return f"...\\{truncated}"


# ---------------------------------------------------------------------------
#  Module Registry (mirrors modules.py)
# ---------------------------------------------------------------------------

MODULE_REGISTRY = {
    "ConvertPng2Jpg": {
        "name": "PNG to JPG",
        "description": "Convert all .png files in a folder to .jpg.",
        "inputs": {
            "folder_path": {"type": "path", "default": ""},
            "output_folder_name": {"type": "str", "default": "png2jpg"},
            "quality": {"type": "float", "default": 90.0},
        },
        "outputs": {
            "output_folder": {"type": "path"},
            "converted_count": {"type": "int"},
        },
    },
    "TrimImages": {
        "name": "Trim Borders",
        "description": "Trim uniform border from each JPG image.",
        "inputs": {
            "folder_path": {"type": "path", "default": ""},
            "output_folder_name": {"type": "str", "default": "trimmed"},
            "quality": {"type": "int", "default": 90},
            "max_trim_percent": {"type": "float", "default": 5.0},
        },
        "outputs": {
            "output_folder": {"type": "path"},
            "trimmed_count": {"type": "int"},
        },
    },
    "SplitImages": {
        "name": "Split Images",
        "description": "Split wide two-page spreads into left/right halves.",
        "inputs": {
            "folder_path": {"type": "path", "default": ""},
            "output_folder_name": {"type": "str", "default": "split"},
            "aspect_ratio": {"type": "float", "default": 1.275},
            "require_gutter": {"type": "bool", "default": True},
        },
        "outputs": {
            "output_folder": {"type": "path"},
            "max_width": {"type": "int"},
            "max_height": {"type": "int"},
            "book_name": {"type": "str"},
        },
    },
    "GeneratePDF": {
        "name": "Generate PDF",
        "description": "Convert images in a folder to a single PDF book.",
        "inputs": {
            "folder_path": {"type": "path", "default": ""},
            "output_folder_name": {"type": "str", "default": "pdf_book"},
        },
        "outputs": {
            "output_folder": {"type": "path"},
            "page_count": {"type": "int"},
        },
    },
    "Constant": {
        "name": "Constant",
        "description": "Output a constant numeric value.",
        "inputs": {},
        "outputs": {
            "value": {"type": "float"},  # Numeric only: connects to int, float, and other numeric ports
        },
    },
    "StringInput": {
        "name": "String Input",
        "description": "Accept a string value from the user.",
        "inputs": {},
        "outputs": {
            "text": {"type": "str"},
        },
    },
    "FolderInput": {
        "name": "Folder Input",
        "description": "Accept a folder path from the user via file dialog.",
        "inputs": {},
        "outputs": {
            "folder_path": {"type": "path"},
        },
    },
    "PdfToJpg": {
        "name": "PDF to JPG",
        "description": "Extract pages from PDF files as JPG images, one folder per PDF.",
        "inputs": {
            "folder_path": {"type": "path", "default": ""},
            "output_folder_name": {"type": "str", "default": "pdf2jpg"},
            "quality": {"type": "int", "default": 90},
        },
        "outputs": {
            "output_folder": {"type": "path"},
            "extracted_count": {"type": "int"},
        },
    },
    "SanitizeFilename": {
        "name": "Sanitize Filename",
        "description": "Sanitize filenames by removing segments in braces/parens/brackets, 'libgen.li', and collapsing duplicate spaces.",
        "inputs": {
            "folder_path": {"type": "path", "default": ""},
            "output_folder_name": {"type": "str", "default": "sanitized"},
        },
        "outputs": {
            "output_folder": {"type": "path"},
            "renamed_count": {"type": "int"},
        },
    },
    "Display": {
        "name": "Display",
        "description": "Display a value (string, integer, double, or float).",
        "inputs": {
            "value": {"type": "any", "default": ""},
        },
        "outputs": {},
    },
}

# Group definitions for sidebar list (Issue 4)
MODULE_INPUT_GROUP = ["StringInput", "Constant", "FolderInput"]
MODULE_PROCESSING_GROUP = ["ConvertPng2Jpg", "TrimImages", "SplitImages", "GeneratePDF", "PdfToJpg", "SanitizeFilename"]
MODULE_OUTPUT_GROUP = ["Display"]


# ---------------------------------------------------------------------------
#  Node class
# ---------------------------------------------------------------------------

class WorkflowNode:
    """Represents a single module instance on the canvas."""

    def __init__(self, node_id, module_key, x, y):
        self.node_id = node_id
        self.module_key = module_key
        self.x = x
        self.y = y
        self.width = NODE_WIDTH
        self.header_height = NODE_HEADER_HEIGHT
        self.data = MODULE_REGISTRY[module_key]
        self.params = {k: v["default"] for k, v in self.data["inputs"].items()}

        # Port type maps: name -> type string
        self.input_types = {}   # name -> type string
        self.output_types = {}  # name -> type string
        for pname, pinfo in self.data["inputs"].items():
            self.input_types[pname] = pinfo.get("type", "str")
        for pname, pinfo in self.data["outputs"].items():
            self.output_types[pname] = pinfo.get("type", "str")

        # Port positions (computed during draw)
        self.input_ports = {}   # name -> (x, y) relative to node top-left
        self.output_ports = {}  # name -> (x, y) relative to node top-left

        # Mirrored flag — when True, input/output ports are swapped sides
        self.mirrored = False

        # Extra height added dynamically (e.g. when the FolderInput text box
        # needs more room than the base layout provides)
        self.extra_height = 0

        # Editable input fields for String Input, Constant, FolderInput, and
        # PathOutputModule-based modules (all Processing modules)
        # For Processing modules, we use "folder_name" as the UI key (not "output_folder_name")
        self.editable_inputs = {}  # port_name -> current value string
        if module_key == "StringInput":
            self.editable_inputs["text"] = str(self.params.get("text", ""))
        elif module_key == "Constant":
            self.editable_inputs["value"] = str(self.params.get("value", 0.0))
        elif module_key == "FolderInput":
            self.editable_inputs["folder_path"] = str(self.params.get("folder_path", ""))
        elif module_key in MODULE_PROCESSING_GROUP and "output_folder_name" in self.params:
            self.editable_inputs["folder_name"] = str(self.params.get("output_folder_name", ""))

        # Display text area for the Display module
        self.display_text = ""
        if module_key == "Display":
            self.display_text = str(self.params.get("value", ""))

    @property
    def name(self):
        return self.data["name"]

    @property
    def input_names(self):
        """Return input port names, excluding internal 'output_folder_name'."""
        names = list(self.data["inputs"].keys())
        if self.module_key in MODULE_PROCESSING_GROUP:
            return [n for n in names if n != "output_folder_name"]
        return names

    @property
    def all_input_names(self):
        """Return ALL input names including internal ones (for param access)."""
        return list(self.data["inputs"].keys())

    @property
    def output_names(self):
        return list(self.data["outputs"].keys())

    @property
    def height(self):
        num_inputs = max(len(self.input_names), 1)
        num_outputs = max(len(self.output_names), 1)
        port_height = max(num_inputs, num_outputs) * 24
        # Add extra space for editable input fields on StringInput, Constant,
        # FolderInput, and PathOutputModule-based modules (all Processing modules)
        editable_height = 25 if self.module_key in ("StringInput", "Constant", "FolderInput") or self.module_key in MODULE_PROCESSING_GROUP else 0
        # Display nodes: fixed height with 5-row text box + scrollbar
        if self.module_key == "Display":
            return self.header_height + port_height + 10 + 72
        # FolderInput: multi-line text box (3 rows + PADDING) must fit inside
        # the node outline (see _draw_folder_input_field)
        if self.module_key == "FolderInput":
            return self.header_height + port_height + 10 + 57 + self.extra_height
        return self.header_height + port_height + 10 + editable_height

    def get_input_port_pos(self, port_name):
        idx = self.input_names.index(port_name)
        if self.mirrored:
            # On mirrored nodes, input ports appear on the RIGHT side
            return (self.width - 10, self.header_height + 12 + idx * 24)
        return (10, self.header_height + 12 + idx * 24)

    def get_output_port_pos(self, port_name):
        idx = self.output_names.index(port_name)
        if self.mirrored:
            # On mirrored nodes, output ports appear on the LEFT side
            return (10, self.header_height + 12 + idx * 24)
        return (self.width - 10, self.header_height + 12 + idx * 24)

    def get_input_port_type(self, port_name):
        """Return the type string for an input port."""
        return self.input_types.get(port_name, "str")

    def get_output_port_type(self, port_name):
        """Return the type string for an output port."""
        return self.output_types.get(port_name, "str")

    def contains_point(self, x, y):
        return self.x <= x <= self.x + self.width and self.y <= y <= self.y + self.height

    def get_port_at(self, x, y, threshold=60):
        """Return (port_name, 'input'|'output') if a port is near the point."""
        for port_name in self.input_names:
            px, py = self.get_input_port_pos(port_name)
            wx, wy = self.x + px, self.y + py
            if math.hypot(x - wx, y - wy) < threshold:
                return (port_name, "input")
        for port_name in self.output_names:
            px, py = self.get_output_port_pos(port_name)
            wx, wy = self.x + px, self.y + py
            if math.hypot(x - wx, y - wy) < threshold:
                return (port_name, "output")
        return None

    def is_near_any_port(self, x, y, threshold=60):
        """Check if point is near any port (without returning which one)."""
        for port_name in self.input_names:
            px, py = self.get_input_port_pos(port_name)
            wx, wy = self.x + px, self.y + py
            if math.hypot(x - wx, y - wy) < threshold:
                return True
        for port_name in self.output_names:
            px, py = self.get_output_port_pos(port_name)
            wx, wy = self.x + px, self.y + py
            if math.hypot(x - wx, y - wy) < threshold:
                return True
        return False


# ---------------------------------------------------------------------------
#  Connection class
# ---------------------------------------------------------------------------

class Connection:
    """Represents a connection between two ports."""

    def __init__(self, from_node_id, from_port, to_node_id, to_port):
        self.from_node_id = from_node_id
        self.from_port = from_port
        self.to_node_id = to_node_id
        self.to_port = to_port


# ---------------------------------------------------------------------------
#  Undo/Redo stack
# ---------------------------------------------------------------------------

class UndoManager:
    def __init__(self, max_size=50):
        self._stack = []
        self._index = -1
        self._max = max_size

    def push(self, state_fn):
        # Discard any redo states
        self._stack = self._stack[: self._index + 1]
        self._stack.append(state_fn())
        self._index += 1
        if len(self._stack) > self._max:
            self._stack.pop(0)
            self._index -= 1

    def undo(self):
        if self._index >= 0:
            state = self._stack[self._index]
            self._index -= 1
            return state
        return None

    def redo(self):
        if self._index < len(self._stack) - 1:
            self._index += 1
            return self._stack[self._index]
        return None

    @property
    def can_undo(self):
        return self._index >= 0

    @property
    def can_redo(self):
        return self._index < len(self._stack) - 1


# ---------------------------------------------------------------------------
#  Dark-themed Custom Scrollbar (tk.Canvas-based, fully customizable)
# ---------------------------------------------------------------------------

class DarkScrollbar(tk.Canvas):
    """Custom dark-themed scrollbar that replaces ttk/tk Scrollbar.
    
    Implements the Tkinter scrollbar protocol so it works seamlessly
    with Canvas and Text widgets via the set(first, last) method.
    """

    def __init__(self, master=None, orient=tk.VERTICAL, command=None, width=8, **kwargs):
        try:
            # tk.Canvas: 'width' controls thickness for vertical, 'height' for horizontal
            canvas_kwargs = {"bg": "#1e1e2e", "highlightthickness": 0}
            if orient == tk.VERTICAL:
                canvas_kwargs["width"] = width
            else:
                canvas_kwargs["height"] = width
            canvas_kwargs.update(kwargs)
            super().__init__(master, **canvas_kwargs)
            self._orient = orient
            self._command = command  # The canvas.yview or text.yview callback
            self._thumb_color = "#3a3a4a"
            self._thumb_hover = "#505060"
            self._dragging = False
            self._drag_offset = 0
            self._first = 0.0
            self._last = 1.0

            # Bind events
            self.bind("<Configure>", self._on_resize)
            if orient == tk.VERTICAL:
                self.bind("<ButtonPress-1>", self._on_press)
                self.bind("<B1-Motion>", self._on_drag)
                self.bind("<ButtonRelease-1>", self._on_release)
                self.bind("<Enter>", self._on_enter)
                self.bind("<Leave>", self._on_leave)
                # Bind mousewheel to parent so it works when scrolling anywhere in the frame
                self.master.bind("<MouseWheel>", self._on_mousewheel, add="+")
            else:
                self.bind("<ButtonPress-1>", self._on_press_h)
                self.bind("<B1-Motion>", self._on_drag_h)
                self.bind("<ButtonRelease-1>", self._on_release)
                self.bind("<Enter>", self._on_enter)
                self.bind("<Leave>", self._on_leave)
                self.master.bind("<MouseWheel>", self._on_mousewheel_h, add="+")

            # Schedule initial draw after the widget is sized
            self.after(100, self._draw)
        except Exception as e:
            print(f"[DarkScrollbar] ERROR in __init__: {e}")
            import traceback
            traceback.print_exc()
        except Exception as e:
            print(f"[DarkScrollbar] ERROR in __init__: {e}")
            import traceback
            traceback.print_exc()

    def set(self, first, last):
        """Called by Tkinter to update scroll position.
        
        This method is called by the canvas/text widget whenever the view changes.
        We store the values and redraw the thumb.
        """
        self._first = float(first)
        self._last = float(last)
        self._draw()

    def _on_resize(self, event=None):
        self._draw()

    def _draw(self):
        """Redraw the scrollbar thumb."""
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 2 or h < 2:
            return

        # Draw track background
        self.create_rectangle(0, 0, w, h, fill="#1e1e2e", outline="")

        first = self._first
        last = self._last

        if self._orient == tk.VERTICAL:
            thumb_h = max(30, int(h * (last - first)))
            if thumb_h >= h - 4:
                return  # No scroll needed

            y1 = int(first / last * (h - thumb_h)) if last > 0 else 0
            y2 = min(y1 + thumb_h, h)

            self.create_rectangle(3, y1, w - 3, y2, fill=self._thumb_color, outline="", tags="thumb")
        else:
            thumb_w = max(30, int(w * (last - first)))
            if thumb_w >= w - 4:
                return  # No scroll needed

            x1 = int(first / last * (w - thumb_w)) if last > 0 else 0
            x2 = min(x1 + thumb_w, w)

            self.create_rectangle(x1, 3, x2, h - 3, fill=self._thumb_color, outline="", tags="thumb")

    def _get_scroll_fraction(self):
        """Get current scroll fraction."""
        return self._first, self._last

    def _on_press(self, event):
        h = self.winfo_height()
        first, last = self._get_scroll_fraction()
        thumb_h = max(30, int(h * (last - first)))
        if thumb_h >= h - 4:
            return

        y1 = int(first / last * (h - thumb_h)) if last > 0 else 0
        y2 = y1 + thumb_h

        if y1 <= event.y <= y2:
            self._dragging = "thumb"
            self._drag_offset = event.y - y1
        else:
            # Click on track - page scroll
            fraction = max(0, min(1, (event.y - 2) / (h - thumb_h)))
            if self._command:
                self._command('moveto', fraction)

    def _on_drag(self, event):
        if not self._dragging:
            return
        h = self.winfo_height()
        first, last = self._get_scroll_fraction()
        thumb_h = max(30, int(h * (last - first)))
        if last <= 0 or thumb_h >= h - 4:
            return

        y = event.y - self._drag_offset
        fraction = y / (h - thumb_h)
        if self._command:
            self._command('moveto', max(0, min(1, fraction)))

    def _on_press_h(self, event):
        w = self.winfo_width()
        first, last = self._get_scroll_fraction()
        thumb_w = max(30, int(w * (last - first)))
        if thumb_w >= w - 4:
            return

        x1 = int(first / last * (w - thumb_w)) if last > 0 else 0
        x2 = x1 + thumb_w

        if x1 <= event.x <= x2:
            self._dragging = "thumb"
            self._drag_offset = event.x - x1
        else:
            fraction = max(0, min(1, (event.x - 2) / (w - thumb_w)))
            if self._command:
                self._command('moveto', fraction)

    def _on_drag_h(self, event):
        if not self._dragging:
            return
        w = self.winfo_width()
        first, last = self._get_scroll_fraction()
        thumb_w = max(30, int(w * (last - first)))
        if last <= 0 or thumb_w >= w - 4:
            return

        x = event.x - self._drag_offset
        fraction = x / (w - thumb_w)
        if self._command:
            self._command('moveto', max(0, min(1, fraction)))

    def _on_release(self, event):
        self._dragging = False

    def _on_mousewheel(self, event):
        if self._command:
            self._command('scroll', -int(event.delta / 60), 'units')

    def _on_mousewheel_h(self, event):
        if self._command:
            self._command('scroll', -int(event.delta / 60), 'units')

    def _on_enter(self, event):
        self._thumb_color = self._thumb_hover
        self._draw()

    def _on_leave(self, event):
        self._thumb_color = "#3a3a4a"
        self._draw()


# ---------------------------------------------------------------------------
#  Main Application
# ---------------------------------------------------------------------------

class WorkflowApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Image-to-PDF Book Pipeline — Visual Editor")
        self.root.geometry("1200x750")
        self.root.configure(bg=BG_COLOR)

        # State
        self.nodes = {}           # node_id -> WorkflowNode
        self.connections = []     # list of Connection
        self.next_node_id = 1
        self.undo_mgr = UndoManager()

        # Execution state
        self._is_running = False
        self._stop_requested = False  # Flag for stopping pipeline execution
        self._stop_lock = threading.Lock()  # Thread-safe lock for stop flag
        self._executing_node_id = None  # Currently executing node ID
        self._executing_progress = {}   # node_id -> progress value (0.0-1.0)
        self._sidebar_progress_vars = {}  # group_name -> {module_key -> DoubleVar for progress}

        # Track active edit session for "click outside saves" behavior
        self.editing_node_id = None  # node_id currently being edited, or None

        # Drag state
        self.dragging = None      # node being dragged
        self.connecting = None    # (node_id, port_name, side) when drawing a connection
        self.connect_start = None  # (x, y) in canvas coords
        self.pan_start = None     # (canvas_x, canvas_y, event_x, event_y)
        self.selected_node = None
        self.selected_connection = None  # Connection selected via right-click on trace
        self._drag_offset_x = 0   # offset from click point to node top-left
        self._drag_offset_y = 0

        # Sidebar drag state
        self._drag_type = None
        self._drag_module_key = None
        self._drag_start_x = 0
        self._drag_start_y = 0

        # Build UI
        self._build_ui()

    # -----------------------------------------------------------------------
    #  UI Construction
    # -----------------------------------------------------------------------

    def _build_ui(self):
        # ---- Left Sidebar ----
        sidebar = tk.Frame(self.root, bg=SIDEBAR_BG, width=220)
        sidebar.pack(side=tk.LEFT, fill=tk.Y, padx=0, pady=0)
        sidebar.pack_propagate(False)

        tk.Label(sidebar, text="Modules", font=("Segoe UI", 13, "bold"),
                  bg=SIDEBAR_BG, fg=ACCENT).pack(pady=(15, 10))

        # Module list - use a frame with two listboxes for grouped display
        self.module_list_frame = tk.Frame(sidebar, bg=SIDEBAR_BG)
        self.module_list_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        # Group 1: Input modules (String Input, Constant, Folder Input)
        self._create_group_section("Inputs", MODULE_INPUT_GROUP)

        # Separator
        tk.Frame(self.module_list_frame, bg="#45475a", height=2).pack(fill=tk.X, pady=3)

        # Group 2: Processing modules (the rest)
        self._create_group_section("Processing", MODULE_PROCESSING_GROUP)

        # Separator
        tk.Frame(self.module_list_frame, bg="#45475a", height=2).pack(fill=tk.X, pady=3)

        # Group 3: Output modules
        self._create_group_section("Output", MODULE_OUTPUT_GROUP)

        # Description label
        self.desc_label = tk.Label(sidebar, text="", font=("Segoe UI", 9),
                                     bg=SIDEBAR_BG, fg="#a6adc8", wraplength=200, anchor="w")
        self.desc_label.pack(fill=tk.X, padx=10, pady=(0, 10))

        # ---- Right Canvas Area ----
        canvas_frame = tk.Frame(self.root, bg=CANVAS_BG)
        canvas_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        # Use grid layout to prevent overlap:
        # Row 0: toolbar (fixed height)
        # Row 1: canvas (expands to fill available space)
        # Row 2: console (fixed height)
        canvas_frame.grid_rowconfigure(0, weight=0)
        canvas_frame.grid_rowconfigure(1, weight=1)
        canvas_frame.grid_rowconfigure(2, weight=0)
        canvas_frame.grid_columnconfigure(0, weight=1)

        # ---- Toolbar with grouped buttons (dark theme) ----
        toolbar = tk.Frame(canvas_frame, bg=NODE_HEADER, height=40)
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.pack_propagate(False)

        # Create a consistent dark-themed button style using tk.Button
        btn_style = dict(
            font=("Segoe UI", 9),
            bg=NODE_BG,
            fg=TEXT_COLOR,
            activebackground=ACCENT,
            activeforeground=BG_COLOR,
            relief="flat",
            padx=8,
            pady=3,
            cursor="hand2",
        )

        # Small separator style
        sep_style = dict(width=1, bg="#45475a", height=1)

        # ===== Group 1: Execution =====
        self.btn_execute = tk.Button(toolbar, text="▶ Execute", command=self._execute_workflow, **btn_style)
        self.btn_execute.pack(side=tk.LEFT, padx=(10, 2), pady=5)

        self.btn_stop = tk.Button(toolbar, text="⏹ Stop", command=self._stop_pipeline, state=tk.DISABLED, **btn_style)
        self.btn_stop.pack(side=tk.LEFT, padx=2, pady=5)

        # Separator
        tk.Frame(toolbar, bg="#45475a", width=1, height=20).pack(side=tk.LEFT, padx=4, pady=3)

        # ===== Group 2: Edit =====
        self.btn_undo = tk.Button(toolbar, text="↶ Undo", command=self._undo, **btn_style)
        self.btn_undo.pack(side=tk.LEFT, padx=2, pady=5)
        self.btn_redo = tk.Button(toolbar, text="↷ Redo", command=self._redo, **btn_style)
        self.btn_redo.pack(side=tk.LEFT, padx=2, pady=5)

        self.btn_mirror = tk.Button(toolbar, text="⇄ Mirror", command=self._mirror_selected_node, **btn_style)
        self.btn_mirror.pack(side=tk.LEFT, padx=2, pady=5)

        self.btn_clear = tk.Button(toolbar, text="✕ Clear", command=self._clear_canvas, **btn_style)
        self.btn_clear.pack(side=tk.LEFT, padx=2, pady=5)

        # Separator
        tk.Frame(toolbar, bg="#45475a", width=1, height=20).pack(side=tk.LEFT, padx=4, pady=3)

        # ===== Group 3: View =====
        self.btn_zoom_fit = tk.Button(toolbar, text="⊞ Fit All", command=self._zoom_fit, **btn_style)
        self.btn_zoom_fit.pack(side=tk.LEFT, padx=2, pady=5)

        # Separator
        tk.Frame(toolbar, bg="#45475a", width=1, height=20).pack(side=tk.LEFT, padx=4, pady=3)

        # ===== Group 4: Import/Export =====
        self.btn_import = tk.Button(toolbar, text="📂 Import", command=self._import_workflow, **btn_style)
        self.btn_import.pack(side=tk.LEFT, padx=2, pady=5)
        self.btn_export = tk.Button(toolbar, text="💾 Export", command=self._export_workflow, **btn_style)
        self.btn_export.pack(side=tk.LEFT, padx=2, pady=5)

        self.lbl_status = tk.Label(toolbar, text="Ready", font=("Segoe UI", 9),
                                     bg=NODE_HEADER, fg=TEXT_COLOR)
        self.lbl_status.pack(side=tk.RIGHT, padx=10)

        # Use grid layout for canvas_frame: row 0=toolbar, row 1=canvas, row 2=console
        canvas_frame.grid_rowconfigure(0, weight=0)
        canvas_frame.grid_rowconfigure(1, weight=1)
        canvas_frame.grid_rowconfigure(2, weight=0)
        canvas_frame.grid_columnconfigure(0, weight=1)

        # Canvas with scrollbars (row 1 - expands to fill available space, never overlaps console)
        canvas_container = tk.Frame(canvas_frame, bg=CANVAS_BG)
        canvas_container.grid(row=1, column=0, sticky="nsew")

        self.canvas = tk.Canvas(canvas_container, bg=CANVAS_BG,
                                 highlightthickness=0, xscrollincrement=1, yscrollincrement=1)
        self.vsb = DarkScrollbar(canvas_container, orient=tk.VERTICAL, command=self.canvas.yview)
        self.hsb = DarkScrollbar(canvas_container, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vsb.set, xscrollcommand=self.hsb.set)

        self.vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.hsb.pack(side=tk.BOTTOM, fill=tk.X)
        self.canvas.pack(fill=tk.BOTH, expand=True)

        # Console output area (row 2 - fixed height, canvas cannot overlap)
        console_frame = tk.Frame(canvas_frame, bg=NODE_HEADER, height=150)
        console_frame.grid(row=2, column=0, sticky="ew")
        console_frame.pack_propagate(False)

        self.lbl_console = tk.Label(console_frame, text="Console", font=("Segoe UI", 9, "bold"),
                                     bg=NODE_HEADER, fg=ACCENT, anchor="w")
        self.lbl_console.pack(fill=tk.X, padx=5, pady=(3, 0))

        # Console text widget (read-only, with scrollbar)
        console_text_container = tk.Frame(console_frame, bg=NODE_BG)
        console_text_container.pack(fill=tk.BOTH, expand=True, padx=5, pady=3)

        self.console_text = tk.Text(console_text_container, bg=BG_COLOR, fg="#a6adc8",
                                     font=("Consolas", 9), wrap=tk.WORD, state=tk.DISABLED,
                                     highlightthickness=0, insertbackground=TEXT_COLOR)
        self.console_vsb = DarkScrollbar(console_text_container, orient=tk.VERTICAL, command=self.console_text.yview)
        self.console_text.configure(yscrollcommand=self.console_vsb.set)
        self.console_text.pack(fill=tk.BOTH, expand=True, side=tk.LEFT)
        self.console_vsb.pack(fill=tk.Y, side=tk.RIGHT)

        # Console context menu (right-click to clear)
        self.console_context_menu = tk.Menu(self.root, tearoff=0, bg=NODE_BG, fg=TEXT_COLOR, activebackground=ACCENT, activeforeground=BG_COLOR, selectcolor=NODE_BG)
        self.console_context_menu.add_command(label="Clear Console", command=self._clear_console)
        self.console_text.bind("<Button-3>", self._show_console_context_menu)

        # Hook up the console widget to stdout/stderr writers
        _set_console_widget(self.console_text)

        # Bind canvas events
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<ButtonPress-3>", self._on_canvas_right_click)
        self.canvas.bind("<Double-Button-1>", self._on_editable_input_click)
        self.canvas.bind("<Motion>", self._on_canvas_motion)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)

        # Save canvas dimensions for coordinate conversion
        self.canvas.bind("<Configure>", self._on_canvas_resize)

        # Context menu (labels updated dynamically) - dark themed
        self.context_menu = tk.Menu(self.root, tearoff=0, bg=NODE_BG, fg=TEXT_COLOR, activebackground=ACCENT, activeforeground=BG_COLOR, selectcolor=NODE_BG)
        self.context_menu.add_command(label="Delete Node", command=self._delete_selected_node)
        self.context_menu.add_command(label="Delete Connection", command=self._delete_selected_conn)

    def _create_group_section(self, group_name, module_keys):
        """Create a grouped section in the sidebar with a header and listbox."""
        group_frame = tk.Frame(self.module_list_frame, bg=SIDEBAR_BG)
        group_frame.pack(fill=tk.X, pady=(3, 0))

        # Group header
        tk.Label(group_frame, text=group_name, font=("Segoe UI", 9, "bold"),
                  bg=SIDEBAR_BG, fg=ACCENT).pack(anchor="w", padx=2, pady=(2, 0))

        # Listbox for this group
        listbox = tk.Listbox(group_frame, bg=NODE_BG, fg=TEXT_COLOR,
                              selectmode=tk.SINGLE, activestyle="none",
                              font=("Segoe UI", 10), borderwidth=0,
                              height=len(module_keys), selectbackground=ACCENT, selectforeground=BG_COLOR)
        for key in module_keys:
            info = MODULE_REGISTRY[key]
            # Display name without [key] suffix (Issue 4)
            listbox.insert(tk.END, info["name"])
        listbox.pack(fill=tk.X, pady=(0, 3))

        # Bind events to this listbox
        listbox.bind("<ButtonPress-1>", lambda e: self._on_group_listbox_press(e, module_keys))
        listbox.bind("<B1-Motion>", lambda e: self._on_group_listbox_drag(e))
        listbox.bind("<ButtonRelease-1>", lambda e: self._on_group_listbox_release(e, module_keys))
        listbox.bind("<Double-Button-1>", lambda e: self._on_group_listbox_double_click(e, module_keys))
        listbox.bind("<<ListboxSelect>>", lambda e: self._on_group_listbox_select(e, module_keys))

        # Store reference for later use
        if not hasattr(self, '_group_listboxes'):
            self._group_listboxes = {}
        self._group_listboxes[group_name] = listbox

        # Create progress bars for processing modules (not for input modules)
        if group_name == "Processing":
            self._sidebar_progress_canvases = {}
            for key in module_keys:
                # Create progress bar frame for each module
                pb_frame = tk.Frame(group_frame, bg=SIDEBAR_BG, height=10)
                pb_frame.pack(fill=tk.X, pady=(0, 1))
                pb_frame.pack_propagate(False)
                # Progress canvas (increase height for visibility)
                progress_canvas = tk.Canvas(pb_frame, width=180, height=6, bg="#1e1e2e",
                                            highlightthickness=0)
                progress_canvas.pack(side=tk.LEFT, padx=(5, 0), fill=tk.Y)
                self._sidebar_progress_canvases[key] = progress_canvas

    def _update_sidebar_progress(self):
        """Update sidebar progress bars based on execution state."""
        for key, canvas in self._sidebar_progress_canvases.items():
            # Find the node_id for this module_key that is currently executing
            progress = 0.0
            for nid, node in self.nodes.items():
                if node.module_key == key and self._executing_node_id == nid:
                    progress = self._executing_progress.get(nid, 0.0)
                    break
            
            # Update canvas with progress bar
            canvas.delete("all")
            if progress > 0:
                bar_width = int(180 * progress)
                canvas.create_rectangle(0, 0, bar_width, 4, fill=ACCENT, tags="fill")

    def _on_group_listbox_press(self, event, module_keys):
        idx = self.module_list_frame.nametowidget(event.widget).nearest(event.y)
        if 0 <= idx < len(module_keys):
            self._drag_type = "module"
            self._drag_module_key = module_keys[idx]
            self._drag_start_x = event.x
            self._drag_start_y = event.y
        else:
            self._drag_type = None
            self._drag_module_key = None

    def _on_group_listbox_drag(self, event):
        pass

    def _on_group_listbox_release(self, event, module_keys):
        if (self._drag_type == "module" and self._drag_module_key):
            dx = abs(event.x - self._drag_start_x)
            dy = abs(event.y - self._drag_start_y)
            if dx < DRAG_THRESHOLD and dy < DRAG_THRESHOLD:
                # Simple click, not a drag
                self._drag_type = None
                self._drag_module_key = None
                return
            # Convert screen coords to canvas coords
            root_x = self.root.winfo_pointerx() - self.root.winfo_rootx()
            root_y = self.root.winfo_pointery() - self.root.winfo_rooty()
            canvas_x = root_x - SIDEBAR_WIDTH
            canvas_y = root_y
            self._add_node(self._drag_module_key, canvas_x, canvas_y)
        self._drag_type = None
        self._drag_module_key = None

    def _on_group_listbox_select(self, event, module_keys):
        widget = self.module_list_frame.nametowidget(event.widget)
        selection = widget.curselection()
        if selection:
            key = module_keys[selection[0]]
            info = MODULE_REGISTRY[key]
            self.desc_label.config(text=info["description"])

    def _on_group_listbox_double_click(self, event, module_keys):
        """Double-click on a module in the list to add it to the canvas."""
        widget = self.module_list_frame.nametowidget(event.widget)
        idx = widget.nearest(event.y)
        if 0 <= idx < len(module_keys):
            module_key = module_keys[idx]

            # Place at top-left of visible area (Issue 5)
            canvas_w = self.canvas.winfo_width()
            canvas_h = self.canvas.winfo_height()
            if canvas_w > 0 and canvas_h > 0:
                view_x0, view_y0 = self.canvas.canvasx(0), self.canvas.canvasy(0)
            else:
                view_x0, view_y0 = 0, 0

            # Start position: top-left of visible area with some padding
            base_x = view_x0 + 20
            base_y = view_y0 + 20

            # Offset to avoid stacking - find a free spot near top-left
            x, y = base_x, base_y
            offset_step = 30
            max_attempts = 50
            for attempt in range(max_attempts):
                # Place in a grid pattern starting from top-left
                col = attempt % 4
                row = attempt // 4
                x = base_x + col * (NODE_WIDTH + offset_step)
                y = base_y + row * (80 + offset_step)

                # Check if this position overlaps with any existing node
                overlap = False
                for nid, node in self.nodes.items():
                    if (abs(x - node.x) < NODE_WIDTH and abs(y - node.y) < node.height):
                        overlap = True
                        break
                if not overlap:
                    break

            self._add_node(module_key, x, y)

    # -----------------------------------------------------------------------
    #  Canvas Drawing
    # -----------------------------------------------------------------------

    def _get_content_bounds(self):
        """Calculate bounding box of all nodes and connections from data (not canvas items)."""
        if not self.nodes:
            return 0, 0, 100, 100

        min_x = float('inf')
        min_y = float('inf')
        max_x = float('-inf')
        max_y = float('-inf')

        for nid, node in self.nodes.items():
            if node.x < min_x:
                min_x = node.x
            if node.y < min_y:
                min_y = node.y
            nx = node.x + node.width
            ny = node.y + node.height
            if nx > max_x:
                max_x = nx
            if ny > max_y:
                max_y = ny

        # Also include connection endpoints
        for conn in self.connections:
            from_node = self.nodes.get(conn.from_node_id)
            to_node = self.nodes.get(conn.to_node_id)
            if not from_node or not to_node:
                continue
            fx, fy = from_node.x + from_node.get_output_port_pos(conn.from_port)[0], from_node.y + from_node.get_output_port_pos(conn.from_port)[1]
            tx, ty = to_node.x + to_node.get_input_port_pos(conn.to_port)[0], to_node.y + to_node.get_input_port_pos(conn.to_port)[1]
            min_x = min(min_x, fx)
            min_y = min(min_y, fy)
            max_x = max(max_x, fx)
            max_y = max(max_y, fy)

        # Add padding
        padding = 50
        return min_x - padding, min_y - padding, max_x + padding, max_y + padding

    def _on_canvas_resize(self, event):
        # Update scrollregion based on actual content bounds
        x0, y0, x1, y1 = self._get_content_bounds()
        self.canvas.configure(scrollregion=(x0, y0, x1, y1))

    def _draw_all(self):
        """Redraw everything on the canvas."""
        self.canvas.delete("all")
        # Calculate bounds from node data BEFORE drawing
        x0, y0, x1, y1 = self._get_content_bounds()
        self._draw_grid(x0, y0, x1, y1)
        self._draw_connections()
        self._draw_nodes()
        # Update scrollregion to match content bounds
        self.canvas.configure(scrollregion=(x0, y0, x1, y1))

    def _draw_grid(self, x0, y0, x1, y1):
        """Draw a subtle grid background spanning the given bounds."""
        spacing = 25

        # Draw grid from bounds, extending slightly beyond for safety
        gx0 = int(x0) - spacing
        gy0 = int(y0) - spacing
        gx1 = int(x1) + spacing
        gy1 = int(y1) + spacing

        # Snap to grid alignment
        gx0 = (gx0 // spacing) * spacing
        gy0 = (gy0 // spacing) * spacing

        for x in range(gx0, gx1, spacing):
            self.canvas.create_line(x, gy0, x, gy1, fill="#181825", dash=(2, 4))
        for y in range(gy0, gy1, spacing):
            self.canvas.create_line(gx0, y, gx1, y, fill="#181825", dash=(2, 4))

    def _get_port_color(self, port_type):
        """Get the color for a port type."""
        if port_type == "any":
            return "#ffffff"
        return PORT_TYPE_COLORS.get(port_type, PORT_TYPE_DEFAULT_COLOR)

    def _draw_nodes(self):
        """Draw all nodes."""
        for nid, node in self.nodes.items():
            x, y = node.x, node.y
            
            w, h = node.width, node.height
            is_selected = (self.selected_node == nid)
            is_running = (self._executing_node_id == nid)
            progress = self._executing_progress.get(nid, 0.0)
            is_mirrored = node.mirrored

            # Node body - add glow effect for running nodes
            if is_running:
                # Draw glow/shadow for running node
                self.canvas.create_rectangle(x - 2, y - 2, x + w + 2, y + h + 2,
                                              fill="", outline=ACCENT, width=3,
                                              stipple="", tags=("node", nid),
                                              dash=(4, 2))
                border_color = ACCENT
            else:
                border_color = SELECTED_BORDER if is_selected else NODE_HEADER

            self.canvas.create_rectangle(x, y, x + w, y + h,
                                          fill=NODE_BG, outline=border_color,
                                          width=2 if is_selected or is_running else 1,
                                          tags=("node", nid))

            # Header - highlight for running node
            if is_running:
                header_fill = "#2d4a6b"  # Darker blue tint for running
            else:
                header_fill = NODE_HEADER
            self.canvas.create_rectangle(x, y, x + w, y + node.header_height,
                                          fill=header_fill, tags=("node", nid))

            # Running indicator icon in header
            if is_running:
                self.canvas.create_text(x + 15, y + node.header_height / 2,
                                         text="▶", fill=ACCENT,
                                         font=("Segoe UI", 8, "bold"),
                                         tags=("node", nid))

            # Mirror indicator (⇄ icon) in header corner if mirrored
            if is_mirrored:
                self.canvas.create_text(x + w - 15, y + node.header_height / 2,
                                         text="⇄", fill="#cba6f7",
                                         font=("Segoe UI", 8, "bold"),
                                         tags=("node", nid))

            self.canvas.create_text(x + w / 2, y + node.header_height / 2,
                                     text=node.name, fill=TEXT_COLOR,
                                     font=("Segoe UI", 10, "bold"),
                                     tags=("node", nid))

            # Input ports — position depends on mirrored flag
            for pname in node.input_names:
                px, py = node.get_input_port_pos(pname)
                cx, cy = x + px, y + py
                port_color = self._get_port_color(node.get_input_port_type(pname))
                self.canvas.create_oval(cx - PORT_RADIUS, cy - PORT_RADIUS,
                                         cx + PORT_RADIUS, cy + PORT_RADIUS,
                                          fill=port_color, outline="#45475a", width=1,
                                         tags=("port_in", nid, pname))
                # Label — flip anchor based on mirrored state
                if is_mirrored:
                    label_x = cx + PORT_RADIUS + 5
                    anchor = "w"
                else:
                    label_x = cx - PORT_RADIUS - 5
                    anchor = "e"
                self.canvas.create_text(label_x, cy,
                                         text=pname, anchor=anchor,
                                         fill="#a6adc8", font=("Segoe UI", 8),
                                         tags=("label", nid, pname))

            # Output ports — position depends on mirrored flag
            for pname in node.output_names:
                px, py = node.get_output_port_pos(pname)
                cx, cy = x + px, y + py
                port_color = self._get_port_color(node.get_output_port_type(pname))
                self.canvas.create_oval(cx - PORT_RADIUS, cy - PORT_RADIUS,
                                         cx + PORT_RADIUS, cy + PORT_RADIUS,
                                          fill=port_color, outline="#45475a", width=1,
                                          tags=("port_out", nid, pname))
                # Label — flip anchor based on mirrored state
                if is_mirrored:
                    label_x = cx - PORT_RADIUS - 5
                    anchor = "e"
                else:
                    label_x = cx + PORT_RADIUS + 5
                    anchor = "w"
                self.canvas.create_text(label_x, cy,
                                         text=pname, anchor=anchor,
                                         fill="#a6adc8", font=("Segoe UI", 8),
                                         tags=("label", nid, pname))

            # Draw modern progress bar right below the header/title for running nodes
            if is_running and progress > 0:
                bar_height = 6
                bar_y = y + node.header_height + 5  # small gap after header
                bar_x = x + 12  # horizontal padding
                bar_w = w - 24  # total width minus padding on both sides
                bar_fill_w = int(bar_w * progress)

                # Progress track (rounded background pill)
                # Left half-arc
                self.canvas.create_arc(
                    bar_x, bar_y, bar_x + bar_height, bar_y + bar_height,
                    start=90, extent=-180, fill="#1e1e2e", outline="",
                    tags=("progress", nid))
                # Right half-arc
                self.canvas.create_arc(
                    bar_x + bar_w - bar_height, bar_y,
                    bar_x + bar_w + bar_height - bar_height, bar_y + bar_height,
                    start=90, extent=180, fill="#1e1e2e", outline="",
                    tags=("progress", nid))
                # Middle rectangle (track)
                if bar_w > bar_height:
                    self.canvas.create_rectangle(
                        bar_x + bar_height // 2, bar_y,
                        bar_x + bar_w - bar_height // 2, bar_y + bar_height,
                        fill="#1e1e2e", outline="", tags=("progress", nid))

                # Progress fill (rounded pill) - with slight glow effect
                if bar_fill_w > bar_height:
                    # Glow layer (slightly larger, blurred via opacity trick)
                    self.canvas.create_arc(
                        bar_x - 1, bar_y - 1, bar_x + bar_height + 1, bar_y + bar_height + 1,
                        start=90, extent=-180, fill="#0d5faa", outline="",
                        tags=("progress", nid))
                    self.canvas.create_arc(
                        bar_x + bar_fill_w - bar_height + 1, bar_y - 1,
                        bar_x + bar_fill_w + bar_height + 1, bar_y + bar_height + 1,
                        start=90, extent=180, fill="#0d5faa", outline="",
                        tags=("progress", nid))
                    self.canvas.create_rectangle(
                        bar_x + bar_height // 2 - 1, bar_y - 1,
                        bar_x + bar_fill_w - bar_height // 2 + 1, bar_y + bar_height + 1,
                        fill="#0d5faa", outline="", tags=("progress", nid))

                # Main fill layer
                if bar_fill_w > bar_height:
                    self.canvas.create_arc(
                        bar_x, bar_y, bar_x + bar_height, bar_y + bar_height,
                        start=90, extent=-180, fill=ACCENT, outline="",
                        tags=("progress", nid))
                    self.canvas.create_arc(
                        bar_x + bar_fill_w - bar_height, bar_y,
                        bar_x + bar_fill_w, bar_y + bar_height,
                        start=90, extent=180, fill=ACCENT, outline="",
                        tags=("progress", nid))
                    self.canvas.create_rectangle(
                        bar_x + bar_height // 2, bar_y,
                        bar_x + bar_fill_w - bar_height // 2, bar_y + bar_height,
                        fill=ACCENT, outline="", tags=("progress", nid))
                elif bar_fill_w > 0:
                    # Very small progress: just draw a small pill
                    r = bar_height // 2
                    self.canvas.create_arc(
                        bar_x, bar_y, bar_x + r * 2, bar_y + r * 2,
                        start=90, extent=-180, fill=ACCENT, outline="",
                        tags=("progress", nid))
                    self.canvas.create_rectangle(
                        bar_x + r, bar_y, bar_x + bar_fill_w, bar_y + r * 2,
                        fill=ACCENT, outline="", tags=("progress", nid))

                # Percentage text in center of progress bar
                pct_text = f"{int(progress * 100)}%"
                text_x = bar_x + bar_fill_w // 2
                if bar_fill_w > 60:  # Only show text if bar is wide enough
                    self.canvas.create_text(
                        text_x, bar_y + bar_height // 2,
                        text=pct_text, fill="#ffffff",
                        font=("Segoe UI", 7, "bold"), anchor="center",
                        tags=("progress", nid))

            # Draw editable input field for StringInput, Constant, FolderInput,
            # and all Processing modules (inherit from PathOutputModule)
            if node.module_key in ("StringInput", "Constant", "FolderInput") or \
               node.module_key in MODULE_PROCESSING_GROUP:
                self._draw_editable_input(nid, node, x, y)

            # Draw wrapped text area for Display nodes
            if node.module_key == "Display":
                self._draw_display_text(nid, node, x, y)

    def _draw_editable_input(self, nid, node, x, y):
        """Draw an editable input field on StringInput, Constant, FolderInput, or Processing nodes."""
        if not node.editable_inputs:
            return

        input_name = list(node.editable_inputs.keys())[0]
        input_value = node.editable_inputs[input_name]

        # Position below the output ports
        port_row_count = max(len(node.input_names), len(node.output_names))
        
        # For FolderInput, use a multi-line text box to show full path
        if node.module_key == "FolderInput":
            self._draw_folder_input_field(nid, node, x, y, input_name, input_value)
            return

        field_y = y + node.header_height + port_row_count * 24 + 15

        # Draw background rectangle for the input field
        self.canvas.create_rectangle(x + 10, field_y - 12, x + node.width - 10, field_y + 8,
                                      fill="#1e1e2e", outline=SELECTED_BORDER if self.selected_node == nid else "#45475a",
                                      width=1, tags=("editable", nid, input_name))

        # Draw the current value as text
        display_value = str(input_value) if input_value != "" else "Enter value..."
        self.canvas.create_text(x + node.width / 2, field_y - 2,
                                text=display_value, fill=TEXT_COLOR,
                                font=("Segoe UI", 8),
                                tags=("editable_text", nid, input_name))

    def _draw_folder_input_field(self, nid, node, x, y, input_name, input_value):
        """Draw a multi-line text box for FolderInput to display and edit the full path.
        
        Shows the full folder path in an editable Text widget with scroll support.
        Double-click opens a folder selection dialog. Changes are saved on focus loss.
        """
        # Get the text to display
        if input_value:
            display_text = str(input_value)
        else:
            display_text = "Click or double-click to select folder..."

        # Layout calculations
        port_row_count = max(len(node.input_names), len(node.output_names))
        text_area_y = y + node.header_height + port_row_count * 24 + 15
        
        # Multi-line text box dimensions
        FONT = ("Segoe UI", 8)
        LINE_HEIGHT = 14
        MAX_VISIBLE_LINES = 3
        PADDING = 10
        TEXT_BOX_WIDTH = node.width - 2 * PADDING
        TEXT_BOX_HEIGHT = MAX_VISIBLE_LINES * LINE_HEIGHT  # 42px

        # Create a frame to hold the Text widget and optional scrollbar
        frame = tk.Frame(self.canvas, bg="#1e1e2e", highlightthickness=0)

        # Text widget (editable, multi-line)
        text_widget = tk.Text(
            frame,
            wrap=tk.WORD,
            font=FONT,
            fg=TEXT_COLOR,
            bg="#1e1e2e",
            selectbackground="#45475a",
            selectforeground=TEXT_COLOR,
            insertbackground=TEXT_COLOR,
            state=tk.NORMAL,  # Editable
            borderwidth=0,
            highlightthickness=1,
            highlightcolor=SELECTED_BORDER if self.selected_node == nid else "#45475a",
            highlightbackground="#45475a",
            padx=2,
            pady=1,
        )
        text_widget.insert('1.0', display_text)

        # Store reference to text widget for access in event handlers
        text_widget.configure(state='normal')
        text_widget.delete('1.0', tk.END)
        text_widget.insert('1.0', display_text)

        def on_focus_in(event=None):
            """Highlight border when text widget gets focus."""
            try:
                text_widget.configure(highlightcolor=ACCENT, highlightbackground=ACCENT)
            except Exception:
                pass
        
        def on_focus_out(event=None):
            """Save value and restore border style when focus is lost."""
            try:
                current_text = text_widget.get('1.0', tk.END).strip()
                if current_text != display_text:
                    # Update node params
                    node.editable_inputs[input_name] = current_text
                    node.params[input_name] = current_text
                    print(f"[FolderInput] Path updated to: {current_text}")
                text_widget.configure(highlightcolor=SELECTED_BORDER if self.selected_node == nid else "#45475a",
                                     highlightbackground="#45475a")
                # Redraw to reflect changes
                self._draw_all()
            except Exception as e:
                print(f"[FolderInput] Error saving path: {e}")
        
        def on_double_click(event=None):
            """Open folder selection dialog on double-click."""
            self._show_folder_dialog(nid, input_name)
            return "break"  # Prevent further event propagation

        text_widget.bind("<FocusIn>", on_focus_in)
        text_widget.bind("<FocusOut>", on_focus_out)
        text_widget.bind("<Double-Button-1>", on_double_click)
        
        text_widget.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Check if scrollbar is needed (more than MAX_VISIBLE_LINES)
        text_line_count = len(display_text.split('\n'))
        has_scrollbar = text_line_count > MAX_VISIBLE_LINES

        if has_scrollbar:
            scrollbar = DarkScrollbar(frame, orient=tk.VERTICAL, command=text_widget.yview, width=8)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            text_widget.configure(yscrollcommand=scrollbar.set)

        # Embed the frame in the canvas using create_window
        self.canvas.create_window(
            x + PADDING, text_area_y,
            anchor=tk.NW,
            window=frame,
            width=TEXT_BOX_WIDTH,
            height=TEXT_BOX_HEIGHT,
            tags=("editable", nid, input_name)
        )

        # Clamp the node height so the text box never extends past the
        # node outline (covers the case where port rows shrink after load)
        needed_height = (text_area_y - y) + TEXT_BOX_HEIGHT + PADDING
        if node.height < needed_height:
            node.extra_height = needed_height

    def _resolve_design_time_value(self, target_node_id, target_port_name):
        """Resolve the design-time value for a Display node by tracing upstream connections.
        
        This method walks back through the connection graph to find the source value
        that would flow into the Display node's input port at design time (before execution).
        It handles chains of connections and falls back to editable input values on
        source nodes (StringInput, Constant, FolderInput).
        
        Returns the resolved value as a string, or None if no upstream value can be determined.
        """
        # Find the connection that feeds into this Display node's port
        for conn in self.connections:
            if conn.to_node_id == target_node_id and conn.to_port == target_port_name:
                # Found the upstream connection - now trace back
                return self._trace_upstream_value(conn.from_node_id, conn.from_port, visited=set())
        
        # No direct connection found
        return None
    
    def _trace_upstream_value(self, node_id, port_name, visited):
        """Recursively trace upstream to find a concrete value.
        
        Args:
            node_id: The node_id to check for the port value
            port_name: The output port name on that node
            visited: Set of already-visited node_ids to prevent infinite loops
        
        Returns the value as a string, or None if not resolvable.
        """
        # Prevent infinite loops from circular connections
        if node_id in visited:
            return None
        visited.add(node_id)
        
        node = self.nodes.get(node_id)
        if not node:
            return None
        
        # Check if this is a source node with an editable input we can read directly
        if node.module_key == "StringInput" and port_name == "text":
            val = node.editable_inputs.get("text", "")
            return str(val) if val else None
        
        if node.module_key == "Constant" and port_name == "value":
            val = node.editable_inputs.get("value", node.params.get("value", 0.0))
            if val is None:
                return None
            return str(val)
        
        if node.module_key == "FolderInput" and port_name == "folder_path":
            val = node.editable_inputs.get("folder_path", "")
            return str(val) if val else None
        
        # This node's output is fed by another connection - trace further upstream
        for conn in self.connections:
            if conn.from_node_id == node_id and conn.from_port == port_name:
                return self._trace_upstream_value(conn.to_node_id, conn.to_port, visited)
        
        # No upstream connection found for this port
        return None

    def _draw_display_text(self, nid, node, x, y):
        """Draw a fixed 5-row Text widget with vertical scrollbar for Display nodes.

        The text box always shows exactly 5 rows. A vertical scrollbar appears
        only when the text content exceeds 5 lines.
        """
        # Position below the input ports (reduced gap from 10 to 2)
        port_row_count = max(len(node.input_names), len(node.output_names))
        text_area_y = y + node.header_height + port_row_count * 24 + 2

        # Get the text to display: prefer execution value, then resolve design-time upstream value
        display_text = node.display_text
        if not display_text:
            display_text = self._resolve_design_time_value(nid, "value")
        if not display_text:
            display_text = "No value connected"

        # Fixed dimensions: 5 rows visible
        FONT = ("Segoe UI", 8)
        LINE_HEIGHT = 14  # Approximate line height for Segoe UI 8pt
        NUM_VISIBLE_ROWS = 5
        PADDING = 10
        TEXT_BOX_WIDTH = node.width - 2 * PADDING
        TEXT_BOX_HEIGHT = NUM_VISIBLE_ROWS * LINE_HEIGHT  # 70px

        # Create a frame to hold the Text widget and scrollbar
        frame = tk.Frame(self.canvas, bg="#1e1e2e", highlightthickness=0)

        # Text widget (read-only, 5 rows visible)
        text_widget = tk.Text(
            frame,
            wrap=tk.WORD,
            font=FONT,
            fg=TEXT_COLOR,
            bg="#1e1e2e",
            selectbackground="#45475a",
            selectforeground=TEXT_COLOR,
            insertbackground=TEXT_COLOR,
            state=tk.DISABLED,  # Read-only
            borderwidth=0,
            highlightthickness=0,
            padx=2,
            pady=1,
        )
        text_widget.configure(state='normal')
        text_widget.insert('1.0', display_text)
        text_widget.configure(state='disabled')

        # Only pack the scrollbar if content exceeds 5 rows
        text_line_count = display_text.count('\n') + 1
        has_scrollbar = text_line_count > NUM_VISIBLE_ROWS

        text_widget.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        if has_scrollbar:
            scrollbar = DarkScrollbar(frame, orient=tk.VERTICAL, command=text_widget.yview, width=8)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            text_widget.configure(yscrollcommand=scrollbar.set)

        # Embed the frame in the canvas using create_window
        self.canvas.create_window(
            x + PADDING, text_area_y,
            anchor=tk.NW,
            window=frame,
            width=TEXT_BOX_WIDTH,
            height=TEXT_BOX_HEIGHT,
            tags=("display", nid)
        )

    def _on_editable_input_click(self, event):
        """Handle double-click on StringInput, Constant, FolderInput, or Processing nodes."""
        wx = self.canvas.canvasx(event.x)
        wy = self.canvas.canvasy(event.y)

        # Find which node has an editable input at this position
        for nid, node in self.nodes.items():
            if node.module_key not in ("StringInput", "Constant", "FolderInput") and node.module_key not in MODULE_PROCESSING_GROUP:
                continue

            if not node.editable_inputs:
                continue

            # Check if click is anywhere on the node body (including header)
            if not (node.x <= wx <= node.x + node.width and
                    node.y <= wy <= node.y + node.height):
                continue

            input_name = list(node.editable_inputs.keys())[0]

            # For FolderInput: show folder dialog on double-click (Issue 2)
            if node.module_key == "FolderInput":
                self._show_folder_dialog(nid, input_name)
                return

            # For StringInput and Constant: show entry widget
            port_row_count = max(len(node.input_names), len(node.output_names))
            field_y_rel = node.header_height + port_row_count * 24 + 15
            field_top = field_y_rel - 12
            field_bottom = field_y_rel + 8

            field_world_top = node.y + field_top
            field_world_bottom = node.y + field_bottom
            field_left = node.x + 10
            field_right = node.x + node.width - 10

            field_center_x = (field_left + field_right) / 2
            field_center_y = (field_world_top + field_world_bottom) / 2

            # Cancel any ongoing drag before entering edit mode
            self.dragging = None
            self.connecting = None

            self._show_entry_widget(nid, input_name,
                                    field_center_x + 50,
                                    field_center_y + 10)
            return

    def _show_folder_dialog(self, nid, input_name):
        """Show a folder selection dialog for FolderInput nodes."""
        node = self.nodes[nid]
        self.selected_node = nid  # Select the node (Issue 3)
        self._draw_all()  # Redraw to show selection highlight

        # Show folder dialog
        folder = filedialog.askdirectory(title="Select Folder")
        if folder:
            node.editable_inputs[input_name] = folder
            node.params[input_name] = folder
            self._draw_all()

    def _show_entry_widget(self, nid, input_name, x, y):
        """Show an entry widget for editing the input value."""
        node = self.nodes[nid]

        # Track this as the active edit session
        self.editing_node_id = nid

        # Target pixel width for the text area (display rectangle is node.width - 20)
        target_pixel_width = node.width - 20

        # Accurately size the entry to match the display rectangle's pixel width
        def _measure(width_val):
            te = tk.Entry(self.canvas, bg=NODE_BG, fg=TEXT_COLOR,
                          font=("Segoe UI", 9), relief="solid", bd=1)
            te.config(width=width_val)
            tw = self.canvas.create_window(0, 0, window=te, anchor="nw")
            self.canvas.update_idletasks()
            w = te.winfo_reqwidth()
            self.canvas.delete(tw)
            te.destroy()
            return w

        w10 = _measure(10)
        w50 = _measure(50)

        pixels_per_char = (w50 - w10) / 40.0
        fixed_overhead = w10 - 10 * pixels_per_char

        if pixels_per_char <= 0:
            pixels_per_char = 6
            fixed_overhead = 2

        char_count = max(10, int((target_pixel_width - fixed_overhead) / pixels_per_char))

        # Create the entry widget with calculated width
        entry = tk.Entry(self.canvas, bg=NODE_BG, fg=TEXT_COLOR,
                         font=("Segoe UI", 9), relief="solid", bd=1)
        entry.insert(0, node.editable_inputs[input_name])
        entry.config(width=char_count)

        # Position the entry widget
        self.canvas.create_window(x - 50, y - 10, window=entry, anchor="center",
                                  tags=("entry_widget", nid))
        
        # Store direct reference to the entry widget for later access
        self._active_entry_widget = entry

        # Bind events for the entry widget
        def on_focus_in(event=None):
            entry.select_range(0, "end")

        def _save_and_close():
            """Save value and close entry widget."""
            raw_value = entry.get()

            if node.module_key == "Constant":
                try:
                    value = float(raw_value)
                except ValueError:
                    print(f"\n[Warning] Invalid Input: Please enter a valid {node.module_key} value")
                    return
                # Map back to the internal param name
                internal_name = "output_folder_name" if node.module_key in MODULE_PROCESSING_GROUP else input_name
                node.editable_inputs[input_name] = value
                node.params[internal_name] = value
            elif node.module_key == "FolderInput":
                if raw_value.strip() and os.path.isdir(raw_value.strip()):
                    node.editable_inputs[input_name] = raw_value.strip()
                    node.params[input_name] = raw_value.strip()
                else:
                    folder = filedialog.askdirectory(title="Select Folder")
                    if folder:
                        node.editable_inputs[input_name] = folder
                        node.params[input_name] = folder
            elif node.module_key in MODULE_PROCESSING_GROUP and input_name == "folder_name":
                sanitized = PathOutputModule._sanitize_folder_name(raw_value)
                node.editable_inputs[input_name] = sanitized
                node.params["output_folder_name"] = sanitized
            else:
                node.editable_inputs[input_name] = raw_value
                node.params[input_name] = raw_value

            self.editing_node_id = None
            self._active_entry_widget = None
            self.canvas.delete(("entry_widget", nid))
            self._draw_all()

        def on_return(event=None):
            _save_and_close()

        def on_focus_out(event=None):
            _save_and_close()

        entry.bind("<FocusIn>", on_focus_in)
        entry.bind("<Return>", on_return)
        entry.bind("<Escape>", lambda e: (self._cancel_edit(nid), self._draw_all()))
        entry.bind("<ButtonRelease-1>", lambda e: entry.focus_set())
        entry.bind("<ButtonPress-1>", lambda e: "break")

        entry.focus_set()

    def _cancel_edit(self, nid):
        """Cancel editing for a node and remove its entry widget."""
        self.editing_node_id = None
        self.canvas.delete(("entry_widget", nid))

    def _draw_connections(self):
        """Draw all connection lines."""
        for conn in self.connections:
            from_node = self.nodes.get(conn.from_node_id)
            to_node = self.nodes.get(conn.to_node_id)
            if not from_node or not to_node:
                continue

            fx, fy = from_node.get_output_port_pos(conn.from_port)
            tx, ty = to_node.get_input_port_pos(conn.to_port)

            sx, sy = from_node.x + fx, from_node.y + fy
            ex, ey = to_node.x + tx, to_node.y + ty

            # Bezier curve using multiple line segments for smoothness
            dx = abs(ex - sx)
            cp1x = sx + max(dx * 0.4, CONNECT_CURVE)
            cp2x = ex - max(dx * 0.4, CONNECT_CURVE)
            self.canvas.create_line(sx, sy, cp1x, sy, cp2x, ey, ex, ey,
                                      fill=CONNECT_COLOR, width=2.5,
                                      smooth=True, tags=("conn",
                                                         conn.from_node_id, conn.to_node_id))

    # -----------------------------------------------------------------------
    #  Console Context Menu
    # -----------------------------------------------------------------------

    def _show_console_context_menu(self, event):
        """Show context menu on right-click in the console area."""
        try:
            self.console_context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.console_context_menu.grab_release()

    def _clear_console(self):
        """Clear all text from the console widget."""
        self.console_text.configure(state='normal')
        self.console_text.delete('1.0', tk.END)
        self.console_text.configure(state='disabled')

    # -----------------------------------------------------------------------
    #  Canvas Mouse Events
    # -----------------------------------------------------------------------

    def _on_canvas_press(self, event):
        if event.num == 3:  # Right click
            return

        # Task 1: If editing, check if clicking outside the editing node
        if self.editing_node_id is not None:
            wx = self.canvas.canvasx(event.x)
            wy = self.canvas.canvasy(event.y)
            editing_node = self.nodes.get(self.editing_node_id)
            if editing_node and not (editing_node.x <= wx <= editing_node.x + editing_node.width and
                                     editing_node.y <= wy <= editing_node.y + editing_node.height):
                # Use the stored entry widget reference instead of nametowidget
                entry = getattr(self, '_active_entry_widget', None)
                if entry:
                    try:
                        input_name = list(editing_node.editable_inputs.keys())[0]
                        raw_value = entry.get()

                        if editing_node.module_key == "Constant":
                            value = float(raw_value)
                            editing_node.editable_inputs[input_name] = value
                            editing_node.params["output_folder_name" if editing_node.module_key in MODULE_PROCESSING_GROUP else input_name] = value
                        elif editing_node.module_key == "FolderInput":
                            if raw_value.strip() and os.path.isdir(raw_value.strip()):
                                editing_node.editable_inputs[input_name] = raw_value.strip()
                                editing_node.params[input_name] = raw_value.strip()
                            else:
                                folder = filedialog.askdirectory(title="Select Folder")
                                if folder:
                                    editing_node.editable_inputs[input_name] = folder
                                    editing_node.params[input_name] = folder
                        elif editing_node.module_key in MODULE_PROCESSING_GROUP and input_name == "folder_name":
                            sanitized = PathOutputModule._sanitize_folder_name(raw_value)
                            editing_node.editable_inputs[input_name] = sanitized
                            editing_node.params["output_folder_name"] = sanitized
                        else:
                            editing_node.editable_inputs[input_name] = raw_value
                            editing_node.params[input_name] = raw_value
                    except (ValueError, tk.TclError):
                        pass
                # Clean up entry widget
                if hasattr(self, '_active_entry_widget') and self._active_entry_widget:
                    try:
                        self._active_entry_widget.destroy()
                    except Exception:
                        pass
                    self._active_entry_widget = None
                self.canvas.delete(("entry_widget", self.editing_node_id))
                self.editing_node_id = None
                self._draw_all()
            return

        # Convert widget coordinates to world (content) coordinates
        wx = self.canvas.canvasx(event.x)
        wy = self.canvas.canvasy(event.y)

        # Check if clicking on a node first
        hit_node_id = self._find_node_at(wx, wy)

        if hit_node_id is not None:
            hit_node = self.nodes[hit_node_id]
            hit_port = hit_node.get_port_at(wx, wy, threshold=12)
            if hit_port:
                nid, pname, side = hit_node_id, hit_port[0], hit_port[1]
                self.connecting = (nid, pname, side)
                self.connect_start = (wx, wy)
                return

            # Click is on the node body — select AND drag the node (Issue 3)
            self.selected_node = hit_node_id
            self._draw_all()  # Redraw immediately to show selection highlight
            self.dragging = hit_node
            self._drag_offset_x = wx - hit_node.x
            self._drag_offset_y = wy - hit_node.y
            self.undo_mgr.push(self._get_state)
            return

        # Click is on empty space — pan mode
        self.canvas.scan_mark(event.x, event.y)
        self.pan_start = (event.x, event.y, 0, 0)
        self.selected_node = None
        self.selected_connection = None

    def _on_canvas_drag(self, event):
        wx = self.canvas.canvasx(event.x)
        wy = self.canvas.canvasy(event.y)

        if self.connecting:
            self._draw_all()
            sx, sy = self.connect_start
            ex, ey = wx, wy
            self.canvas.create_line(sx, sy, ex, ey, fill=CONNECT_COLOR,
                                     width=2, dash=(4, 4), tags="temp_conn")
            return

        if self.dragging:
            if not isinstance(self.dragging, WorkflowNode):
                print(f"WARNING: dragging is {type(self.dragging)}, resetting")
                self.dragging = None
                return
            new_x = wx - self._drag_offset_x
            new_y = wy - self._drag_offset_y
            new_x = round(new_x / 25) * 25
            new_y = round(new_y / 25) * 25
            self.dragging.x = new_x
            self.dragging.y = new_y
            self._draw_all()
            return

        if self.pan_start:
            dx = event.x - self.pan_start[0]
            dy = event.y - self.pan_start[1]
            self.canvas.scan_dragto(event.x, event.y, gain=1)
            self.pan_start = (event.x, event.y, 0, 0)

    def _on_canvas_release(self, event):
        if self.connecting:
            wx = self.canvas.canvasx(event.x)
            wy = self.canvas.canvasy(event.y)
            hit = self._find_port(wx, wy)
            if hit:
                nid, pname, side = hit
                from_nid, from_port, from_side = self.connecting
                if (nid != from_nid and side != from_side):
                    valid = False
                    if from_side == "output" and side == "input":
                        valid = True
                    elif from_side == "input" and side == "output":
                        valid = True
                    if valid:
                        if from_side == "output":
                            from_node = self.nodes[from_nid]
                            to_node = self.nodes[nid]
                            from_type = from_node.get_output_port_type(from_port)
                            to_type = to_node.get_input_port_type(pname)
                        else:
                            from_node = self.nodes[nid]
                            to_node = self.nodes[from_nid]
                            from_type = from_node.get_output_port_type(pname)
                            to_type = to_node.get_input_port_type(from_port)

                        if self._types_compatible(from_type, to_type):
                            if from_side == "output":
                                conn = Connection(from_nid, from_port, nid, pname)
                            else:
                                conn = Connection(nid, pname, from_nid, from_port)
                            self.connections.append(conn)
                            self.undo_mgr.push(self._get_state)

            self.connecting = None
            self.connect_start = None
            self._draw_all()
            return

        self.dragging = None
        self.pan_start = None

    def _on_canvas_motion(self, event):
        """Update cursor based on what's under the mouse."""
        wx = self.canvas.canvasx(event.x)
        wy = self.canvas.canvasy(event.y)
        hit_conn = self._find_connection_at(wx, wy, threshold=30)
        if hit_conn:
            self.canvas.config(cursor="hand2")
        else:
            hit_port = self._find_port(wx, wy)
            hit_node = self._find_node_at(wx, wy)
            if hit_port:
                self.canvas.config(cursor="hand2")
            elif hit_node:
                self.canvas.config(cursor="fleur")
            else:
                self.canvas.config(cursor="cross")

    def _on_canvas_right_click(self, event):
        wx = self.canvas.canvasx(event.x)
        wy = self.canvas.canvasy(event.y)

        hit_port = self._find_port(wx, wy)
        if hit_port:
            self.selected_node = hit_port[0]
            self.selected_connection = None
            self.context_menu.post(event.x_root, event.y_root)
            return

        hit_conn = self._find_connection_at(wx, wy, threshold=30)
        if hit_conn:
            self.selected_node = None
            self.selected_connection = hit_conn
            self.context_menu.post(event.x_root, event.y_root)
            return

        hit_node_id = self._find_node_at(wx, wy)
        if hit_node_id is not None:
            self.selected_node = hit_node_id
            self.selected_connection = None
            self.context_menu.post(event.x_root, event.y_root)
            return

        self.selected_node = None
        self.selected_connection = None

    def _on_mousewheel(self, event):
        if event.num == 5 or event.delta < 0:
            self.canvas.yview_scroll(2, "units")
            self.canvas.xview_scroll(2, "units")
        else:
            self.canvas.yview_scroll(-2, "units")
            self.canvas.xview_scroll(-2, "units")

    # -----------------------------------------------------------------------
    #  Hit Testing
    # -----------------------------------------------------------------------

    def _find_node_at(self, x, y):
        """Find the topmost node at (x, y). Returns the node ID (int) or None."""
        for nid, node in self.nodes.items():
            if node.contains_point(x, y):
                return nid
        return None

    def _find_port(self, x, y):
        """Find the closest port near (x, y). Returns (node_id, port_name, 'input'|'output') or None."""
        best = None
        best_dist = float('inf')
        for nid, node in self.nodes.items():
            result = node.get_port_at(x, y, threshold=PORT_HIT_THRESHOLD)
            if result:
                port_name, side = result
                if side == "input":
                    px, py = node.get_input_port_pos(port_name)
                else:
                    px, py = node.get_output_port_pos(port_name)
                dist = math.hypot(x - (node.x + px), y - (node.y + py))
                if dist < best_dist:
                    best_dist = dist
                    best = (nid, port_name, side)
        return best

    def _find_connection_at(self, x, y, threshold=20):
        """Find the closest connection near (x, y). Returns the Connection or None."""
        best = None
        best_dist = float('inf')
        for conn in self.connections:
            from_node = self.nodes.get(conn.from_node_id)
            to_node = self.nodes.get(conn.to_node_id)
            if not from_node or not to_node:
                continue

            fx, fy = from_node.x + from_node.get_output_port_pos(conn.from_port)[0], from_node.y + from_node.get_output_port_pos(conn.from_port)[1]
            tx, ty = to_node.x + to_node.get_input_port_pos(conn.to_port)[0], to_node.y + to_node.get_input_port_pos(conn.to_port)[1]

            dist_straight = self._point_to_line_dist(x, y, fx, fy, tx, ty)
            if dist_straight > threshold:
                continue

            dist = self._point_to_segment_dist(x, y, fx, fy, tx, ty)
            if dist < best_dist:
                best_dist = dist
                best = conn

        if best_dist <= threshold:
            return best
        return None

    def _point_to_segment_dist(self, px, py, x1, y1, x2, y2):
        """Calculate the minimum distance from point (px, py) to line segment (x1,y1)-(x2,y2)."""
        sx, sy = x1, y1
        ex, ey = x2, y2
        dx = abs(ex - sx)
        cp1x = sx + max(dx * 0.4, CONNECT_CURVE)
        cp2x = ex - max(dx * 0.4, CONNECT_CURVE)

        min_dist = float('inf')
        for t in [i / 19.0 for i in range(20)]:
            u = 1 - t
            bx = (u**3 * sx) + (3 * u**2 * t * cp1x) + (3 * u * t**2 * cp2x) + (t**3 * ex)
            by = (u**3 * sy) + (3 * u**2 * t * sy) + (3 * u * t**2 * ey) + (t**3 * ey)
            d = math.hypot(px - bx, py - by)
            if d < min_dist:
                min_dist = d
        return min_dist

    def _point_to_line_dist(self, px, py, x1, y1, x2, y2):
        """Calculate the minimum distance from point (px, py) to line segment (x1,y1)-(x2,y2)."""
        dx = x2 - x1
        dy = y2 - y1
        length_sq = dx * dx + dy * dy

        if length_sq == 0:
            return math.hypot(px - x1, py - y1)

        t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / length_sq))
        closest_x = x1 + t * dx
        closest_y = y1 + t * dy

        return math.hypot(px - closest_x, py - closest_y)

    def _types_compatible(self, type1, type2):
        """Check if two port types are compatible for connection."""
        if type1 == type2:
            return True
        if type1 == "any" or type2 == "any":
            return True
        if {type1, type2} == {"path", "str"}:
            return True
        if {type1, type2} == {"int", "float"}:
            return True
        if {type1, type2} == {"str", "list"}:
            return True
        return False

    # -----------------------------------------------------------------------
    #  Node Management
    # -----------------------------------------------------------------------

    def _add_node(self, module_key, x, y):
        nid = self.next_node_id
        self.next_node_id += 1
        node = WorkflowNode(nid, module_key, x, y)
        self.nodes[nid] = node
        self.selected_node = nid
        self._draw_all()
        self.undo_mgr.push(self._get_state)

    def _delete_selected_node(self):
        if not self.selected_node:
            return
        nid = self.selected_node
        self.connections = [c for c in self.connections
                            if c.from_node_id != nid and c.to_node_id != nid]
        del self.nodes[nid]
        self.selected_node = None
        self.undo_mgr.push(self._get_state)
        self._draw_all()

    def _delete_selected_conn(self):
        if not self.selected_connection:
            return
        conn = self.selected_connection
        self.connections.remove(conn)
        self.selected_connection = None
        self.undo_mgr.push(self._get_state)
        self._draw_all()

    # -----------------------------------------------------------------------
    #  Mirror Selected Node (new feature)
    # -----------------------------------------------------------------------

    def _mirror_selected_node(self):
        """Mirror the selected node horizontally (swap input/output port sides)."""
        if self.selected_node is None:
            print("[Info] No node selected. Click a node first.")
            return
        
        node = self.nodes.get(self.selected_node)
        if not node:
            return
        
        # Toggle mirrored state
        node.mirrored = not node.mirrored
        status = "Mirrored" if node.mirrored else "Unmirrored"
        print(f"[Info] Node '{node.name}' ({self.selected_node}) {status}")
        
        self.undo_mgr.push(self._get_state)
        self._draw_all()

    # -----------------------------------------------------------------------
    #  Undo / Redo
    # -----------------------------------------------------------------------

    def _get_state(self):
        """Serialize current state for undo/redo."""
        return {
            "nodes": {nid: (n.module_key, n.x, n.y, dict(n.params), n.mirrored)
                      for nid, n in self.nodes.items()},
            "connections": [(c.from_node_id, c.from_port, c.to_node_id, c.to_port)
                            for c in self.connections],
            "next_id": self.next_node_id,
        }

    def _restore_state(self, state):
        """Restore a previously saved state."""
        self.nodes.clear()
        self.connections.clear()
        for nid, (mkey, x, y, params, mirrored) in state["nodes"].items():
            node = WorkflowNode(nid, mkey, x, y)
            node.params = params
            node.mirrored = mirrored
            self.nodes[nid] = node
        for (fid, fp, tid, tp) in state["connections"]:
            self.connections.append(Connection(fid, fp, tid, tp))
        self.next_node_id = state["next_id"]
        self._draw_all()

    def _undo(self):
        state = self.undo_mgr.undo()
        if state:
            self._restore_state(state)
            self.lbl_status.config(text="Undo")

    def _redo(self):
        state = self.undo_mgr.redo()
        if state:
            self._restore_state(state)
            self.lbl_status.config(text="Redo")

    # -----------------------------------------------------------------------
    #  Clear Canvas
    # -----------------------------------------------------------------------

    def _clear_canvas(self):
        print("\n[Info] Clearing all nodes and connections...")
        self.nodes.clear()
        self.connections.clear()
        self.selected_node = None
        self.undo_mgr.push(self._get_state)
        self._draw_all()

    def _zoom_fit(self):
        """Fit all nodes and connections within the canvas view."""
        if not self.nodes:
            return

        min_x = float('inf')
        min_y = float('inf')
        max_x = float('-inf')
        max_y = float('-inf')

        for nid, node in self.nodes.items():
            if node.x < min_x:
                min_x = node.x
            if node.y < min_y:
                min_y = node.y
            nx = node.x + node.width
            ny = node.y + node.height
            if nx > max_x:
                max_x = nx
            if ny > max_y:
                max_y = ny

        for conn in self.connections:
            from_node = self.nodes.get(conn.from_node_id)
            to_node = self.nodes.get(conn.to_node_id)
            if not from_node or not to_node:
                continue
            fx, fy = from_node.x + from_node.get_output_port_pos(conn.from_port)[0], from_node.y + from_node.get_output_port_pos(conn.from_port)[1]
            tx, ty = to_node.x + to_node.get_input_port_pos(conn.to_port)[0], to_node.y + to_node.get_input_port_pos(conn.to_port)[1]
            min_x = min(min_x, fx)
            min_y = min(min_y, fy)
            max_x = max(max_x, fx)
            max_y = max(max_y, fy)

        padding = 50
        min_x -= padding
        min_y -= padding
        max_x += padding
        max_y += padding

        content_width = max_x - min_x
        content_height = max_y - min_y

        canvas_w = self.canvas.winfo_width()
        canvas_h = self.canvas.winfo_height()

        if canvas_w <= 0 or canvas_h <= 0:
            return

        self.canvas.configure(scrollregion=(min_x, min_y, max_x, max_y))

        if content_width > 0 and content_height > 0:
            center_x = (min_x + max_x) / 2
            center_y = (min_y + max_y) / 2
            view_left = center_x - canvas_w / 2
            view_top = center_y - canvas_h / 2
            scroll_frac_x = (view_left - min_x) / content_width
            scroll_frac_y = (view_top - min_y) / content_height
            self.canvas.xview_moveto(max(0.0, min(1.0, scroll_frac_x)))
            self.canvas.yview_moveto(max(0.0, min(1.0, scroll_frac_y)))

    # -----------------------------------------------------------------------
    #  Workflow Import/Export
    # -----------------------------------------------------------------------

    def _serialize_workflow(self):
        """Serialize the current workflow to a JSON-compatible dictionary."""
        data = {
            "version": "1.0",
            "nodes": [],
            "connections": [],
        }
        for nid, node in self.nodes.items():
            node_data = {
                "id": nid,
                "module_key": node.module_key,
                "x": node.x,
                "y": node.y,
                "params": node.params,
                "mirrored": node.mirrored,
            }
            data["nodes"].append(node_data)

        for conn in self.connections:
            conn_data = {
                "from_node_id": conn.from_node_id,
                "from_port": conn.from_port,
                "to_node_id": conn.to_node_id,
                "to_port": conn.to_port,
            }
            data["connections"].append(conn_data)

        return data

    def _export_workflow(self):
        """Export the current workflow to a JSON file."""
        if not self.nodes and not self.connections:
            print("[Warning] No workflow to export. Add at least one node.")
            return

        file_path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            title="Export Workflow",
        )
        if not file_path:
            return

        try:
            data = self._serialize_workflow()
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            print(f"[Info] Workflow exported to: {file_path}")
            self.lbl_status.config(text=f"Exported to {os.path.basename(file_path)}")
        except Exception as e:
            print(f"[Error] Failed to export workflow: {e}")

    def _deserialize_workflow(self, data):
        """Deserialize a JSON dictionary and rebuild the workflow on the canvas.

        Returns True on success, False on failure.
        """
        version = data.get("version", "1.0")
        print(f"[Info] Importing workflow (version {version})...")

        # Clear existing canvas
        self.nodes.clear()
        self.connections.clear()
        self.selected_node = None
        self.selected_connection = None

        # Determine next_node_id to avoid conflicts
        max_id = 0
        for node_data in data.get("nodes", []):
            nid = node_data.get("id")
            if isinstance(nid, int) and nid > max_id:
                max_id = nid
        self.next_node_id = max_id + 1

        # Recreate nodes
        for node_data in data.get("nodes", []):
            nid = node_data["id"]
            module_key = node_data["module_key"]
            x = node_data.get("x", 50)
            y = node_data.get("y", 50)
            params = node_data.get("params", {})
            mirrored = node_data.get("mirrored", False)

            if module_key not in MODULE_REGISTRY:
                print(f"[Warning] Unknown module '{module_key}' for node {nid}, skipping.")
                continue

            # Build a new WorkflowNode with the stored params
            node = WorkflowNode(nid, module_key, x, y)
            # Override params with imported values
            node.params.update(params)
            node.mirrored = mirrored

            self.nodes[nid] = node

        # Recreate connections
        for conn_data in data.get("connections", []):
            from_nid = conn_data.get("from_node_id")
            from_port = conn_data.get("from_port")
            to_nid = conn_data.get("to_node_id")
            to_port = conn_data.get("to_port")

            if from_nid not in self.nodes or to_nid not in self.nodes:
                print(f"[Warning] Connection references missing node, skipping.")
                continue

            from_node = self.nodes[from_nid]
            to_node = self.nodes[to_nid]

            if from_port not in from_node.output_names:
                print(f"[Warning] Connection references unknown output port '{from_port}', skipping.")
                continue
            if to_port not in to_node.input_names:
                print(f"[Warning] Connection references unknown input port '{to_port}', skipping.")
                continue

            self.connections.append(Connection(from_nid, from_port, to_nid, to_port))

        # Refresh the canvas
        self._draw_all()
        print(f"[Info] Imported {len(self.nodes)} nodes and {len(self.connections)} connections.")
        return True

    def _import_workflow(self):
        """Import a workflow from a JSON file."""
        file_path = filedialog.askopenfilename(
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            title="Import Workflow",
        )
        if not file_path:
            return

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            print(f"[Error] Invalid JSON in workflow file: {e}")
            return
        except Exception as e:
            print(f"[Error] Failed to read workflow file: {e}")
            return

        if not isinstance(data, dict) or "nodes" not in data:
            print("[Error] Invalid workflow file format.")
            return

        # Confirm overwrite
        if self.nodes or self.connections:
            confirm = tk.messagebox.askyesno(
                "Import Workflow",
                "The current canvas has content. Importing will replace it. Continue?",
            )
            if not confirm:
                return

        if self._deserialize_workflow(data):
            self.lbl_status.config(text=f"Imported from {os.path.basename(file_path)}")

    # -----------------------------------------------------------------------
    #  Workflow Execution
    # -----------------------------------------------------------------------

    def _get_upstream_module_node_ids(self, nid):
        """Return ids of nodes whose 'output_folder' output feeds into node *nid*.

        Only direct predecessors are considered (the module that produced the
        folder this node reads from), and only when the connection actually
        carries an ``output_folder`` path port.
        """
        upstream = []
        for conn in self.connections:
            if conn.to_node_id != nid or conn.from_port != "output_folder":
                continue
            src = self.nodes.get(conn.from_node_id)
            if src is None or src.module_key not in MODULE_PROCESSING_GROUP:
                continue
            if conn.from_node_id not in upstream:
                upstream.append(conn.from_node_id)
        return upstream

    def _clear_module_output_folder(self, nid, runtime_inputs=None):
        """Clear the output folder of module node *nid* (best-effort).

        Rebuilds a module instance from the node's current parameters and
        asks it to empty its output folder.  *runtime_inputs* — if given —
        overrides the stored parameters with the values actually resolved
        during execution (e.g. a ``folder_path`` that arrived via a
        connection and is therefore empty in the saved node params).
        The module's own safety guard prevents clearing when the output
        path coincides with a source folder.
        """
        from modules import (
            ConvertPng2Jpg, TrimImages, SplitImages, GeneratePDF,
            PdfToJpg, SanitizeFilename,
        )
        module_map = {
            "ConvertPng2Jpg": ConvertPng2Jpg,
            "TrimImages": TrimImages,
            "SplitImages": SplitImages,
            "GeneratePDF": GeneratePDF,
            "PdfToJpg": PdfToJpg,
            "SanitizeFilename": SanitizeFilename,
        }
        node = self.nodes.get(nid)
        if node is None:
            return
        mod_cls = module_map.get(node.module_key)
        if mod_cls is None:
            return
        mod = mod_cls()
        for pname in ("folder_path", "output_folder_name"):
            if pname in node.params:
                value = node.params.get(pname)
                if runtime_inputs and pname in runtime_inputs:
                    value = runtime_inputs[pname]
                mod.set_param(pname, value)
        # Prefer the folder actually produced during execution (if known):
        # re-deriving it from folder_path/output_folder_name would compute a
        # SIBLING path when folder_path was overridden with the module's own
        # output folder, so the real output folder would never be cleared.
        explicit_dir = None
        if runtime_inputs and runtime_inputs.get("output_folder"):
            explicit_dir = runtime_inputs["output_folder"]
        try:
            mod.clear_output_folder(output_dir=explicit_dir)
        except Exception as e:
            print(f"[Clear] Failed to clear output of '{node.name}': {e}")

    def _execute_workflow(self):
        if self._is_running:
            print("\n[Info] Execution already in progress, please wait...")
            return
        if not self.nodes:
            print("\n[Warning] No Nodes: Add at least one module to the canvas.")
            return

        errors = []
        for conn in self.connections:
            if conn.from_node_id not in self.nodes:
                errors.append(f"Connection references missing node {conn.from_node_id}")
                continue
            if conn.to_node_id not in self.nodes:
                errors.append(f"Connection references missing node {conn.to_node_id}")
                continue
            from_node = self.nodes[conn.from_node_id]
            to_node = self.nodes[conn.to_node_id]
            if conn.from_port not in from_node.output_names:
                errors.append(f"Node {from_node.name}: output port '{conn.from_port}' doesn't exist")
            if conn.to_port not in to_node.input_names:
                errors.append(f"Node {to_node.name}: input port '{conn.to_port}' doesn't exist")
            from_type = from_node.get_output_port_type(conn.from_port)
            to_type = to_node.get_input_port_type(conn.to_port)
            if not self._types_compatible(from_type, to_type):
                errors.append(f"Type mismatch: {from_type} -> {to_type} "
                              f"({from_node.name}:{conn.from_port} -> {to_node.name}:{conn.to_port})")

        if errors:
            print("\n[Error] Validation Error:")
            for err in errors:
                print(f"  - {err}")
            return

        # Start execution in a separate thread to avoid UI freeze
        self._is_running = True
        self._stop_requested = False
        self.btn_execute.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        self.lbl_status.config(text="Running...")
        
        # Reset progress state
        self._executing_node_id = None
        self._executing_progress = {}
        self._update_sidebar_progress()
        self._draw_all()

        # Run pipeline in background thread
        thread = threading.Thread(target=self._run_pipeline_thread, daemon=True)
        thread.start()

        # Start the progress animation loop on the main thread
        self.root.after(200, self._update_canvas_progress)

    def _run_pipeline_thread(self):
        """Run the pipeline in a separate thread, with UI updates via root.after()."""
        try:
            self._run_pipeline()
        except Exception as e:
            self.root.after(0, lambda: print(f"\n[Error] Execution Error: {e}"))
        finally:
            # Reset execution state on main thread
            self.root.after(0, self._execution_complete)

    def _execution_complete(self):
        """Reset UI state after execution completes."""
        self._is_running = False
        self._stop_requested = False
        self._executing_node_id = None
        self._executing_progress = {}
        self.btn_execute.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        self.lbl_status.config(text="Ready")
        self._update_sidebar_progress()
        self._draw_all()

    def _stop_pipeline(self):
        """Request the pipeline to stop execution."""
        if not self._is_running:
            return
        print("\n[Info] Stop requested...")
        with self._stop_lock:
            self._stop_requested = True
        self.lbl_status.config(text="Stopping...")

    def _check_stop_request(self):
        """Thread-safe check for stop request. Returns True if stopped."""
        with self._stop_lock:
            return self._stop_requested

    def _set_executing(self, node_id, progress):
        """Set the currently executing node and its progress (called from main thread)."""
        self._executing_node_id = node_id
        self._executing_progress[node_id] = progress
        self._draw_all()
        self._update_sidebar_progress()

    def _update_progress_bar(self, completed, total):
        """Update overall progress indication (called from main thread)."""
        if total > 0:
            pct = completed / total
            self.lbl_status.config(text=f"Progress: {completed}/{total} ({pct:.0%})")

    def _update_canvas_progress(self):
        """Continuously update canvas node progress during execution."""
        if not self._is_running:
            return
        # Gradually increase progress for the currently executing node
        if self._executing_node_id is not None:
            current = self._executing_progress.get(self._executing_node_id, 0.0)
            if current < 1.0:
                new_progress = min(current + 0.05, 1.0)
                self._executing_progress[self._executing_node_id] = new_progress
                self._draw_all()
                self._update_sidebar_progress()
        # Schedule next update (every 200ms)
        self.root.after(200, self._update_canvas_progress)

    def _run_pipeline(self):
        """Execute the workflow by resolving dependencies (runs in background thread)."""
        from modules import (
            ConvertPng2Jpg, TrimImages, SplitImages, GeneratePDF,
            FolderInput, PdfToJpg, Display, SanitizeFilename,
        )

        module_map = {
            "ConvertPng2Jpg": ConvertPng2Jpg,
            "TrimImages": TrimImages,
            "SplitImages": SplitImages,
            "GeneratePDF": GeneratePDF,
            "FolderInput": FolderInput,
            "PdfToJpg": PdfToJpg,
            "Display": Display,
            "SanitizeFilename": SanitizeFilename,
        }

        in_degree = {nid: 0 for nid in self.nodes}
        adj = {nid: [] for nid in self.nodes}
        conn_map = {}

        for conn in self.connections:
            adj[conn.from_node_id].append(conn.to_node_id)
            in_degree[conn.to_node_id] += 1
            if conn.to_node_id not in conn_map:
                conn_map[conn.to_node_id] = []
            conn_map[conn.to_node_id].append((conn.from_node_id, conn.from_port, conn.to_port))

        queue = [nid for nid in self.nodes if in_degree[nid] == 0]
        order = []
        while queue:
            nid = queue.pop(0)
            order.append(nid)
            for neighbor in adj[nid]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(order) != len(self.nodes):
            print("\n[Error] Circular Dependency: The workflow contains circular dependencies!")
            return

        # Pre-execution validation: Check all Folder Input nodes have valid paths
        print("=" * 50)
        print("Starting workflow execution...\n")
        print(f"Nodes: {len(self.nodes)}, Connections: {len(self.connections)}\n")
        print("=" * 50)

        # First pass: Execute all Folder Input nodes to collect their values
        results = {}
        for nid in order:
            node = self.nodes[nid]
            if node.module_key == "FolderInput":
                mod = FolderInput()
                mod.set_param("folder_path", node.params.get("folder_path", ""))
                # Pass stop-check callback to FolderInput as well
                mod._stop_check = lambda: self._check_stop_request()
                output = mod.execute()
                folder_path = output.get("folder_path", "")

                if not folder_path:
                    # No path set - report error and abort
                    print(f"\n[Validation] Folder Input '{node.name}' has no path set.")
                    print(f"\n[Error] Missing Folder Input: "
                          f"Folder Input node '{node.name}' has no path set.\n"
                          f"Please double-click the node to select a folder before executing.")
                    self.root.after(0, lambda: self.lbl_status.config(text="Ready"))
                    return
                else:
                    print(f"[Validation] Folder Input '{node.name}': {folder_path}")
                    results[nid] = output

        # Second pass: Validate all upstream connections have valid values
        errors = []
        for nid in order:
            node = self.nodes[nid]
            if node.module_key == "FolderInput":
                continue
            # Display nodes are terminal display nodes - skip strict validation for them
            if node.module_key == "Display":
                continue

            for pname, pinfo in node.data["inputs"].items():
                for conn in self.connections:
                    if conn.to_node_id == nid and conn.to_port == pname:
                        src_results = results.get(conn.from_node_id, {})
                        # Check using the SOURCE port name (conn.from_port) from source results
                        if conn.from_port in src_results:
                            value = src_results[conn.from_port]
                            if value == "" or value is None:
                                errors.append(f"Node '{node.name}' input '{pname}' is empty (from {self.nodes[conn.from_node_id].name}['{conn.from_port}'])")

        if errors:
            print("\n[Error] Validation Error:")
            for err in errors:
                print(f"  - {err}")
            print("\nPlease set valid values for all required inputs before executing.")
            self.root.after(0, lambda: self.lbl_status.config(text="Ready"))
            return

        # Third pass: Execute all non-FolderInput nodes with progress tracking
        print("\n" + "-" * 50)
        print("Executing workflow nodes...")
        print("-" * 50)

        total_nodes = len(order) - sum(1 for nid in order if self.nodes[nid].module_key == "FolderInput")
        completed_count = 0

        for nid in order:
            node = self.nodes[nid]
            if node.module_key == "FolderInput":
                continue

            mod_cls = module_map.get(node.module_key)
            if not mod_cls:
                continue

            # Mark node as executing (set data directly in background thread)
            self._executing_node_id = nid
            self._executing_progress[nid] = 0.0
            # Schedule UI update on main thread
            self.root.after(0, lambda n=nid: self._draw_all())

            mod = mod_cls()
            
            # Pass stop-check callback to module for mid-execution interruption
            mod._stop_check = lambda: self._check_stop_request()

            # Set all input parameters
            for pname, pinfo in node.data["inputs"].items():
                is_connected = False
                for conn in self.connections:
                    if conn.to_node_id == nid and conn.to_port == pname:
                        src_results = results.get(conn.from_node_id, {})
                        # Look up the value using the SOURCE port name (conn.from_port)
                        # from the source module's results, not the destination port name
                        if conn.from_port in src_results:
                            mod.set_param(pname, src_results[conn.from_port])
                            print(f"  [Node {node.name}] Input '{pname}': connected from {self.nodes[conn.from_node_id].name}['{conn.from_port}']")
                            is_connected = True
                            break
                if not is_connected:
                    value = node.params.get(pname, pinfo["default"])
                    mod.set_param(pname, value)
                    if value == "" or value is None:
                        print(f"  [Node {node.name}] WARNING: Input '{pname}' is empty")
                    else:
                        print(f"  [Node {node.name}] Input '{pname}': {value}")

            # Check for stop request before each node
            if self._check_stop_request():
                print("\n[Info] Pipeline execution stopped by user.")
                self.root.after(0, lambda: self.lbl_status.config(text="Stopped"))
                return

            try:
                print(f"\nExecuting: {node.name}...")
                outputs = mod.execute()
                results[nid] = outputs
                print(f"  Result: {outputs}")

                # Automatically clear the output folder of the upstream
                # module(s) that fed this node (intermediate-result cleanup).
                # Use the UPSTREAM node's resolved runtime inputs (values it
                # actually received during this run), since connected params
                # such as folder_path are empty in the saved node params.
                upstream_ids = self._get_upstream_module_node_ids(nid)
                for uid in upstream_ids:
                    up_node = self.nodes.get(uid)
                    up_name = up_node.name if up_node else str(uid)
                    print(f"[Clear] Clearing output folder of upstream "
                          f"module '{up_name}' (consumed by '{node.name}')")
                    runtime_inputs = {}
                    # Use the folder the upstream module ACTUALLY produced in
                    # this run (stored under its "output_folder" result key).
                    # Passing it as an explicit output_dir avoids the sibling-
                    # path misresolution that happens when folder_path is
                    # overridden with the module's own output folder.
                    up_results = results.get(uid, {})
                    out_val = up_results.get("output_folder", "")
                    if out_val:
                        runtime_inputs["output_folder"] = out_val
                    elif up_node is not None:
                        for conn in self.connections:
                            if (conn.to_node_id == uid
                                    and conn.from_port == "output_folder"):
                                src_results = results.get(conn.from_node_id, {})
                                val = src_results.get("output_folder", "")
                                if val:
                                    runtime_inputs["folder_path"] = val
                    self._clear_module_output_folder(uid, runtime_inputs)

                # Update Display node's text area if this is a Display module
                if node.module_key == "Display":
                    display_value = outputs.get("value", "")
                    if display_value is None:
                        display_value = ""
                    node.display_text = str(display_value)

                # Mark progress complete
                completed_count += 1
                self.root.after(0, lambda n=nid, c=completed_count, t=total_nodes:
                    self._set_executing(n, 1.0))
                self.root.after(0, lambda c=completed_count, t=total_nodes:
                    self._update_progress_bar(c, t))
                self.root.after(0, lambda name=node.name:
                    self.lbl_status.config(text=f"Done: {name}"))

            except Exception as e:
                error_msg = f"ERROR in {node.name}: {e}"
                print(f"  {error_msg}")
                print(f"\n[Error] Execution Error: {error_msg}")
                self.root.after(0, lambda: self.lbl_status.config(text="Ready"))
                return

        # Final cleanup: clear the output folders of any processing module
        # whose results were NOT consumed by a downstream node during this
        # run (e.g. a terminal module feeding only a Display, or the last
        # module in the chain).  During execution each node already cleared
        # the folders of ITS upstream predecessors; this pass catches the
        # remaining ones so no intermediate output folder is left behind
        # after the workflow finishes.
        consumed_ids = set()
        for conn in self.connections:
            src = self.nodes.get(conn.from_node_id)
            if (src is not None
                    and src.module_key in MODULE_PROCESSING_GROUP
                    and conn.from_port == "output_folder"):
                consumed_ids.add(conn.from_node_id)
        for nid, outputs in results.items():
            node = self.nodes[nid]
            if node.module_key not in MODULE_PROCESSING_GROUP:
                continue
            if nid in consumed_ids:
                continue
            up_name = node.name
            print(f"[Clear] Clearing output folder of module '{up_name}' "
                  f"(no downstream consumer in this run)")
            runtime_inputs = {}
            out_val = outputs.get("output_folder", "")
            if out_val:
                # Pass the folder this module actually produced in this run
                # as an explicit output_dir (see _clear_module_output_folder).
                runtime_inputs["output_folder"] = out_val
            self._clear_module_output_folder(nid, runtime_inputs)

        # Summary of results
        total_extracted = 0
        total_converted = 0
        total_trimmed = 0
        total_pages = 0
        total_renamed = 0
        display_values = []

        # Track which processing modules were actually executed (not just their counts)
        executed_modules = set()

        for nid, outputs in results.items():
            node = self.nodes[nid]
            # Track any non-FolderInput, non-Display module that was executed
            if node.module_key != "FolderInput" and node.module_key != "Display":
                executed_modules.add(node.module_key)
            if "extracted_count" in outputs:
                total_extracted += outputs["extracted_count"]
                print(f"\n[Summary] {node.name}: extracted {outputs['extracted_count']} pages")
            if "converted_count" in outputs:
                total_converted += outputs["converted_count"]
                print(f"[Summary] {node.name}: converted {outputs['converted_count']} files")
            if "trimmed_count" in outputs:
                total_trimmed += outputs["trimmed_count"]
                print(f"[Summary] {node.name}: trimmed {outputs['trimmed_count']} images")
            if "renamed_count" in outputs:
                total_renamed += outputs["renamed_count"]
                print(f"[Summary] {node.name}: renamed {outputs['renamed_count']} files")
            if "page_count" in outputs:
                total_pages += outputs["page_count"]
                print(f"[Summary] {node.name}: generated {outputs['page_count']} pages")
            # Track Display nodes that were executed
            if node.module_key == "Display":
                display_values.append(node.name)

        print("\n" + "=" * 50)
        print("Workflow execution complete!")
        print("=" * 50)

        summary_parts = []
        if total_extracted > 0:
            summary_parts.append(f"Extracted {total_extracted} pages from PDFs")
        if total_converted > 0:
            summary_parts.append(f"Converted {total_converted} files")
        if total_trimmed > 0:
            summary_parts.append(f"Trimmed {total_trimmed} images")
        if total_renamed > 0:
            summary_parts.append(f"Renamed {total_renamed} files")
        if total_pages > 0:
            summary_parts.append(f"Generated PDF with {total_pages} pages")

        # Determine how to report success
        if display_values and not summary_parts:
            # Workflow has Display nodes but no traditional outputs - still successful
            print("\n[Complete] Workflow executed successfully!")
            for name in display_values:
                print(f"  - Display node '{name}' received value")
        elif not summary_parts and not executed_modules:
            # No outputs at all AND no processing modules ran - warn the user
            print("\n[Warning] No Results: Workflow executed but no output was generated.")
            print("Possible reasons:")
            print("  - Check that Folder Input nodes have valid paths set")
            print("  - Ensure source files exist in the specified folders")
            print("  - Check the console for error messages")
        elif not summary_parts:
            # Processing modules ran but produced zero-count outputs - still success
            print("\n[Complete] Workflow executed successfully!")
            for mod_name in sorted(executed_modules):
                print(f"  - {mod_name} module executed (no files to process)")
        else:
            # Traditional outputs present
            print("\n[Complete] Workflow executed successfully!")
            for part in summary_parts:
                print(f"  - {part}")

    # -----------------------------------------------------------------------
    #  Entry Point
    # -----------------------------------------------------------------------

    def run(self):
        self._draw_all()
        self.root.mainloop()


# ---------------------------------------------------------------------------
#  Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    root = tk.Tk()
    app = WorkflowApp(root)
    app.run()
