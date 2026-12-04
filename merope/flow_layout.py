"""Layered layout for flow diagrams (pure Python, no Qt): boxes and arrows that never overlap.

A small Sugiyama layout, the way diagram tools lay out flowcharts:
1. cycles: a DFS finds the edges that point back up; they are laid out reversed and routed round the outside
2. layers: longest path from the roots
3. dummy points: an edge that skips layers gets one point per layer it crosses, so it goes round boxes
4. order: barycenter sweeps (down, up) to cut crossings
5. size: every box is measured first (text wrapped to fit), each layer is as deep as its deepest box; when the
   diagram is bigger than its area the caller shrinks the font and lays it out again (fit())
6. place: boxes sit where their parents pull them, pushed apart to keep a gap, the whole diagram centred
7. route: an arrow leaves its box at its own port, drops to the gap under the layer, crosses the gap, goes
   down through its dummy slots, and enters the target at its own port; back edges travel in the gaps and up
   a lane outside the diagram, so no arrow passes through a box
Coordinates: u = across the flow, v = along it ("down": u=x, v=y; "right": u=y, v=x).
"""
import math


def _break_cycles(ids, edges):
    """Edges (indexes) that close a cycle (DFS back edges), in input order."""
    out = {i: [] for i in ids}
    for k, (a, b, _l) in enumerate(edges):
        out[a].append((b, k))
    state, back = {}, set()
    for root in ids:
        if root in state:
            continue
        stack = [(root, iter(out[root]))]
        state[root] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[node] = 2
                stack.pop()
                continue
            b, k = nxt
            if state.get(b) == 1:
                back.add(k)
            elif b not in state:
                state[b] = 1
                stack.append((b, iter(out[b])))
    return back


def layout(nodes, edges, measure, area_w, area_h, down=True, gap_u=18.0, gap_v=34.0):
    """nodes: [(id, text, shape)], edges: [(a, b, label)], measure(text, shape) -> (w, h) of the box in x/y.
    Returns {"boxes": {id: (x, y, w, h)}, "edges": [{"pts": [(x, y)...], "label", "back", "a", "b"}],
    "size": (w, h)} with coordinates from the area's top-left (centred in it), or the needed size when too big."""
    ids = [n[0] for n in nodes]
    edges = [(a, b, l) for a, b, l in edges if a in ids and b in ids and a != b]
    seen, uniq = set(), []
    for e in edges:   # duplicates draw as one arrow
        if (e[0], e[1]) not in seen:
            seen.add((e[0], e[1]))
            uniq.append(e)
    edges = uniq
    back = _break_cycles(ids, edges)
    dag = [(b, a) if k in back else (a, b) for k, (a, b, _l) in enumerate(edges)]
    # layers: longest path
    layer = {i: 0 for i in ids}
    for _ in range(len(ids)):
        changed = False
        for a, b in dag:
            if layer[b] < layer[a] + 1:
                layer[b] = layer[a] + 1
                changed = True
        if not changed:
            break
    nl = max(layer.values()) + 1 if ids else 0
    # dummies for long edges (in dag direction)
    chain = {}          # edge index -> [node ids along the dag direction, dummies in between]
    dummies = {}
    for k, (a, b) in enumerate(dag):
        path = [a]
        for L in range(layer[a] + 1, layer[b]):
            d = f"__d{k}_{L}"
            dummies[d] = L
            layer[d] = L
            path.append(d)
        path.append(b)
        chain[k] = path
    rows = [[] for _ in range(nl)]
    for i in ids + list(dummies):
        rows[layer[i]].append(i)
    # adjacency between consecutive layers
    up, dn = {i: [] for i in layer}, {i: [] for i in layer}
    for path in chain.values():
        for x, y in zip(path, path[1:]):
            dn[x].append(y)
            up[y].append(x)
    pos = {}

    def reindex():
        for row in rows:
            for j, i in enumerate(row):
                pos[i] = j
    reindex()
    for sweep in range(6):   # barycenter ordering
        rng = range(1, nl) if sweep % 2 == 0 else range(nl - 2, -1, -1)
        for L in rng:
            nb = up if sweep % 2 == 0 else dn

            def bary(i, nb=nb):
                ps = [pos[j] for j in nb[i]]
                return sum(ps) / len(ps) if ps else pos[i]
            rows[L].sort(key=lambda i: (bary(i), pos[i]))
            reindex()
    # sizes in (u, v)
    size = {}
    for i, text, shape in nodes:
        w, h = measure(text, shape)
        size[i] = (w, h) if down else (h, w)
    for d in dummies:
        size[d] = (10.0, 0.0)
    depth = [max([size[i][1] for i in row] + [0.0]) for row in rows]
    v0, v = [], 0.0
    for L in range(nl):
        v0.append(v)
        v += depth[L] + gap_v
    need_v = v - gap_v if nl else 0.0
    # place across: parents pull, neighbours push apart
    cu = {}
    for L, row in enumerate(rows):
        widths = [size[i][0] for i in row]
        total = sum(widths) + gap_u * max(0, len(row) - 1)
        x = -total / 2
        for i, w in zip(row, widths):
            cu[i] = x + w / 2
            x += w + gap_u
    for _ in range(4):
        for L in list(range(1, nl)) + list(range(nl - 2, -1, -1)):
            row = rows[L]
            want = []
            for i in row:
                nb = up[i] + dn[i]
                want.append(sum(cu[j] for j in nb) / len(nb) if nb else cu[i])
            # keep order, resolve overlaps around the wanted spots (left to right, then shift the block)
            xs = list(want)
            for j in range(1, len(row)):
                m = xs[j - 1] + (size[row[j - 1]][0] + size[row[j]][0]) / 2 + gap_u
                xs[j] = max(xs[j], m)
            shift = (sum(want) - sum(xs)) / len(xs) if xs else 0
            for j, i in enumerate(row):
                cu[i] = xs[j] + shift
    lo = min((cu[i] - size[i][0] / 2 for i in cu), default=0.0)
    hi = max((cu[i] + size[i][0] / 2 for i in cu), default=0.0)
    n_back = sum(1 for k in back)
    lane = 16.0
    need_u = (hi - lo) + (lane * n_back + 10 if n_back else 0)
    W, H = (area_w, area_h) if down else (area_h, area_w)
    fits = need_u <= W + 0.5 and need_v <= H + 0.5
    off_u = (W - need_u) / 2 - lo
    off_v = (H - need_v) / 2

    def to_xy(u, v_):
        return (u + off_u, v_ + off_v) if down else (v_ + off_v, u + off_u)

    boxes = {}
    for i, _t, _s in nodes:
        w_u, h_v = size[i]
        u0, vv = cu[i] - w_u / 2, v0[layer[i]] + (depth[layer[i]] - h_v) / 2
        x, y = to_xy(u0, vv)
        boxes[i] = (x, y, w_u, h_v) if down else (x, y, h_v, w_u)
    # ports: spread the arrows leaving / entering one side of a box
    outs, ins = {}, {}
    for k, path in chain.items():
        outs.setdefault(path[0], []).append((cu[path[1]], k))
        ins.setdefault(path[-1], []).append((cu[path[-2]], k))

    def port(i, k, side):
        lst = sorted(outs[i] if side == "out" else ins[i])
        j = [kk for _, kk in lst].index(k)
        w = size[i][0]
        spread = min(w * 0.6, 22.0 * (len(lst) - 1))
        return cu[i] + (-spread / 2 + spread * j / max(1, len(lst) - 1) if len(lst) > 1 else 0.0)

    band_end = [v0[L] + depth[L] for L in range(nl)]
    out_edges = []
    back_k = 0
    for k, (a, b, label) in enumerate(edges):
        path = chain[k]
        pts = []
        s, t = path[0], path[-1]
        su, tu = port(s, k, "out"), port(t, k, "in")
        sl, tl = layer[s], layer[t]
        s_end = v0[sl] + (depth[sl] + size[s][1]) / 2          # bottom of the source box
        t_top = v0[tl] + (depth[tl] - size[t][1]) / 2          # top of the target box
        if k not in back:
            pts.append((su, s_end))
            pts.append((su, band_end[sl] + 4))
            for d in path[1:-1]:
                L = layer[d]
                pts.append((cu[d], v0[L] - 4))
                pts.append((cu[d], band_end[L] + 4))
            pts.append((tu, v0[tl] - 4))
            pts.append((tu, t_top))
        else:
            # laid out t -> s; the real arrow goes from the lower box (s in dag = b) up to a: round the outside
            lane_u = hi + 10 + lane * back_k
            back_k += 1
            src, dst = path[-1], path[0]            # real source (lower), real target (upper)
            sl2, tl2 = layer[src], layer[dst]
            su2, tu2 = port(src, k, "in"), port(dst, k, "out")
            s_end2 = v0[sl2] + (depth[sl2] + size[src][1]) / 2
            t_top2 = v0[tl2] + (depth[tl2] - size[dst][1]) / 2
            g_below = band_end[sl2] + gap_v * 0.45
            g_above = v0[tl2] - gap_v * 0.45
            pts = [(su2, s_end2), (su2, g_below), (lane_u, g_below), (lane_u, g_above), (tu2, g_above), (tu2, t_top2)]
        xy = [to_xy(u, v_) for u, v_ in pts]
        out_edges.append({"pts": xy, "label": label, "back": k in back, "a": a, "b": b})
    return {"boxes": boxes, "edges": out_edges, "fits": fits,
            "size": ((need_u, need_v) if down else (need_v, need_u))}


