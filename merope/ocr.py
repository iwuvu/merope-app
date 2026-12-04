"""Read the words on screen, with their boxes, using the OCR built into the OS (no model download, no network):
  Windows: Windows.Media.Ocr (WinRT, packages winrt-Windows.Media.Ocr ...), ~0.2 s for a 1440p screen.
  macOS:   Apple Vision VNRecognizeTextRequest (pyobjc-framework-Vision), what poinky's MarkSnapper uses.
read(img) -> [{"text", "rect": (x, y, w, h), "words": [(text, (x, y, w, h)), ...]}] in the image's pixels, top to
bottom; [] when OCR isn't available (marks are then drawn as the model gave them).
"""
import sys
import threading

_lock = threading.Lock()
_engine = None
_failed = False


def available() -> bool:
    if sys.platform == "win32":
        try:
            import winrt.windows.media.ocr  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False
    if sys.platform == "darwin":
        try:
            import Vision  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False
    return False


def _win_engine():
    global _engine
    if _engine is None:
        from winrt.windows.media.ocr import OcrEngine
        _engine = OcrEngine.try_create_from_user_profile_languages()
    return _engine


def _read_win(img):
    import asyncio

    from PIL import Image
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter

    rgba = img.convert("RGBA")
    r, g, b, a = rgba.split()
    w = DataWriter()
    w.write_bytes(Image.merge("RGBA", (b, g, r, a)).tobytes())
    bmp = SoftwareBitmap.create_copy_from_buffer(w.detach_buffer(), BitmapPixelFormat.BGRA8, rgba.width, rgba.height)
    eng = _win_engine()
    if eng is None:
        return []

    async def run():
        return await eng.recognize_async(bmp)
    res = asyncio.run(run())
    out = []
    for ln in res.lines:
        words = []
        for wd in ln.words:
            rc = wd.bounding_rect
            words.append((wd.text, (float(rc.x), float(rc.y), float(rc.width), float(rc.height))))
        if words:
            out.append({"text": ln.text, "rect": _union([r for _, r in words]), "words": words})
    return out


def _read_mac(img):
    import Quartz
    import Vision
    from Foundation import NSData

    import io
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    data = NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
    src = Quartz.CGImageSourceCreateWithData(data, None)
    cg = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    W, H = img.width, img.height
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(False)
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg, None)
    ok, _err = handler.performRequests_error_([req], None)
    out = []
    for obs in (req.results() or []) if ok else []:
        cand = obs.topCandidates_(1)
        if not cand:
            continue
        text = str(cand[0].string())
        words, pos = [], 0
        for part in text.split():
            i = text.find(part, pos)
            pos = i + len(part)
            box, _e = cand[0].boundingBoxForRange_error_((i, len(part)), None)
            if box is None:
                continue
            bb = box.boundingBox()
            words.append((part, (bb.origin.x * W, (1 - bb.origin.y - bb.size.height) * H,
                                 bb.size.width * W, bb.size.height * H)))
        if words:
            out.append({"text": text, "rect": _union([r for _, r in words]), "words": words})
    out.sort(key=lambda l: (l["rect"][1], l["rect"][0]))
    return out


def _union(rs):
    x0 = min(r[0] for r in rs)
    y0 = min(r[1] for r in rs)
    x1 = max(r[0] + r[2] for r in rs)
    y1 = max(r[1] + r[3] for r in rs)
    return (x0, y0, x1 - x0, y1 - y0)


def read(img) -> list[dict]:
    global _failed
    if img is None or _failed:
        return []
    with _lock:
        try:
            if sys.platform == "win32":
                return _read_win(img)
            if sys.platform == "darwin":
                return _read_mac(img)
        except ModuleNotFoundError:
            _failed = True
        except Exception as e:  # noqa: BLE001
            print(f"[ocr] {type(e).__name__}: {e}", flush=True)
    return []
