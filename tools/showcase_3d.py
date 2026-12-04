"""Render 3D figures (GPU, sketch and studio looks) into one picture for the showcase page.

    .venv\\Scripts\\python tools\\showcase_3d.py data\\showcase
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter  # noqa: E402

app = QGuiApplication.instance() or QGuiApplication([])
from merope import fx3d, fx3d_gl  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "data" / "showcase")
out.mkdir(parents=True, exist_ok=True)
ENGINE = {"title": "Jet engine", "parts": [
    {"shape": "lathe", "profile": [[1.05, -2.3], [1.12, -1.9], [1.1, -0.6], [0.95, 0.6], [0.95, 1.4], [0.7, 2.2]],
     "dir": "x", "color": "sky", "cut": "z", "label": "casing"},
    {"shape": "cyl", "size": [0.18, 4.2, 0.18], "dir": "x", "color": "grey"},
    {"shape": "cone", "size": [0.64, 0.55, 0.64], "dir": "-x", "pos": [-2.15, 0, 0], "color": "ink"},
    {"shape": "box", "size": [0.05, 0.78, 0.3], "pos": [-1.75, 0.5, 0], "rot": [0, 30, 0], "color": "lilac", "label": "fan"},
    {"shape": "cyl", "size": [1.2, 0.06, 1.2], "dir": "x", "pos": [-1.2, 0, 0], "color": "mint", "label": "compressor"},
    {"shape": "torus", "size": [1.1, 0.3, 1.1], "dir": "x", "pos": [0.25, 0, 0], "mat": "glow:orange", "label": "burner"}]}
FIGS = [("Sketch · molecule", {"preset": "molecule"}), ("Sketch · solar system", {"preset": "solar"}),
        ("Sketch · house", {"preset": "house"}), ("Sketch · gear train", {"preset": "gear"}),
        ("Sketch · coffee cup", {"preset": "cup"}), ("Sketch · jet engine (cut open)", ENGINE),
        ("Sketch + hatching · DNA", {"preset": "dna", "hatch": True}), ("Studio look · glass & gold", {
            "look": "studio", "parts": [{"shape": "sphere", "size": 1.6, "mat": "glass", "pos": [0, 0.8, 0]},
                                        {"shape": "torus", "size": [2.4, 0.4, 2.4], "mat": "gold"},
                                        {"shape": "gear", "r": 0.6, "teeth": 14, "pos": [0, 0.8, 0], "mat": "copper"},
                                        {"shape": "box", "size": [3, 0.15, 3], "pos": [0, -0.3, 0], "mat": "wood"}]})]
W, H = 560, 500
sheet = QImage(W * 4, H * 2, QImage.Format_ARGB32_Premultiplied)
q = QPainter(sheet)
g = QLinearGradient(0, 0, W * 4, H * 2)
g.setColorAt(0, QColor("#F3F1EA"))
g.setColorAt(1, QColor("#E6E9F2"))
q.fillRect(QRectF(0, 0, W * 4, H * 2), g)
times = []
for k, (name, spec) in enumerate(FIGS):
    fig = fx3d.Figure(dict(spec))
    img = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    t0 = time.perf_counter()
    fig.render(p, W, H, fig.duration + 1.5)
    times.append((time.perf_counter() - t0) * 1000)
    p.end()
    x, y = (k % 4) * W, (k // 4) * H
    q.drawImage(x, y, img)
    q.setPen(QColor("#2B2F3A"))
    q.setFont(QFont("Segoe UI", 13, QFont.DemiBold))
    q.drawText(QRectF(x + 16, y + 10, W - 32, 26), Qt.AlignLeft, f"{name}   ({fig.tris} triangles, {times[-1]:.1f} ms)")
q.end()
sheet.save(str(out / "3d.png"))
r = fx3d_gl.renderer()
print(out / "3d.png", r.info if r else fx3d_gl._state["err"], [round(t, 1) for t in times])
