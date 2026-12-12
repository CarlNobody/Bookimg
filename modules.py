# -*- coding: utf-8 -*-
"""
Modular image-to-PDF book processing pipeline.
Each class represents an independent processing module that can be
composed into a visual node-based workflow.
"""

import os
import re
import shutil
import statistics
from PIL import Image, ImageOps
from reportlab.pdfgen import canvas as pdf_canvas
from reportlab.lib.pagesizes import letter, A0, A1, A2, A3, A4
from reportlab.lib.units import inch
import pypdf  # Pure Python PDF library for extracting embedded images


# ---------------------------------------------------------------------------
#  Base class
# ---------------------------------------------------------------------------

class Module:
    """Base class for all processing modules."""

    name = "Base"
    description = ""

    # Define the interface – each module declares its ports.
    inputs = {}   # {port_name: {"type": ..., "default": ...}}
    outputs = {}  # {port_name: {"type": ...}}

    def __init__(self):
        self._params = {k: v.get("default") for k, v in self.inputs.items()}
        self._results = {}
        # Stop-check callback — set by the app before execute() to allow
        # mid-execution interruption.  Signature: callable() -> bool
        self._stop_check = None

    def set_param(self, key, value):
        """Set an input parameter."""
        if key in self._params:
            self._params[key] = value

    def get_param(self, key):
        return self._params.get(key)

    def execute(self):
        """Override in subclass.  Return a dict matching *outputs* keys."""
        raise NotImplementedError

    def _check_stop(self):
        """Thread-safe check for stop request.
        
        Returns True if the user requested a stop, False otherwise.
        Subclasses should call this periodically inside long loops.
        """
        if self._stop_check is not None:
            return self._stop_check()
        return False

    @staticmethod
    def _as_bool(value):
        """Coerce *value* to a bool, tolerating strings coming from the UI.

        ``bool("False")`` would be ``True`` in Python, so plain truthiness is
        not safe for parameters edited as text.  Recognised falsey strings:
        '', 'false', '0', 'no', 'off', 'none'.
        """
        if isinstance(value, str):
            return value.strip().lower() not in ("", "false", "0", "no", "off", "none")
        return bool(value)

    @staticmethod
    def _as_float(value, default=0.0):
        """Coerce *value* to float, falling back to *default* on failure."""
        try:
            return float(value)
        except (TypeError, ValueError):
            return default


# ---------------------------------------------------------------------------
#  Base class for modules that produce output in a sub-folder
# ---------------------------------------------------------------------------
class PathOutputModule(Module):
    """Base class for processing modules that write results to an output folder.

    Provides:
      - One input port ``folder_path`` — the source directory path.
      - One visible editable textbox (bound to ``output_folder_name``) that
        automatically sanitises any user-typed string into a legal folder name
        (alphanumeric + underscores only).
      - One output port ``output_folder`` — the full resolved path, computed as
        ``folder_path`` joined with the sanitized textbox value.

    Subclasses inherit these two ports and override ``execute()`` to perform
    their specific processing, writing results into ``output_folder``.
    """

    # Exactly one input port and one output port — subclasses add nothing
    inputs = {
        "folder_path": {"type": "path", "default": ""},
        "output_folder_name": {"type": "str", "default": ""},
    }

    outputs = {
        "output_folder": {"type": "path"},
    }

    @staticmethod
    def _sanitize_folder_name(text: str) -> str:
        """Return *text* with every non-alphanumeric character replaced by '_'."""
        if not text or not text.strip():
            return ""
        return "".join(ch if ch.isalnum() else "_" for ch in text)

    @staticmethod
    def _normalize_path(path: str) -> str:
        """Normalize a file/folder path to use consistent OS-specific separators.

        Fixes mixed forward/backward slashes (e.g., 'D:/foo\\bar' -> 'D:\\foo\\bar').
        """
        if not path:
            return ""
        return os.path.normpath(path)

    @staticmethod
    def _resolve_output_dir(folder: str, output_name: str) -> str:
        """Return the sanitized *output_name* as a sibling folder of *folder*.

        If *folder_path* points to ``C:\\Parent\\Child\\sanitized``, the output
        will be ``C:\\Parent\\Child\\<sanitized_name>`` — i.e. a **sibling** of
        the input folder, sharing the same parent directory.

        If *output_name* is empty (or only whitespace) the source *folder*
        itself is returned unchanged.

        All paths are normalized to use consistent separators.
        """
        # Normalize the input folder path first (fixes mixed / and \ separators)
        folder = os.path.normpath(folder)

        clean = PathOutputModule._sanitize_folder_name(output_name)
        if not clean:
            return folder
        parent = os.path.dirname(folder)
        if not parent:
            # Fallback: if no parent could be determined, nest inside the folder
            return os.path.join(folder, clean)
        return os.path.normpath(os.path.join(parent, clean))

    @staticmethod
    def _clear_output_dir(output_dir, src_folder=None):
        """Remove ALL content inside *output_dir* before a fresh run.

        Safety guard: if the resolved output folder is the same path as the
        source folder (which happens when the output name is empty), clearing
        is skipped so input data is never deleted.
        """
        if not output_dir or not os.path.isdir(output_dir):
            return
        if src_folder:
            norm_out = os.path.normcase(os.path.normpath(output_dir))
            norm_src = os.path.normcase(os.path.normpath(src_folder))
            if norm_out == norm_src:
                print(f"[Clear] Skipped clearing '{output_dir}' "
                      f"(same path as source folder)")
                return
        removed = 0
        for entry in os.listdir(output_dir):
            path = os.path.join(output_dir, entry)
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
                removed += 1
            except Exception as e:
                print(f"[Clear] Failed to remove '{path}': {e}")
        if removed:
            print(f"[Clear] Emptied output folder '{output_dir}' "
                  f"({removed} item(s) removed)")

    def clear_output_folder(self, output_dir=None):
        """Remove all content inside this module's current output folder.

        Called by the app after a *downstream* module has finished executing,
        so intermediate results of this module can be cleaned up while the
        final output is preserved.

        If *output_dir* is given (the folder actually produced during the
        last execution), it is cleared directly — this avoids re-deriving a
        sibling path from ``folder_path`` / ``output_folder_name``, which is
        wrong when ``folder_path`` was overridden with the module's own
        output folder via a connection.  Otherwise the output directory is
        resolved from the module's current parameters; does nothing if no
        valid folder path is set.
        """
        if output_dir:
            self._clear_output_dir(self._normalize_path(output_dir))
            return
        folder = self._normalize_path(self._params.get("folder_path", "") or "")
        if not folder:
            return
        output_name = self._params.get("output_folder_name", "") or ""
        output_dir = self._resolve_output_dir(folder, output_name)
        self._clear_output_dir(output_dir, folder)