def smooth(pts, r=10.0):
    """Round the corners of a polyline (a quarter-circle-ish fillet of radius r at each bend)."""
    if len(pts) < 3:
        return list(pts)
    out = [pts[0]]
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        d1, d2 = math.dist(a, b), math.dist(b, c)
        if d1 < 1e-6 or d2 < 1e-6:
            continue
        k1, k2 = min(r, d1 / 2) / d1, min(r, d2 / 2) / d2
        p = (b[0] + (a[0] - b[0]) * k1, b[1] + (a[1] - b[1]) * k1)
        q = (b[0] + (c[0] - b[0]) * k2, b[1] + (c[1] - b[1]) * k2)
        out.append(p)
        for t in (0.25, 0.5, 0.75):   # quadratic through the corner
            out.append(((1 - t) ** 2 * p[0] + 2 * (1 - t) * t * b[0] + t * t * q[0],
                        (1 - t) ** 2 * p[1] + 2 * (1 - t) * t * b[1] + t * t * q[1]))
        out.append(q)
    out.append(pts[-1])
    return out


def seg_hits_rect(a, b, r, shrink=2.0):
    """Does segment a-b pass through the inside of rect r=(x, y, w, h) (shrunk a little)?"""
    x0, y0, x1, y1 = r[0] + shrink, r[1] + shrink, r[0] + r[2] - shrink, r[1] + r[3] - shrink
    if x1 <= x0 or y1 <= y0:
        return False
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return False
    return True


def rects_overlap(a, b, gap=0.0):
    return not (a[0] + a[2] + gap <= b[0] or b[0] + b[2] + gap <= a[0] or
                a[1] + a[3] + gap <= b[1] or b[1] + b[3] + gap <= a[1])
