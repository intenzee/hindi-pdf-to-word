"""A photo or picture of a page -> a one-page PDF, so it goes through the same reader as a scan."""
import io

STARTS = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")


def is_photo(data): return data.startswith(STARTS) or data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def as_pdf(data):
    from PIL import Image, ImageOps
    from .convert import CannotConvert
    try:
        im = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
        if im.width * im.height > 40_000_000: raise CannotConvert("too_big")
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"): im = im.convert("RGBA"); im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
        im = im.convert("RGB"); im.thumbnail((3508, 3508))
    except (OSError, ValueError, SyntaxError) as e: raise CannotConvert("broken") from e
    im = sheet(im)
    out = io.BytesIO(); im.save(out, "PDF", resolution=max(im.size) / 11.69, quality=90); return out.getvalue()  # its long side becomes that of an A4 page


def sheet(im):
    """Cut the desk away and straighten the paper, when four clear corners of one bright sheet are found; otherwise the picture as it is."""
    import cv2, numpy as np
    from PIL import Image
    a = np.asarray(im); k = 700 / max(a.shape[:2]); g = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY), (7, 7), 0)
    cut, m = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU); m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    found = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not found: return im
    c = max(found, key=cv2.contourArea); hull = cv2.convexHull(c); area = cv2.contourArea(hull) / g.size
    if not .3 < area < .97 or cv2.contourArea(c) < .93 * cv2.contourArea(hull) or g[m == 0].mean() > g[m > 0].mean() - 45: return im
    q = cv2.approxPolyDP(hull, .025 * cv2.arcLength(hull, True), True).reshape(-1, 2)
    if len(q) != 4 or cv2.contourArea(q) < .93 * cv2.contourArea(hull): return im
    q = q.astype(np.float32) / k; t, d = q.sum(1), q[:, 0] - q[:, 1]; q = np.float32([q[t.argmin()], q[d.argmax()], q[t.argmax()], q[d.argmin()]])  # corners from the top left, clockwise
    if len({tuple(p) for p in q.tolist()}) < 4: return im
    side = lambda i, j: float(np.hypot(*(q[i] - q[j]))); w, h = int(max(side(0, 1), side(3, 2))), int(max(side(0, 3), side(1, 2))); e = .006 * max(w, h)  # a hair inside, so no strip of desk is left
    return Image.fromarray(cv2.warpPerspective(a, cv2.getPerspectiveTransform(q, np.float32([[-e, -e], [w + e, -e], [w + e, h + e], [-e, h + e]])), (w, h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255)))