# ---------------------------------------------------------------------------
#  Module: Folder Input (user selects folder via dialog)
# ---------------------------------------------------------------------------

class FolderInput(Module):
    name = "Folder Input"
    description = "Accept a folder path from the user via file dialog."
    inputs = {
        "folder_path": {"type": "path", "default": ""},
    }
    outputs = {
        "folder_path": {"type": "path"},
    }

    def execute(self):
        folder = self._params["folder_path"]
        if os.path.isdir(folder):
            return {"folder_path": folder}
        return {"folder_path": ""}


# ---------------------------------------------------------------------------
#  Module: Load Images from Folder
# ---------------------------------------------------------------------------

class LoadImages(Module):
    name = "Load Images"
    description = "Load all image files from a directory."
    inputs = {
        "folder_path": {"type": "path", "default": ""},
        "extensions": {"type": "str", "default": "jpg, jpeg, png"},
    }
    outputs = {
        "image_files": {"type": "list"},
        "folder_name": {"type": "str"},
    }

    def execute(self):
        folder = self._params["folder_path"]
        exts_raw = self._params["extensions"]
        if isinstance(exts_raw, str):
            exts = [e.strip().lower() for e in exts_raw.split(",") if e.strip()]
        else:
            exts = [str(e).strip().lower() for e in exts_raw]
        if not os.path.isdir(folder):
            return {"image_files": [], "folder_name": ""}
        files = []
        for fn in sorted(os.listdir(folder)):
            fp = os.path.join(folder, fn)
            if not os.path.isfile(fp):
                continue
            ext = os.path.splitext(fn)[1].lower().lstrip(".")
            if ext in exts:
                files.append(fp)
        return {"image_files": files, "folder_name": os.path.basename(folder)}


# ---------------------------------------------------------------------------
#  Module: Convert PNG to JPG
# ---------------------------------------------------------------------------

