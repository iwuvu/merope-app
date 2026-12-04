"""Draw a set of hard explaining pieces in a capturable overlay and screenshot them (for the showcase page).

    .venv\\Scripts\\python tools\\showcase_drawings.py data\\showcase
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from PIL import ImageGrab

ROOT = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "data" / "showcase")
out.mkdir(parents=True, exist_ok=True)
MARKS = []


def offscreen():
    """Build every mark with merope.fx_board on a stand-in canvas and paint the finished frame into a PNG."""
    import random
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter
    app = QGuiApplication.instance() or QGuiApplication([])
    from merope import fx_board as B

    class Fx:
        color = QColor("#9DB8FF")

    class Canvas:
        fx = Fx()

        def width(self):
            return 2560

        def height(self):
            return 1440
    c = Canvas()
    marks = []
    for i, m in enumerate(MARKS):
        marks += B.build(c, m, 0.0, random.Random(i))
    img = QImage(2560, 1440, QImage.Format_ARGB32_Premultiplied)
    q = QPainter(img)
    g = QLinearGradient(0, 0, 2560, 1440)
    g.setColorAt(0, QColor("#1B1F3A"))
    g.setColorAt(1, QColor("#3A1E3F"))
    q.fillRect(QRectF(0, 0, 2560, 1440), g)
    q.setRenderHint(QPainter.Antialiasing)
    q.setRenderHint(QPainter.TextAntialiasing)
    for mk in marks:
        mk.paint(q, 1000.0, 1.0)
    q.end()
    img.save(str(out / "drawings.png"))
    print(out / "drawings.png")


if "--live" not in sys.argv:
    def draw(m):
        MARKS.append(m)
else:
    def draw(m):
        p.stdin.write(json.dumps({"op": "draw", "mark": m}) + "\n")
        p.stdin.flush()

env = dict(os.environ, MEROPE_FX_CAPTURABLE="1")
p = None if "--live" not in sys.argv else subprocess.Popen([str(ROOT / ".venv" / "Scripts" / "python.exe"), "-m", "merope.fx"], cwd=ROOT, env=env,
                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

if p is not None:
    time.sleep(3)
    p.stdin.write(json.dumps({"op": "monitor", "left": 0, "top": 0, "w": 2560, "h": 1440}) + "\n")
    p.stdin.write(json.dumps({"op": "config", "clear_after_s": 120}) + "\n")
draw({"type": "card", "id": "c1", "x": 15, "y": 60, "w": 320, "h": 880, "title": "Flow", "heading": "How Merope does a task",
      "subtitle": "with a check that loops back", "board": "dots"})
draw({"type": "flow", "in": "c1", "x": 0, "y": 0, "w": 1000, "h": 1000, "dir": "down",
      "nodes": [{"id": "ask", "text": "You ask by voice", "shape": "pill", "color": "violet"},
                {"id": "plan", "text": "She makes a short plan"},
                {"id": "do", "text": "Claude Code edits files and runs commands", "color": "green"},
                {"id": "chk", "text": "Did it work?", "shape": "diamond", "color": "orange"},
                {"id": "fix", "text": "Fix and retry", "color": "coral"},
                {"id": "done", "text": "Tell you and fade the card", "shape": "pill", "color": "mint"}],
      "edges": [["ask", "plan"], ["plan", "do"], ["do", "chk"], ["chk", "done", "yes"], ["chk", "fix", "no"],
                ["fix", "do", "retry"], ["ask", "done", "quick answer"]]})
draw({"type": "card", "id": "c2", "x": 345, "y": 60, "w": 320, "h": 420, "title": "Graph", "heading": "Tea vs coffee cooling"})
draw({"type": "graph", "in": "c2", "id": "g1", "x": 0, "y": 0, "w": 1000, "h": 1000, "xlabel": "minutes", "ylabel": "°C",
      "series": [{"points": [[t, round(22 + 68 * 2.718 ** (-t / 18), 1)] for t in range(0, 61, 3)], "color": "red", "label": "tea"},
                 {"points": [[t, round(22 + 63 * 2.718 ** (-t / 12), 1)] for t in range(0, 61, 3)], "color": "brown", "label": "coffee"}],
      "hlines": [[22, "room temperature", "blue"]], "dots": [[10, 61, "61° at 10 min", "red"]]})
draw({"type": "card", "id": "c3", "x": 345, "y": 500, "w": 320, "h": 440, "title": "Bars", "heading": "Hours on each app"})
draw({"type": "graph", "in": "c3", "x": 0, "y": 0, "w": 1000, "h": 1000,
      "labels": ["Visual Studio Code", "Chrome", "Anki flashcards", "Word"], "bars": [5.5, 3.2, 1.75, 0.8],
      "colors": ["blue", "orange", "teal", "violet"]})
draw({"type": "card", "id": "c4", "x": 675, "y": 60, "w": 310, "h": 420, "title": "Timeline", "heading": "The web, briefly"})
draw({"type": "timeline", "in": "c4", "x": 0, "y": 520, "w": 1000,
      "events": [[1969, "ARPANET sends its first message"], [1989, "Tim Berners-Lee proposes the web"],
                 [1998, "Google founded"], [2007, "iPhone"], [2022, "ChatGPT"], [2026, "Merope draws on screens"]]})
draw({"type": "card", "id": "c5", "x": 675, "y": 500, "w": 310, "h": 440, "title": "Steps", "heading": "Connect your Gmail"})
draw({"type": "steps", "in": "c5", "x": 0, "y": 0, "items": [
    "Open Settings, then Integrations", "Click Connect on Gmail & Google",
    "Paste your Google client ID and secret from the Google Cloud console", "Sign in with Google in the browser",
    "Ask: what are my unread emails today?"]})
draw({"type": "write", "in": "c5", "x": 500, "y": 960, "text": "your own sign-in, on your PC", "anchor": "middle",
      "highlight": "yellow"})
if p is None:
    offscreen()
    sys.exit(0)
time.sleep(38)
img = ImageGrab.grab(all_screens=False)
img.save(out / "drawings.png")
p.stdin.write(json.dumps({"op": "quit"}) + "\n")
p.stdin.flush()
time.sleep(0.5)
p.kill()
err = p.stderr.read()
print(out / "drawings.png", ("\n" + err[-1500:]) if err.strip() else "")