class ConvertPng2Jpg(PathOutputModule):
    name = "PNG to JPG"
    description = "Convert all .png files in a folder to .jpg, then delete originals."
    inputs = {
        "folder_path": {"type": "path", "default": ""},
        "output_folder_name": {"type": "str", "default": "png2jpg"},
        "quality": {"type": "float", "default": 90.0},
    }
    outputs = {
        "output_folder": {"type": "path"},
        "converted_count": {"type": "int"},
    }

    def execute(self):
        folder = self._normalize_path(self._params["folder_path"])
        quality = int(self._params["quality"])
        output_name = self._params.get("output_folder_name", "") or "png2jpg"
        output_dir = self._resolve_output_dir(folder, output_name)
        os.makedirs(output_dir, exist_ok=True)
        self._clear_output_dir(output_dir, folder)

        count = 0
        png_files = sorted([fn for fn in os.listdir(folder) if fn.lower().endswith(".png")])
        
        for i, fn in enumerate(png_files):
            # Check for stop request periodically during the loop
            if i > 0 and i % 10 == 0:
                if self._check_stop():
                    print("[PNG->JPG] Stopped by user after processing "
                          f"{count}/{len(png_files)} files")
                    return {"output_folder": output_dir, "converted_count": count}
            
            src = os.path.join(folder, fn)
            dst = os.path.join(output_dir, os.path.splitext(fn)[0] + ".jpg")
            try:
                img = Image.open(src).convert("RGB")
                img.save(dst, quality=quality)
                if os.path.exists(dst):
                    os.remove(src)
                    count += 1
            except Exception as e:
                print(f"[PNG->JPG] Error on {fn}: {e}")
        return {"output_folder": output_dir, "converted_count": count}


# ---------------------------------------------------------------------------
#  Module: Trim Images
# ---------------------------------------------------------------------------

class TrimImages(PathOutputModule):
    name = "Trim Borders"
    description = "Trim uniform border from each JPG image."
    inputs = {
        "folder_path": {"type": "path", "default": ""},
        "output_folder_name": {"type": "str", "default": "trimmed"},
        "quality": {"type": "int", "default": 90},
        "max_trim_percent": {"type": "float", "default": 5.0},
    }
    outputs = {
        "output_folder": {"type": "path"},
        "trimmed_count": {"type": "int"},
    }

    @staticmethod
    def _trim(im, max_trim_percent=5.0):
        """Trim the uniform border of *im*.

        The amount removed from each side is capped at *max_trim_percent* of
        that dimension.  Without this cap an unevenly-scanned page can be
        cropped so aggressively that its aspect ratio changes drastically,
        which in turn makes downstream modules (e.g. SplitImages) misjudge
        whether the page is a two-page spread and cut single pages in half.
        """
        from PIL import ImageChops
        bg = Image.new(im.mode, im.size, im.getpixel((0, 0)))
        diff = ImageChops.difference(im, bg)
        diff = ImageChops.add(diff, diff, 2.0, -100)
        bbox = diff.getbbox()
        if not bbox:
            return im

        w, h = im.size
        cap_x = int(w * max_trim_percent / 100.0)
        cap_y = int(h * max_trim_percent / 100.0)

        left, top, right, bottom = bbox
        # Limit how much can be removed from each side.
        removed_left = min(left, cap_x)
        removed_top = min(top, cap_y)
        removed_right = min(w - right, cap_x)
        removed_bottom = min(h - bottom, cap_y)

        new_box = (removed_left, removed_top, w - removed_right, h - removed_bottom)
        return im.crop(new_box)

    def execute(self):
        folder = self._normalize_path(self._params["folder_path"])
        quality = self._params["quality"]
        output_name = self._params.get("output_folder_name", "") or "trimmed"
        output_dir = self._resolve_output_dir(folder, output_name)
        os.makedirs(output_dir, exist_ok=True)
        self._clear_output_dir(output_dir, folder)

        count = 0
        # Recursively search for .jpg files in subdirectories (PdfToJpg creates per-book subdirs)
        found_files = []
        for root, dirs, files in os.walk(folder):
            for fn in files:
                if not fn.lower().endswith(".jpg"):
                    continue
                fp = os.path.join(root, fn)
                rel_path = os.path.relpath(root, folder)
                found_files.append((fp, rel_path))

        for i, (fp, rel_path) in enumerate(found_files):
            # Check for stop request periodically during the loop
            if i > 0 and i % 10 == 0:
                if self._check_stop():
                    print(f"[Trim] Stopped by user after trimming "
                          f"{count}/{len(found_files)} images")
                    return {"output_folder": output_dir, "trimmed_count": count}

            try:
                img = Image.open(fp)
                max_trim = self._as_float(self._params.get("max_trim_percent", 5.0), 5.0)
                trimmed = self._trim(img, max_trim)
                # Preserve subdirectory structure to avoid name collisions
                if rel_path != ".":
                    dst_dir = os.path.join(output_dir, rel_path)
                    os.makedirs(dst_dir, exist_ok=True)
                    dst = os.path.join(dst_dir, os.path.basename(fp))
                else:
                    dst = os.path.join(output_dir, os.path.basename(fp))
                trimmed.save(dst, quality=quality)
                count += 1
            except Exception as e:
                print(f"[Trim] Error on {os.path.basename(fp)}: {e}")
        return {"output_folder": output_dir, "trimmed_count": count}


# ---------------------------------------------------------------------------
#  Module: Split Wide Images
# ---------------------------------------------------------------------------

class SplitImages(PathOutputModule):
    name = "Split Images"
    description = "Split wide two-page spreads (w > h × ratio AND a central gutter) into left/right halves."
    inputs = {
        "folder_path": {"type": "path", "default": ""},
        "output_folder_name": {"type": "str", "default": "split"},
        "aspect_ratio": {"type": "float", "default": 1.275},
        "require_gutter": {"type": "bool", "default": True},
    }
    outputs = {
        "output_folder": {"type": "path"},
        "max_width": {"type": "int"},
        "max_height": {"type": "int"},
        "book_name": {"type": "str"},
    }

    @staticmethod
    def _has_central_gutter(im, min_band_fraction=0.03):
        """Return True if *im* shows a vertical blank band near its centre.

        A genuine two-page spread has a gutter (the book's binding) that runs
        down the middle of the scan and appears as a column band with almost
        no ink.  A single page — even one whose aspect ratio drifted over the
        split threshold after border trimming — does not have such a band.
        Requiring this band prevents single pages from being cut in half.

        *min_band_fraction*: the blank band must span at least this fraction
        of the image width to count as a gutter.
        """
        try:
            g = im.convert("L")
        except Exception:
            return False
        w, h = g.size
        if w < 20 or h < 20:
            return False
        small = g.resize((min(w, 240), min(h, 240)))
        sw, sh = small.size
        px = small.load()

        # Ink density per column (fraction of dark pixels in the column).
        col_ink = [0.0] * sw
        step = max(1, sh // 120)
        rows_sampled = range(0, sh, step)
        for x in range(sw):
            cnt = 0
            for y in rows_sampled:
                if px[x, y] < 235:
                    cnt += 1
            col_ink[x] = cnt / float(len(rows_sampled))

        # Search the middle 40% of the width for the longest run of
        # near-blank columns.
        lo = int(sw * 0.30)
        hi = int(sw * 0.70)
        blank_thresh = 0.01  # <1% ink in a column counts as blank
        best_run = 0
        cur = 0
        for x in range(lo, hi):
            if col_ink[x] < blank_thresh:
                cur += 1
                if cur > best_run:
                    best_run = cur
            else:
                cur = 0
        return best_run >= sw * min_band_fraction

    def execute(self):
        src = self._normalize_path(self._params["folder_path"])
        output_name = self._params.get("output_folder_name", "") or "split"
        dst = self._resolve_output_dir(src, output_name)
        ratio = self._as_float(self._params["aspect_ratio"], 1.275)
        require_gutter = self._as_bool(self._params.get("require_gutter", True))

        if not os.path.isdir(src):
            return {"output_folder": dst, "max_width": 0, "max_height": 0, "book_name": ""}

        os.makedirs(dst, exist_ok=True)
        self._clear_output_dir(dst, src)

        # Collect all valid image files recursively with relative paths
        valid_exts = {"jpg", "jpeg", "png"}
        image_files = []
        for root, dirs, files in os.walk(src):
            for fn in files:
                ext = os.path.splitext(fn)[1].lower().lstrip(".")
                if ext in valid_exts:
                    fp = os.path.join(root, fn)
                    rel_path = os.path.relpath(root, src)
                    image_files.append((fp, rel_path))

        max_w, max_h = 0, 0
        name_counter = 0
        last_prefix = ""

        for i, (fp, rel_path) in enumerate(
            sorted(image_files, key=lambda x: os.path.join(x[1], x[0].split(os.sep)[-1]))
        ):
            # Check for stop request periodically during the loop
            if i > 0 and i % 10 == 0:
                if self._check_stop():
                    print(f"[Split] Stopped by user after processing "
                          f"{i}/{len(image_files)} images")
                    return {"output_folder": dst, "max_width": max_w, 
                            "max_height": max_h, "book_name": ""}

            fn = os.path.basename(fp)
            ext = os.path.splitext(fn)[1].lower()
            base_ext = ext.lstrip(".")

            pil_img = Image.open(fp)
            if pil_img.mode not in ("RGB", "L"):
                try:
                    pil_img = pil_img.convert("RGB")
                except Exception:
                    continue
            w, h = pil_img.size

            fname_no_ext = os.path.splitext(fn)[0]
            prefix = fname_no_ext.split("-")[0]

            # Preserve subdirectory structure in output to avoid filename collisions
            if rel_path != ".":
                out_dir = os.path.join(dst, rel_path)
                os.makedirs(out_dir, exist_ok=True)
            else:
                out_dir = dst

            # Only split when the image is wide AND actually looks like a
            # two-page spread (a central gutter/blank band is present).  A
            # single page whose aspect ratio drifted over the threshold after
            # border trimming has no gutter and must be kept intact.
            should_split = w > h * ratio
            if should_split and require_gutter:
                should_split = self._has_central_gutter(pil_img)
            if should_split:
                left = pil_img.crop((0, 0, w // 2, h))
                right = pil_img.crop((w // 2, 0, w, h))
                left.save(os.path.join(out_dir, f"{fname_no_ext}_left{ext}"))
                right.save(os.path.join(out_dir, f"{fname_no_ext}_right{ext}"))
                os.remove(fp)
                max_w = max(max_w, w // 2)
                name_counter += 1
            else:
                dst_name = os.path.join(out_dir, fn)
                pil_img.save(dst_name)
                max_w = max(max_w, w)

            max_h = max(max_h, h)

            if prefix == last_prefix:
                pass
            last_prefix = prefix

        book_name = dst.split(os.sep)[-1] if name_counter > 0 else "unnamed"
        return {"output_folder": dst, "max_width": max_w, "max_height": max_h, 
                "book_name": book_name}


# ---------------------------------------------------------------------------
#  Module: PDF to JPG (Extract pages from PDF files)
# ---------------------------------------------------------------------------

class PdfToJpg(PathOutputModule):
    name = "PDF to JPG"
    description = "Extract pages from PDF files as JPG images, one folder per PDF."
    inputs = {
        "folder_path": {"type": "path", "default": ""},
        "output_folder_name": {"type": "str", "default": "pdf2jpg"},
        "quality": {"type": "int", "default": 90},
    }
    outputs = {
        "output_folder": {"type": "path"},
        "extracted_count": {"type": "int"},
    }

    def execute(self):
        folder = self._normalize_path(self._params["folder_path"])
        quality = int(self._params["quality"])

        if not os.path.isdir(folder):
            return {"output_folder": "", "extracted_count": 0}

        output_name = self._params.get("output_folder_name", "") or "pdf2jpg"
        top_level_dir = self._resolve_output_dir(folder, output_name)
        if os.path.isdir(top_level_dir):
            self._clear_output_dir(top_level_dir, folder)

        pdf_files = [f for f in os.listdir(folder)
                     if f.lower().endswith(".pdf") and os.path.isfile(os.path.join(folder, f))]

        if not pdf_files:
            return {"output_folder": "", "extracted_count": 0}

        total_extracted = 0

        for i, pdf_file in enumerate(sorted(pdf_files)):
            # Check for stop request periodically during the loop
            if i > 0 and i % 5 == 0:
                if self._check_stop():
                    print(f"[PDF->JPG] Stopped by user after processing "
                          f"{i}/{len(pdf_files)} PDFs ({total_extracted} pages)")
                    return {"output_folder": top_level_dir, 
                            "extracted_count": total_extracted}

            pdf_path = os.path.join(folder, pdf_file)
            base_name = os.path.splitext(pdf_file)[0]

            output_dir = os.path.join(top_level_dir, base_name)

            # Remove existing extract folder (if any) to avoid duplicate files
            if os.path.exists(output_dir):
                shutil.rmtree(output_dir)
                print(f"[PDF->JPG] Removed existing folder: {output_dir}")

            os.makedirs(output_dir)

            try:
                extracted = self._extract_pdf_pages(pdf_path, output_dir, quality)
                total_extracted += extracted
                print(f"[PDF->JPG] Extracted {extracted} pages from {pdf_file}")
            except Exception as e:
                print(f"[PDF->JPG] Error processing {pdf_file}: {e}")

        return {"output_folder": top_level_dir, "extracted_count": total_extracted}

    def _extract_pdf_pages(self, pdf_path, output_dir, quality=90):
        """Extract pages from a PDF file as JPG images using pypdf.
        
        Extracts embedded images directly from PDFs instead of rendering pages,
        which is much faster and doesn't require the heavy pymupdf library.

        Page /Rotate values (including inherited ones) are baked into the
        extracted images so the visual orientation is preserved downstream.
        """
        reader = pypdf.PdfReader(pdf_path)
        page_count = len(reader.pages)
        extracted_count = 0

        for page_num in range(page_count):
            # Check for stop request periodically during page extraction
            if page_num > 0 and page_num % 20 == 0:
                if self._check_stop():
                    print(f"[PDF->JPG] Stopped by user after extracting "
                          f"{extracted_count}/{page_count} pages from "
                          f"{os.path.basename(pdf_path)}")
                    return extracted_count

            try:
                page = reader.pages[page_num]
                
                # Capture the /Rotate value for this page so the extracted
                # image can be baked in its correct visual orientation.
                rotate = self._get_page_rotate(page)

                # Extract embedded images from the page
                if page.images:
                    for img_key in page.images.keys():
                        img = page.images[img_key]

                        # Determine file extension from image name
                        img_name = img.name
                        if '.' in img_name:
                            ext = img_name.split('.')[-1].lower()
                        else:
                            ext = 'jpg'

                        img_filename = f"page_{page_num + 1:03d}.{ext}"
                        img_path = os.path.join(output_dir, img_filename)

                        # Write the embedded image data directly. If the
                        # page carries a 90/270-degree /Rotate value, the
                        # raw image stream does NOT include that rotation,
                        # so apply it here to keep the extracted image in
                        # its correct visual orientation.
                        if rotate in (90, 270):
                            self._write_rotated_image(img.data, img_path, rotate)
                        else:
                            with open(img_path, 'wb') as f:
                                f.write(img.data)

                        extracted_count += 1
                else:
                    # No embedded images on this page - skip silently
                    pass

            except Exception as e:
                print(f"[PDF->JPG] Error extracting page {page_num + 1}: {e}")

        return extracted_count

    @staticmethod
    def _get_page_rotate(page):
        """Return the effective visual rotation (degrees, clockwise) of a page.

        Considers both the /Rotate entry on the page itself and any inherited
        /Rotate in the page-tree ``/Pages`` node — pypdf does NOT apply tree
        inheritance automatically, so ignoring it would leave rotated pages
        with the wrong orientation in the generated PDF.
        """
        rotate = 0
        try:
            node = page
            # Walk up the page tree (at most a reasonable depth) collecting
            # inherited /Rotate values.
            for _ in range(10):
                if node is None:
                    break
                try:
                    val = int(node.get("/Rotate", 0) or 0) % 360
                except (TypeError, ValueError, AttributeError):
                    val = 0
                rotate += val
                node = node.get("/Parent", None)
        except Exception:
            return 0
        return rotate % 360

    def _write_rotated_image(self, data, img_path, rotate):
        """Write embedded image bytes to *img_path*, rotated by *rotate* degrees.

        Used when a PDF page carries a /Rotate value (90/270): the raw image
        stream does not include the page rotation, so it must be baked into
        the extracted file to preserve the correct visual orientation.
        Falls back to writing the raw bytes if decoding fails.
        """
        try:
            from io import BytesIO
            with Image.open(BytesIO(data)) as img:
                # PIL's rotate() takes a counter-clockwise angle; PDF /Rotate
                # is clockwise, so negate it.
                pil_angle = -rotate
                out = img.rotate(pil_angle, expand=True)
                ext = os.path.splitext(img_path)[1].lower()
                if ext in (".jpg", ".jpeg") and out.mode != "RGB":
                    out = out.convert("RGB")
                out.save(img_path)
        except Exception as e:
            print(f"[PDF->JPG] Rotation bake failed, writing raw data: {e}")
            with open(img_path, 'wb') as f:
                f.write(data)


# ---------------------------------------------------------------------------
#  Helper: remove bracketed segments
# ---------------------------------------------------------------------------

def _remove_bracketed(text: str, open_char: str, close_char: str) -> str:
    """Remove every segment from *open_char* through its matching *close_char*.

    Handles nesting — e.g. ``[a [b] c]`` is fully removed.
    """
    result = []
    i = 0
    while i < len(text):
        if text[i] == open_char:
            depth = 1
            j = i + 1
            while j < len(text) and depth > 0:
                if text[j] == open_char:
                    depth += 1
                elif text[j] == close_char:
                    depth -= 1
                j += 1
            # j is one-past the closing bracket
            i = j
        else:
            result.append(text[i])
            i += 1
    return "".join(result)


# ---------------------------------------------------------------------------
#  Module: Sanitize Filename
# ---------------------------------------------------------------------------

class SanitizeFilename(PathOutputModule):
    name = "Sanitize Filename"
    description = (
        "Sanitize filenames by removing segments enclosed in '{}', '()', '[]', "
        "stripping 'libgen.li' and any duplicate spaces."
    )
    inputs = {
        "folder_path": {"type": "path", "default": ""},
        "output_folder_name": {"type": "str", "default": "sanitized"},
    }
    outputs = {
        "output_folder": {"type": "path"},
        "renamed_count": {"type": "int"},
    }

    @staticmethod
    def _sanitize_name(name: str) -> str:
        """Sanitize a single filename stem (without extension).

        Processing pipeline:
          1. Remove content inside [], (), {}  (iteratively until stable).
          2. Remove the literal string 'libgen.li' (case-insensitive).
          3. Replace any remaining non-alphanumeric / non-space chars with a space.
          4. Collapse multiple spaces into one and strip leading/trailing whitespace.
        """
        # Step 1 – bracket removal (iteratively in case removing one pair exposes another)
        prev = None
        current = name
        while prev != current:
            prev = current
            current = _remove_bracketed(current, "[", "]")
            current = _remove_bracketed(current, "(", ")")
            current = _remove_bracketed(current, "{", "}")

        # Step 2 – remove libgen.li
        current = re.sub(r"libgen\.li", "", current, flags=re.IGNORECASE)

        # Step 3 – replace non-alphanumeric / non-space with space
        current = re.sub(r"[^a-zA-Z0-9 ]", " ", current)

        # Step 4 – collapse spaces & strip
        current = re.sub(r"\s+", " ", current).strip()

        return current if current else "unnamed"

    def execute(self):
        folder = self._normalize_path(self._params["folder_path"])
        output_name = self._params.get("output_folder_name", "") or "sanitized"
        output_dir = self._resolve_output_dir(folder, output_name)

        if not os.path.isdir(folder):
            return {"output_folder": "", "renamed_count": 0}

        # Create the output folder if it doesn't exist, then empty any
        # leftover content from previous runs.
        os.makedirs(output_dir, exist_ok=True)
        self._clear_output_dir(output_dir, folder)

        copied_count = 0
        pdf_files = sorted([fn for fn in os.listdir(folder) 
                           if fn.lower().endswith(".pdf") and 
                           os.path.isfile(os.path.join(folder, fn))])

        for i, fn in enumerate(pdf_files):
            # Check for stop request periodically during the loop
            if i > 0 and i % 10 == 0:
                if self._check_stop():
                    print(f"[Sanitize] Stopped by user after processing "
                          f"{i}/{len(pdf_files)} files")
                    return {"output_folder": output_dir, 
                            "renamed_count": copied_count}

            src = os.path.join(folder, fn)
            if not os.path.isfile(src):
                continue

            # Split name and extension so the extension is never touched
            name, ext = os.path.splitext(fn)
            sanitized = self._sanitize_name(name) + ext

            # Copy (not move/rename) the file to the output directory
            dst = os.path.join(output_dir, sanitized)
            try:
                shutil.copy2(src, dst)
                print(f"[Sanitize] Copied '{fn}' -> '{sanitized}'")
                copied_count += 1
            except Exception as e:
                print(f"[Sanitize] Error copying '{fn}': {e}")

        return {"output_folder": output_dir, "renamed_count": copied_count}


# ---------------------------------------------------------------------------
#  Module: Generate PDF
# ---------------------------------------------------------------------------

class GeneratePDF(PathOutputModule):
    name = "Generate PDF"
    description = "Convert images in a folder to a single PDF book with uniform page size."
    inputs = {
        "folder_path": {"type": "path", "default": ""},
        "output_folder_name": {"type": "str", "default": "pdf_book"},
    }
    outputs = {
        "output_folder": {"type": "path"},
        "page_count": {"type": "int"},
    }

    @staticmethod
    def _detect_book_orientation(image_files):
        """Determine the dominant orientation of a book's pages.

        Returns ("landscape", count) or ("portrait", count). The majority
        wins; ties are resolved in favour of landscape (typical for scanned
        two-page spreads that get split later).
        """
        land = 0
        port = 0
        for image_path in image_files:
            try:
                with Image.open(image_path) as img:
                    iw, ih = img.size
            except Exception:
                continue
            if iw > ih:
                land += 1
            elif ih > iw:
                port += 1
        return ("landscape", land) if land >= port else ("portrait", port)

    @staticmethod
    def _calculate_page_size(image_files, orientation):
        """Calculate ONE uniform page size for the whole book.

        Uses the median width/height of the images matching the book's
        dominant orientation (median is robust against a few outliers such as
        accidentally-split pages). All pages of the generated PDF share this
        size — every image is fitted onto it while preserving its aspect
        ratio, so the final book has identical page dimensions throughout.
        """
        widths = []
        heights = []
        for image_path in image_files:
            try:
                with Image.open(image_path) as img:
                    iw, ih = img.size
            except Exception:
                continue
            if orientation == "landscape":
                if iw >= ih:
                    widths.append(iw)
                    heights.append(ih)
            else:
                if ih >= iw:
                    widths.append(iw)
                    heights.append(ih)

        # Fallbacks in case no image matched the dominant orientation
        if not widths:
            for image_path in image_files:
                try:
                    with Image.open(image_path) as img:
                        widths.append(img.size[0])
                        heights.append(img.size[1])
                except Exception:
                    continue

        if not widths:
            # Default A4 size in points (at 72 DPI), oriented correctly
            return (842, 595) if orientation == "landscape" else (595, 842)

        med_w = int(round(float(statistics.median(widths))))
        med_h = int(round(float(statistics.median(heights))))
        print(f"[PDF] Uniform page size: {med_w}x{med_h} ({orientation}, "
              f"median of {len(widths)} matching images)")
        return med_w, med_h

    def execute(self):
        folder = self._normalize_path(self._params["folder_path"])
        output_name = self._params.get("output_folder_name", "") or "pdf_book"
        output_dir = self._resolve_output_dir(folder, output_name)
        os.makedirs(output_dir, exist_ok=True)
        self._clear_output_dir(output_dir, folder)

        # Each immediate subdirectory under the input folder is a separate book
        book_dirs = []
        for entry in sorted(os.listdir(folder)):
            entry_path = os.path.join(folder, entry)
            if os.path.isdir(entry_path):
                book_dirs.append(entry_path)

        total_pages = 0
        books_generated = 0

        for i, book_dir in enumerate(book_dirs):
            # Check for stop request between books
            if i > 0 and i % 5 == 0:
                if self._check_stop():
                    print(f"[PDF] Stopped by user after generating "
                          f"{books_generated}/{len(book_dirs)} books ({total_pages} pages)")
                    return {"output_folder": output_dir, "page_count": total_pages}

            # Collect all image files recursively within this book's subdirectory
            valid_exts = {".jpg", ".jpeg", ".png", ".gif"}
            image_files = []
            for root, dirs, files in os.walk(book_dir):
                for fn in sorted(files):
                    fp = os.path.join(root, fn)
                    if os.path.isfile(fp) and os.path.splitext(fn)[1].lower() in valid_exts:
                        image_files.append(fp)

            if not image_files:
                continue

            # A book must have ONE uniform page size and orientation. Detect
            # the dominant orientation of the pages, compute a single median
            # page size, then fit every image onto that shared canvas.
            orientation, matched = self._detect_book_orientation(image_files)
            page_width, page_height = self._calculate_page_size(
                image_files, orientation)

            # Generate a PDF for this book
            book_name = os.path.basename(book_dir)
            pdf_output = os.path.join(output_dir, f"{book_name}.pdf")

            try:
                c = pdf_canvas.Canvas(pdf_output, pagesize=(page_width, page_height))
                page_count = 0

                for j, image_path in enumerate(image_files):
                    # Check for stop request periodically during image processing
                    if j > 0 and j % 5 == 0:
                        if self._check_stop():
                            print(f"[PDF] Stopped by user while generating "
                                  f"'{book_name}.pdf' at page {page_count}/{len(image_files)}")
                            c.save()
                            return {"output_folder": output_dir, 
                                    "page_count": total_pages + page_count}

                    try:
                        with Image.open(image_path) as img:
                            iw, ih = img.size

                        # Every page uses the SAME size as the rest of the book.
                        # The image is scaled to fit inside the page while
                        # preserving its aspect ratio and centred, so pages of
                        # differing scan sizes no longer produce a PDF with
                        # mixed dimensions or orientations.
                        scale = min(page_width / iw, page_height / ih)
                        draw_w = iw * scale
                        draw_h = ih * scale
                        x = (page_width - draw_w) / 2.0
                        y = (page_height - draw_h) / 2.0
                        c.drawImage(image_path, x, y, width=draw_w, height=draw_h)
                        c.showPage()
                        page_count += 1
                    except Exception as e:
                        print(f"[PDF] Error processing {os.path.basename(image_path)}: {e}")

                c.save()
                total_pages += page_count
                books_generated += 1
                print(f"[PDF] Generated '{book_name}.pdf' with {page_count} pages "
                      f"(uniform page size: {page_width}x{page_height})")
            except Exception as e:
                print(f"[PDF] Error generating book '{book_name}': {e}")

        return {"output_folder": output_dir, "page_count": total_pages}


# ---------------------------------------------------------------------------
#  Module: Display (Display a value)
# ---------------------------------------------------------------------------

class Display(Module):
    name = "Display"
    description = "Display a value (string, integer, double, or float)."
    inputs = {
        "value": {"type": "any", "default": ""},
    }
    outputs = {}

    def execute(self):
        # The Display module displays the value received from upstream.
        # It has no outputs since it's a terminal/display node.
        value = self._params.get("value", "")
        if value is not None:
            print(f"[Display] Value: {value}")
        else:
            print("[Display] Value: (none)")
        return {}
