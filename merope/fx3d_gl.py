"""GPU renderer for 3D figures (OpenGL 3.3+ through moderngl, on the user's NVIDIA card).

The CPU renderer in fx3d.py sorts and shades every triangle in numpy and draws them one by one with QPainter
(painter's algorithm, flat shading, <= 3200 triangles). This one draws the same Figure (same parts, poses, camera,
materials, labels) on the GPU, the way HeyClicky's Drawing3D does with D3D11 (findings/10-3d.md: depth buffer,
per-pixel PBR, shadow map, MSAA, ground contact shadow, glass pass):

- every part's mesh is uploaded once (smooth normals split at creases) and kept in GPU memory; a frame only sends
  one 4x4 matrix and a material per part
- a real depth buffer: nested parts and small parts on big faces are hidden exactly
- per-pixel studio shading: hemisphere ambient, wrapped key light, GGX specular, a soft fill, a starlight rim,
  a procedural softbox environment for metals and clear coats, fresnel glass, emissive glow, soft tone shoulder
- a 2048 shadow map from the shadow light (parts shadow each other and the floor), 3x3 PCF
- a floor shadow catcher (transparent except the shadows) and a soft contact shadow
- 8x MSAA, glass drawn after opaque parts, back to front, premultiplied alpha
- the frame is read back into a QImage the overlay composites like before (one readback per frame, ~1-2 ms)

Illustrated look (ink edges, hatching) stays on the CPU renderer. If OpenGL can't start, available() is False and
everything falls back to the CPU renderer.
"""
import math
import time
import weakref

import numpy as np

try:
    import moderngl
except Exception:  # noqa: BLE001
    moderngl = None

SAMPLES = 8
SHADOW = 2048
TRI_CAP_GPU = 90000
DETAIL_GPU = 2.6

_state = {"tried": False, "r": None, "err": ""}


def renderer():
    """The process-wide renderer, or None when OpenGL is unavailable (or MEROPE_3D=cpu)."""
    import os
    if os.environ.get("MEROPE_3D", "").lower() == "cpu":
        return None
    if not _state["tried"]:
        _state["tried"] = True
        try:
            _state["r"] = GLRenderer()
        except Exception as e:  # noqa: BLE001
            _state["err"] = f"{type(e).__name__}: {e}"
            _state["r"] = None
    return _state["r"]


def available() -> bool:
    return renderer() is not None


# ---------------------------------------------------------------------------------------------- shaders
VS = """
#version 330
uniform mat4 u_mv;        // part -> view space
uniform mat3 u_nm;        // normal matrix (view space)
uniform mat4 u_proj;
uniform mat4 u_light;     // view space -> light clip
in vec3 in_p;
in vec3 in_n;
out vec3 v_p;
out vec3 v_n;
out vec4 v_l;
void main() {
    vec4 p = u_mv * vec4(in_p, 1.0);
    v_p = p.xyz;
    v_n = u_nm * in_n;
    v_l = u_light * p;
    gl_Position = u_proj * p;
}
"""

FS = """
#version 330
uniform vec3 u_base;
uniform vec4 u_mat;        // rough, metal, opacity, coat
uniform float u_emit;
uniform float u_eye;       // camera at (0, 0, D) in view space
uniform vec3 u_key, u_fill, u_rim, u_rim_tint;
uniform mat3 u_vinv;       // view -> world rotation
uniform vec3 u_c;          // world centre of the view
uniform float u_floor, u_R;
uniform sampler2D u_shadow;
uniform float u_cut;       // 1: this part was cut open (its inside shows)
in vec3 v_p;
in vec3 v_n;
in vec4 v_l;
out vec4 frag;

float shadow_at(vec4 lp, float ndl) {
    vec3 s = lp.xyz / lp.w * 0.5 + 0.5;
    if (s.x < 0.0 || s.x > 1.0 || s.y < 0.0 || s.y > 1.0 || s.z > 1.0) return 1.0;
    float bias = 0.0015 + 0.004 * (1.0 - ndl);
    vec2 texel = 1.0 / vec2(textureSize(u_shadow, 0));
    float lit = 0.0;
    for (int x = -1; x <= 1; x++)
        for (int y = -1; y <= 1; y++)
            lit += (s.z - bias > texture(u_shadow, s.xy + vec2(x, y) * texel * 1.5).r) ? 0.0 : 1.0;
    return lit / 9.0;
}

vec3 softbox(vec3 r, float rough) {
    // a studio sky: dark floor, soft bright top, one big softbox up-left and a strip on the right
    float up = r.y * 0.5 + 0.5;
    vec3 c = mix(vec3(0.20, 0.21, 0.26), vec3(0.62, 0.66, 0.78), smoothstep(0.15, 0.95, up));
    float spread = mix(0.05, 0.6, rough);
    float box = smoothstep(0.55 - spread, 0.85, dot(r, normalize(vec3(-0.5, 0.75, 0.45))));
    float strip = smoothstep(0.75 - spread, 0.95, dot(r, normalize(vec3(0.85, 0.15, 0.5))));
    return c + vec3(1.6) * box + vec3(0.7, 0.78, 1.0) * strip * 0.8;
}

void main() {
    vec3 N = normalize(v_n);
    if (!gl_FrontFacing) N = -N;
    vec3 V = normalize(vec3(0.0, 0.0, u_eye) - v_p);
    float rough = clamp(u_mat.x, 0.04, 1.0), metal = u_mat.y, opac = u_mat.z, coat = u_mat.w;
    vec3 base = u_base;
    vec3 wp = u_vinv * v_p + u_c;
    vec3 wn = u_vinv * N;
    // ambient occlusion-ish: low near the floor and turned down, and the insides of cut parts
    float nearf = exp(-max(wp.y - u_floor, 0.0) / (0.18 * u_R));
    float ao = 1.0 - 0.38 * nearf * clamp(0.6 - wn.y, 0.0, 1.0);
    if (!gl_FrontFacing) ao *= (u_cut > 0.5 ? 0.62 : 0.75);
    float ndl_raw = dot(N, u_key);
    float ndl = max((ndl_raw + 0.25) / 1.25, 0.0);
    float sh = shadow_at(v_l, max(ndl_raw, 0.0));
    vec3 amb = mix(vec3(0.16, 0.17, 0.23), vec3(0.52, 0.57, 0.70), 0.5 + 0.5 * wn.y);
    vec3 diff = base * (amb * ao + vec3(1.0, 0.97, 0.92) * ndl * mix(0.35, 1.0, sh) * 1.05
                        + vec3(0.55, 0.6, 0.75) * max(dot(N, u_fill), 0.0) * 0.32);
    // GGX specular from the key light
    vec3 H = normalize(u_key + V);
    float a = rough * rough, a2 = a * a;
    float ndh = max(dot(N, H), 0.0), ndv = max(dot(N, V), 1e-3), nl = max(ndl_raw, 0.0);
    float d = ndh * ndh * (a2 - 1.0) + 1.0;
    float D = a2 / (3.14159 * d * d);
    float k = (rough + 1.0) * (rough + 1.0) / 8.0;
    float G = (ndv / (ndv * (1.0 - k) + k)) * (nl / (nl * (1.0 - k) + k));
    vec3 F0 = mix(vec3(0.04), base, metal);
    vec3 F = F0 + (1.0 - F0) * pow(1.0 - max(dot(H, V), 0.0), 5.0);
    vec3 spec = D * G * F / max(4.0 * ndv * max(nl, 1e-3), 1e-3) * nl * sh;
    // environment reflection for metals and clear coats
    vec3 Rv = reflect(-V, N);
    vec3 Rw = u_vinv * Rv;
    vec3 Fe = F0 + (max(vec3(1.0 - rough), F0) - F0) * pow(1.0 - ndv, 5.0);
    vec3 env = softbox(Rw, rough) * ao;
    vec3 col = diff * (1.0 - metal) + base * amb * ao * metal * 0.28
             + spec + env * Fe * (metal * 0.85 + coat * 0.6 + (1.0 - metal) * 0.12);
    // starlight rim
    float rim = pow(1.0 - ndv, 3.0) * max(dot(N, u_rim) * 0.5 + 0.5, 0.0);
    col += u_rim_tint * rim * 0.32;
    // glow
    col = mix(col, base * 1.55 + vec3(0.12), clamp(u_emit, 0.0, 1.0));
    // soft shoulder above 0.8, like the CPU look
    col = mix(col, 0.8 + 0.2 * (1.0 - exp(-(col - 0.8) / 0.2)), step(0.8, col));
    if (opac < 0.99) {
        // glass: a faint tinted body, plus reflections ADDED on top (they don't hide what is behind)
        float fres = pow(1.0 - ndv, 3.0);
        float alpha = clamp(opac * 0.6 + fres * 0.5, 0.0, 1.0);
        vec3 refl = spec + softbox(Rw, max(rough, 0.05)) * (0.04 + 0.6 * fres) * 0.6;
        frag = vec4(diff * alpha * 0.6 + refl, alpha);
        return;
    }
    frag = vec4(col, 1.0);
}
"""

DEPTH_VS = """
#version 330
uniform mat4 u_mvl;   // part -> light clip
in vec3 in_p;
void main() { gl_Position = u_mvl * vec4(in_p, 1.0); }
"""
DEPTH_FS = """
#version 330
void main() { }
"""

GROUND_VS = """
#version 330
uniform mat4 u_proj;
uniform mat4 u_light;
uniform mat4 u_view;      // world -> view (rotation + translation)
in vec3 in_p;             // world
out vec4 v_l;
out vec2 v_xz;
void main() {
    vec4 p = u_view * vec4(in_p, 1.0);
    v_l = u_light * p;
    v_xz = in_p.xz;
    gl_Position = u_proj * p;
}
"""
GROUND_FS = """
#version 330
uniform sampler2D u_shadow;
uniform vec2 u_center;
uniform float u_R;
uniform float u_vis;
in vec4 v_l;
in vec2 v_xz;
out vec4 frag;
void main() {
    vec3 s = v_l.xyz / v_l.w * 0.5 + 0.5;
    float lit = 1.0;
    if (s.x > 0.0 && s.x < 1.0 && s.y > 0.0 && s.y < 1.0 && s.z <= 1.0) {
        vec2 texel = 1.0 / vec2(textureSize(u_shadow, 0));
        lit = 0.0;
        for (int x = -2; x <= 2; x++)
            for (int y = -2; y <= 2; y++)
                lit += (s.z - 0.002 > texture(u_shadow, s.xy + vec2(x, y) * texel * 2.0).r) ? 0.0 : 1.0;
        lit /= 25.0;
    }
    float r = length(v_xz - u_center) / u_R;
    float fade = 1.0 - smoothstep(0.55, 1.35, r);
    float contact = 0.22 * exp(-r * r * 2.2);
    float a = ((1.0 - lit) * 0.42 * fade + contact) * u_vis;
    frag = vec4(vec3(0.035, 0.047, 0.14) * a, a);
}
"""


# ---------------------------------------------------------------------------------------------- sketch look
# Flat pastel bands + hand-drawn ink: pass 1 writes the toon colour and (normal, part id) per pixel, pass 2 finds the
# outlines (silhouette, creases, part boundaries) from depth, normals and ids, jittered by a slow "boil" noise.
SKETCH_FS = """
#version 330
uniform vec3 u_base;
uniform vec4 u_mat;        // rough, metal, opacity, coat
uniform float u_emit;
uniform float u_eye;
uniform vec3 u_key;
uniform vec3 u_rim;
uniform mat3 u_vinv;
uniform sampler2D u_shadow;
uniform float u_id;        // part number (1..) for boundaries between parts
uniform float u_hatch;     // 1: hatch the shadow band
in vec3 v_p;
in vec3 v_n;
in vec4 v_l;
layout(location = 0) out vec4 frag;
layout(location = 1) out vec4 info;

float lit_at(vec4 lp) {
    vec3 s = lp.xyz / lp.w * 0.5 + 0.5;
    if (s.x < 0.0 || s.x > 1.0 || s.y < 0.0 || s.y > 1.0 || s.z > 1.0) return 1.0;
    float l = 0.0;
    vec2 texel = 1.0 / vec2(textureSize(u_shadow, 0));
    for (int x = -1; x <= 1; x++)
        for (int y = -1; y <= 1; y++)
            l += (s.z - 0.003 > texture(u_shadow, s.xy + vec2(x, y) * texel * 1.5).r) ? 0.0 : 1.0;
    return l / 9.0;
}

void main() {
    vec3 N = normalize(v_n);
    if (!gl_FrontFacing) N = -N;
    vec3 V = normalize(vec3(0.0, 0.0, u_eye) - v_p);
    float ndl = dot(N, u_key);
    float sh = lit_at(v_l);
    float light = min(ndl, mix(-0.2, 1.0, sh));
    // three flat bands: lit, mid, shadow
    float band = light > 0.45 ? 1.0 : (light > -0.05 ? 0.86 : 0.70);
    vec3 pastel = mix(u_base, vec3(1.0), 0.16);
    vec3 col = pastel * band;
    col = mix(col, col * vec3(0.86, 0.9, 1.08), band < 0.8 ? 0.6 : 0.0);   // cool shadows
    // a crisp highlight for shiny things, a paper-white rim
    vec3 H = normalize(u_key + V);
    float shiny = 1.0 - u_mat.x;
    if (dot(N, H) > 0.992 - 0.03 * shiny && shiny > 0.35) col = mix(col, vec3(1.0), 0.75);
    float ndv = max(dot(N, V), 0.0);
    col = mix(col, vec3(1.0), smoothstep(0.62, 0.8, 1.0 - ndv) * 0.25);
    // hatching on the shadow band: diagonal strokes in screen space
    if (u_hatch > 0.5 && band < 0.75) {
        float d = (gl_FragCoord.x + gl_FragCoord.y) / 6.0;
        float wob = sin(gl_FragCoord.y * 0.07) * 0.15;
        if (fract(d + wob) < 0.22) col *= 0.78;
    }
    col = mix(col, u_base * 1.35 + vec3(0.12), clamp(u_emit, 0.0, 1.0));
    float a = u_mat.z < 0.99 ? clamp(u_mat.z * 0.7 + 0.15, 0.2, 0.85) : 1.0;
    frag = vec4(col * a, a);
    info = vec4(N * 0.5 + 0.5, u_id / 255.0);
}
"""

QUAD_VS = """
#version 330
in vec2 in_p;
out vec2 v_uv;
void main() { v_uv = in_p * 0.5 + 0.5; gl_Position = vec4(in_p, 0.0, 1.0); }
"""

INK_FS = """
#version 330
uniform sampler2D u_col;
uniform sampler2D u_info;
uniform sampler2D u_depth;
uniform vec2 u_texel;
uniform float u_time;
uniform float u_w;          // line half-width in pixels
uniform float u_near, u_far;
uniform vec3 u_ink;
in vec2 v_uv;
out vec4 frag;

float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
}
float lin(float d) { float z = d * 2.0 - 1.0; return 2.0 * u_near * u_far / (u_far + u_near - z * (u_far - u_near)); }

float edge_at(vec2 uv, vec4 c0, vec4 i0, float d0) {
    float e = 0.0;
    vec2 dirs[8] = vec2[](vec2(1, 0), vec2(-1, 0), vec2(0, 1), vec2(0, -1),
                          vec2(0.7, 0.7), vec2(-0.7, 0.7), vec2(0.7, -0.7), vec2(-0.7, -0.7));
    for (int k = 0; k < 8; k++) {
        vec2 q = uv + dirs[k] * u_texel * u_w;
        vec4 c1 = texture(u_col, q);
        vec4 i1 = texture(u_info, q);
        float d1 = lin(texture(u_depth, q).r);
        if (c0.a < 0.5 && c1.a > 0.5) { e = max(e, 1.0); continue; }            // just outside the silhouette
        if (c0.a < 0.5) continue;
        if (c1.a < 0.5) { e = max(e, 1.0); continue; }                            // silhouette
        if (abs(i0.a - i1.a) > 0.5 / 255.0) e = max(e, 0.9);                       // a different part
        float nd = 1.0 - dot(i0.rgb * 2.0 - 1.0, i1.rgb * 2.0 - 1.0);
        e = max(e, smoothstep(0.25, 0.6, nd) * 0.85);                             // crease
        e = max(e, smoothstep(0.02, 0.05, abs(d1 - d0) / max(d0, 1e-3)) * 0.9);   // depth step
    }
    return e;
}

void main() {
    // the boil: every ~1/8 s the line wavers to a new hand position, smoothly across the screen
    float t = floor(u_time * 8.0);
    vec2 px = v_uv / u_texel;
    vec2 j = (vec2(noise(px * 0.045 + t * 3.1), noise(px * 0.045 + 17.0 + t * 2.3)) - 0.5) * 2.2;
    vec2 uv = v_uv + j * u_texel;
    vec4 c0 = texture(u_col, v_uv);
    vec4 i0 = texture(u_info, uv);
    float d0 = lin(texture(u_depth, uv).r);
    float e = edge_at(uv, texture(u_col, uv), i0, d0);
    // pressure: lines thin out and thicken along their length
    e *= 0.75 + 0.35 * noise(px * 0.02 + 5.0);
    e = clamp(e, 0.0, 1.0);
    vec3 rgb = c0.rgb * (1.0 - e) + u_ink * e;
    frag = vec4(rgb, max(c0.a, e * 0.95));
}
"""

GROUND_SKETCH_FS = """
#version 330
uniform sampler2D u_shadow;
uniform vec2 u_center;
uniform float u_R;
uniform float u_vis;
in vec4 v_l;
in vec2 v_xz;
out vec4 frag;
void main() {
    vec3 s = v_l.xyz / v_l.w * 0.5 + 0.5;
    float lit = 1.0;
    if (s.x > 0.0 && s.x < 1.0 && s.y > 0.0 && s.y < 1.0 && s.z <= 1.0) {
        vec2 texel = 1.0 / vec2(textureSize(u_shadow, 0));
        lit = 0.0;
        for (int x = -1; x <= 1; x++)
            for (int y = -1; y <= 1; y++)
                lit += (s.z - 0.002 > texture(u_shadow, s.xy + vec2(x, y) * texel * 2.0).r) ? 0.0 : 1.0;
        lit /= 9.0;
    }
    float r = length(v_xz - u_center) / u_R;
    float fade = 1.0 - smoothstep(0.6, 1.2, r);
    // a flat shadow shape (no gradient inside), soft only at its edge
    float a = (step(0.5, 1.0 - lit) * 0.20 + 0.10 * (1.0 - smoothstep(0.35, 0.55, r))) * fade * u_vis;
    frag = vec4(vec3(0.16, 0.18, 0.36) * a, a);
}
"""


# ---------------------------------------------------------------------------------------------- geometry
def crease_normals(V, F, angle_deg=40.0):
    """Per-corner normals: area-weighted average of the faces around each vertex whose normal is within angle_deg
    of this face's (smooth curves, sharp edges kept). Returns (positions (3F, 3), normals (3F, 3)) unindexed.
    Fast path: a plain per-vertex average wherever every face round the vertex agrees with it; the careful
    per-corner grouping runs only on the vertices that sit on a crease."""
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    if not len(F):
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.float32)
    e1, e2 = V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]
    fn = np.cross(e1, e2)                       # length = 2 * area (the weight)
    fu = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    corners_v = F.ravel()
    corners_f = np.repeat(np.arange(len(F)), 3)
    vsum = np.zeros((len(V), 3))
    np.add.at(vsum, corners_v, fn[corners_f])
    vn = vsum / np.maximum(np.linalg.norm(vsum, axis=1, keepdims=True), 1e-12)
    cos_lim = math.cos(math.radians(angle_deg))
    cdot = np.einsum("cd,cd->c", fu[corners_f], vn[corners_v])
    half = math.cos(math.radians(angle_deg) * 0.5)
    sharp_v = np.zeros(len(V), bool)
    sharp_v[corners_v[cdot < half]] = True       # some face round this vertex disagrees with the average
    n = vn[corners_v].copy()
    sel = np.nonzero(sharp_v[corners_v])[0]
    if len(sel):
        sv = corners_v[sel]
        order = np.argsort(corners_v, kind="stable")
        sorted_v = corners_v[order]
        starts = np.searchsorted(sorted_v, sv, "left")
        ends = np.searchsorted(sorted_v, sv, "right")
        K = int((ends - starts).max())
        idx = starts[:, None] + np.arange(K)[None, :]
        valid = idx < ends[:, None]
        faces = corners_f[order][np.minimum(idx, len(order) - 1)]
        gfu = fu[faces]
        own = fu[corners_f[sel]]
        w = valid & (np.einsum("ckd,cd->ck", gfu, own) >= cos_lim)
        acc = (fn[faces] * w[..., None]).sum(1)
        acc /= np.maximum(np.linalg.norm(acc, axis=1, keepdims=True), 1e-12)
        n[sel] = acc
    bad = ~np.isfinite(n).all(1) | (np.linalg.norm(n, axis=1) < 0.5)
    n[bad] = fu[corners_f][bad]
    return V[corners_v].astype(np.float32), n.astype(np.float32)


def uv_sphere(n=48):
    lat = np.linspace(0, math.pi, n // 2 + 1)
    lon = np.linspace(0, 2 * math.pi, n + 1)
    th, ph = np.meshgrid(lat, lon, indexing="ij")
    P = np.stack([np.sin(th) * np.cos(ph), np.cos(th), np.sin(th) * np.sin(ph)], -1).reshape(-1, 3)
    rows, cols = th.shape
    F = []
    for i in range(rows - 1):
        for j in range(cols - 1):
            a, b, c, d = i * cols + j, i * cols + j + 1, (i + 1) * cols + j, (i + 1) * cols + j + 1
            F += [(a, c, b), (b, c, d)]
    F = np.array(F)
    return (P[F.ravel()] * 0.5).astype(np.float32), (P[F.ravel()]).astype(np.float32)


def tube_loop(P, radius, nseg=10):
    """A closed tube along points P (a hairline torus drawn as real geometry)."""
    P = np.asarray(P, np.float64)
    n = len(P)
    T = np.roll(P, -1, 0) - np.roll(P, 1, 0)
    T /= np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-12)
    up = np.array([0, 1.0, 0]) if abs(T[0, 1]) < 0.9 else np.array([1.0, 0, 0])
    N1 = np.cross(T, up)
    N1 /= np.maximum(np.linalg.norm(N1, axis=1, keepdims=True), 1e-12)
    N2 = np.cross(T, N1)
    a = np.linspace(0, 2 * math.pi, nseg, endpoint=False)
    ring = np.cos(a)[None, :, None] * N1[:, None, :] + np.sin(a)[None, :, None] * N2[:, None, :]
    Vp = (P[:, None, :] + radius * ring).reshape(-1, 3)
    Vn = ring.reshape(-1, 3)
    F = []
    for i in range(n):
        for j in range(nseg):
            a0, a1 = i * nseg + j, i * nseg + (j + 1) % nseg
            b0, b1 = ((i + 1) % n) * nseg + j, ((i + 1) % n) * nseg + (j + 1) % nseg
            F += [(a0, b0, a1), (a1, b0, b1)]
    F = np.array(F).ravel()
    return Vp[F].astype(np.float32), Vn[F].astype(np.float32)


def perspective(W, H, f, cx, cy, D, near, far):
    """View space (camera on +z at D looking at the origin) -> clip, matching fx3d.project in pixels; rows flipped
    so the image comes out top-down (no mirror after read-back)."""
    P = np.zeros((4, 4), np.float64)
    ax, ay = 2 * cx / W - 1, 1 - 2 * cy / H
    P[0] = [2 * f / W, 0, -ax, ax * D]
    P[1] = [0, 2 * f / H, -ay, ay * D]
    A, B = (far + near) / (far - near), -2 * far * near / (far - near)
    P[2] = [0, 0, -A, A * D + B]
    P[3] = [0, 0, -1, D]
    P[1] *= -1          # top-down rows
    return P


def look_ortho(L, R, center=np.zeros(3)):
    """View space -> light clip: orthographic along direction L (towards the light), covering radius R."""
    L = L / np.linalg.norm(L)
    up = np.array([0, 1.0, 0]) if abs(L[1]) < 0.95 else np.array([1.0, 0, 0])
    x = np.cross(up, L)
    x /= np.linalg.norm(x)
    y = np.cross(L, x)
    M = np.eye(4)
    M[0, :3], M[1, :3], M[2, :3] = x, y, L
    M[:3, 3] = -M[:3, :3] @ center
    r = R * 1.6
    O = np.diag([1 / r, 1 / r, -1 / (2 * r), 1.0])
    O[2, 3] = 0.0
    return O @ M


def mat4(R3=None, t=(0, 0, 0), s=1.0):
    M = np.eye(4)
    if R3 is not None:
        M[:3, :3] = R3 * s
    else:
        M[:3, :3] *= s
    M[:3, 3] = t
    return M


def gl_bytes(M):
    return np.asarray(M, np.float32).T.copy().tobytes()   # column-major


# ---------------------------------------------------------------------------------------------- renderer
class GLRenderer:
    def __init__(self):
        if moderngl is None:
            raise RuntimeError("moderngl is not installed")
        self.ctx = moderngl.create_standalone_context(require=330)
        self.info = self.ctx.info.get("GL_RENDERER", "?")
        self.prog = self.ctx.program(vertex_shader=VS, fragment_shader=FS)
        self.dprog = self.ctx.program(vertex_shader=DEPTH_VS, fragment_shader=DEPTH_FS)
        self.gprog = self.ctx.program(vertex_shader=GROUND_VS, fragment_shader=GROUND_FS)
        self.shadow_tex = self.ctx.depth_texture((SHADOW, SHADOW))
        self.shadow_tex.compare_func = ""
        self.shadow_tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self.shadow_fbo = self.ctx.framebuffer(depth_attachment=self.shadow_tex)
        self.meshes = {}            # key -> (vbo, vao, dvao, n)
        self._dead = []             # keys of parts that were garbage-collected: freed at the next frame
        self._watched = set()
        self.size = None
        sp, sn = uv_sphere(48)
        self.sphere = self._upload(("sphere",), sp, sn)
        disc = self._disc()
        self.ground_vbo = self.ctx.buffer(disc.tobytes())
        self.ground_vao = self.ctx.vertex_array(self.gprog, [(self.ground_vbo, "3f", "in_p")])
        self.ms = 0.0
        # sketch look
        self.sprog = self.ctx.program(vertex_shader=VS, fragment_shader=SKETCH_FS)
        self.iprog = self.ctx.program(vertex_shader=QUAD_VS, fragment_shader=INK_FS)
        self.gsprog = self.ctx.program(vertex_shader=GROUND_VS, fragment_shader=GROUND_SKETCH_FS)
        quad = np.array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1], np.float32)
        self.quad_vbo = self.ctx.buffer(quad.tobytes())
        self.quad_vao = self.ctx.vertex_array(self.iprog, [(self.quad_vbo, "2f", "in_p")])
        self.gs_vao = self.ctx.vertex_array(self.gsprog, [(self.ground_vbo, "3f", "in_p")])
        self.svaos = {}             # mesh key -> vao for the sketch program
        self.ssize = None
        self.t0 = time.perf_counter()

    def render_sketch(self, scene: dict, W: int, H: int) -> bytes:
        """Flat pastel bands + boiling hand-drawn ink outlines (see SKETCH_FS / INK_FS)."""
        t0 = time.perf_counter()
        ctx = self.ctx
        self._release_dead()
        self._sketch_targets(W, H)
        D, R = scene["D"], scene["R"]
        near, far = max(D - 2.6 * R, D * 0.02), D + 2.6 * R
        P = perspective(W, H, scene["f"], scene["cx"], scene["cy"], D, near, far)
        Lm = look_ortho(scene["light_view"], R)
        items = scene["items"]
        # shadow map
        self.shadow_fbo.use()
        self.shadow_fbo.clear(depth=1.0)
        ctx.enable(moderngl.DEPTH_TEST)
        ctx.disable(moderngl.BLEND | moderngl.CULL_FACE)
        for it in items:
            if it["opac"] < 0.6:
                continue
            m = self.mesh_for(it["part"])
            self.dprog["u_mvl"].write(gl_bytes(Lm @ it["mv"]))
            m[2].render(moderngl.TRIANGLES, vertices=m[3])
        # pass 1: toon colour + normals/ids
        self.s_fbo.use()
        ctx.viewport = (0, 0, W, H)
        self.s_fbo.clear(0.0, 0.0, 0.0, 0.0, depth=1.0)
        ctx.front_face = "cw"
        self.shadow_tex.use(0)
        if scene["ground_vis"] > 0.01:   # the flat floor shadow, colour only (it draws no outline)
            self.s_gfbo.use()
            g = self.gsprog
            g["u_proj"].write(gl_bytes(P))
            g["u_light"].write(gl_bytes(Lm))
            g["u_view"].write(gl_bytes(scene["world_to_view"] @ mat4(None, scene["ground_c"], 1.8 * R)))
            g["u_center"].value = (0.0, 0.0)
            g["u_R"].value = 1.0 / 1.8
            g["u_vis"].value = float(scene["ground_vis"])
            g["u_shadow"].value = 0
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.ONE, moderngl.ONE_MINUS_SRC_ALPHA)
            ctx.depth_mask = False
            self.gs_vao.render(moderngl.TRIANGLES)
            ctx.depth_mask = True
            self.s_fbo.use()
        sp = self.sprog
        sp["u_proj"].write(gl_bytes(P))
        sp["u_light"].write(gl_bytes(Lm))
        sp["u_eye"].value = float(D)
        sp["u_key"].value = tuple(float(x) for x in scene["key"])
        sp["u_shadow"].value = 0
        sp["u_hatch"].value = 1.0 if scene.get("hatch") else 0.0
        ctx.disable(moderngl.BLEND)   # ids and normals must not blend
        order = [it for it in items if it["opac"] >= 0.99] + \
            sorted((it for it in items if it["opac"] < 0.99), key=lambda it: it["mv"][2, 3])
        for k, it in enumerate(order):
            vao, n = self._svao(it["part"])
            mv = it["mv"]
            sp["u_mv"].write(gl_bytes(mv))
            sp["u_nm"].write(np.asarray(np.linalg.inv(mv[:3, :3]).T, np.float32).T.copy().tobytes())
            sp["u_base"].value = tuple(float(x) for x in it["rgb"])
            sp["u_mat"].value = (float(it["rough"]), float(it["metal"]), float(it["opac"]), float(it["coat"]))
            sp["u_emit"].value = float(it["emit"])
            sp["u_id"].value = float(1 + it["part"].i % 250)
            vao.render(moderngl.TRIANGLES, vertices=n)
        ctx.front_face = "ccw"
        # pass 2: ink
        self.s_ofbo.use()
        ctx.viewport = (0, 0, W, H)
        self.s_ofbo.clear(0.0, 0.0, 0.0, 0.0)
        ctx.disable(moderngl.DEPTH_TEST | moderngl.BLEND)
        self.s_col.use(1)
        self.s_info.use(2)
        self.s_depth.use(3)
        ip = self.iprog
        ip["u_col"].value, ip["u_info"].value, ip["u_depth"].value = 1, 2, 3
        ip["u_texel"].value = (1.0 / W, 1.0 / H)
        ip["u_time"].value = float(scene.get("t", time.perf_counter() - self.t0))
        ip["u_w"].value = float(scene.get("ink_w", 1.4))
        ip["u_near"].value, ip["u_far"].value = float(near), float(far)
        ip["u_ink"].value = (0.11, 0.12, 0.22)
        self.quad_vao.render(moderngl.TRIANGLES)
        ctx.enable(moderngl.DEPTH_TEST)
        data = self.s_ofbo.read(components=4, alignment=1)
        self.ms = 0.8 * self.ms + 0.2 * (time.perf_counter() - t0) * 1000
        return data

    @staticmethod
    def _disc(n=64):
        a = np.linspace(0, 2 * math.pi, n + 1)
        pts = []
        for i in range(n):
            pts += [(0, 0, 0), (math.cos(a[i]), 0, math.sin(a[i])), (math.cos(a[i + 1]), 0, math.sin(a[i + 1]))]
        return np.array(pts, np.float32)

    def _upload(self, key, P, N):
        data = np.concatenate([P, N], 1).astype(np.float32)
        vbo = self.ctx.buffer(data.tobytes())
        vao = self.ctx.vertex_array(self.prog, [(vbo, "3f 3f", "in_p", "in_n")])
        dvao = self.ctx.vertex_array(self.dprog, [(vbo, "3f 12x", "in_p")])
        self.meshes[key] = (vbo, vao, dvao, len(P))
        return self.meshes[key]

    def _svao(self, part):
        m = self.mesh_for(part)
        key = id(m[0])
        v = self.svaos.get(key)
        if v is None or v[0] is not m[0]:
            v = (m[0], self.ctx.vertex_array(self.sprog, [(m[0], "3f 3f", "in_p", "in_n")]))
            self.svaos[key] = v
        return v[1], m[3]

    def _sketch_targets(self, W, H):
        if self.ssize == (W, H):
            return
        for name in ("s_col", "s_info", "s_depth", "s_fbo", "s_gfbo", "s_out", "s_ofbo"):
            o = getattr(self, name, None)
            if o is not None:
                o.release()
        ctx = self.ctx
        self.s_col = ctx.texture((W, H), 4)
        self.s_info = ctx.texture((W, H), 4, dtype="f2")
        self.s_depth = ctx.depth_texture((W, H))
        for t in (self.s_col, self.s_info, self.s_depth):
            t.filter = (moderngl.NEAREST, moderngl.NEAREST)
            t.repeat_x = t.repeat_y = False
        self.s_depth.compare_func = ""
        self.s_fbo = ctx.framebuffer(color_attachments=[self.s_col, self.s_info], depth_attachment=self.s_depth)
        self.s_gfbo = ctx.framebuffer(color_attachments=[self.s_col])
        self.s_out = ctx.renderbuffer((W, H), 4)
        self.s_ofbo = ctx.framebuffer(color_attachments=[self.s_out])
        self.ssize = (W, H)

    def _watch(self, part, key):
        """Free this mesh when its part goes away (GL objects are released on this thread, at the next frame)."""
        if key in self._watched:
            return
        self._watched.add(key)
        weakref.finalize(part, self._dead.append, key)

    def _release_dead(self):
        while self._dead:
            key = self._dead.pop()
            self._watched.discard(key)
            hit = self.meshes.pop(key, None)
            if hit:
                vbo, vao, dvao, _ = hit
                for o in (vao, dvao, vbo):
                    o.release()

    def mesh_for(self, part):
        """The part's GPU mesh, built once per (part, geometry) and kept until the part is gone."""
        if part.kind == "ball":
            return self.sphere
        if part.kind == "loop":
            key = ("loop", id(part), id(part.loop))
            if key not in self.meshes:
                P, N = tube_loop(part.loop, max(part.tube, 1e-4))
                self._upload(key, P, N)
                self._watch(part, key)
            return self.meshes[key]
        key = ("mesh", id(part), id(part.V), id(part.F))
        if key not in self.meshes:
            ang = 55.0 if part.shape in ("sphere", "capsule", "torus", "pipe", "spring", "blob", "surface", "lathe") \
                else 35.0
            P, N = crease_normals(part.V, part.F, ang)
            self._upload(key, P, N)
            self._watch(part, key)
        return self.meshes[key]

    def forget(self, parts):
        """Free GPU meshes of parts no longer in use (a figure was erased)."""
        ids = {id(p) for p in parts}
        for k in [k for k in self.meshes if len(k) > 1 and k[1] in ids]:
            vbo, vao, dvao, _ = self.meshes.pop(k)
            for o in (vao, dvao, vbo):
                o.release()

    def _targets(self, W, H):
        if self.size == (W, H):
            return
        for name in ("ms_fbo", "rs_fbo"):
            fb = getattr(self, name, None)
            if fb is not None:
                for a in list(fb.color_attachments) + ([fb.depth_attachment] if fb.depth_attachment else []):
                    a.release()
                fb.release()
        samples = min(SAMPLES, self.ctx.max_samples)
        self.ms_fbo = self.ctx.framebuffer(color_attachments=[self.ctx.renderbuffer((W, H), 4, samples=samples)],
                                           depth_attachment=self.ctx.depth_renderbuffer((W, H), samples=samples))
        self.rs_fbo = self.ctx.framebuffer(color_attachments=[self.ctx.renderbuffer((W, H), 4)])
        self.size = (W, H)

    def render(self, scene: dict, W: int, H: int) -> bytes:
        """scene: from Figure.gl_scene(). Returns premultiplied RGBA bytes, rows top-down."""
        if scene.get("look") == "sketch":
            return self.render_sketch(scene, W, H)
        t0 = time.perf_counter()
        ctx = self.ctx
        self._release_dead()
        self._targets(W, H)
        D, R = scene["D"], scene["R"]
        near, far = max(D - 2.6 * R, D * 0.02), D + 2.6 * R
        P = perspective(W, H, scene["f"], scene["cx"], scene["cy"], D, near, far)
        Lv = scene["light_view"]
        Lm = look_ortho(Lv, R)
        items = scene["items"]
        # ---- shadow pass
        self.shadow_fbo.use()
        self.shadow_fbo.clear(depth=1.0)
        ctx.enable(moderngl.DEPTH_TEST)
        ctx.disable(moderngl.BLEND | moderngl.CULL_FACE)
        for it in items:
            if it["opac"] < 0.6:
                continue
            m = self.mesh_for(it["part"])
            self.dprog["u_mvl"].write(gl_bytes(Lm @ it["mv"]))
            m[2].render(moderngl.TRIANGLES, vertices=m[3])
        # ---- main pass
        self.ms_fbo.use()
        ctx.viewport = (0, 0, W, H)
        self.ms_fbo.clear(0.0, 0.0, 0.0, 0.0, depth=1.0)
        ctx.front_face = "cw"   # the flipped projection mirrors winding
        self.shadow_tex.use(0)
        # ground first (no depth write): the shadow catcher under everything
        if scene["ground_vis"] > 0.01:
            g = self.gprog
            g["u_proj"].write(gl_bytes(P))
            g["u_light"].write(gl_bytes(Lm))
            g["u_view"].write(gl_bytes(scene["world_to_view"] @ mat4(None, scene["ground_c"], 1.8 * R)))
            g["u_center"].value = (0.0, 0.0)
            g["u_R"].value = 1.0 / 1.8
            g["u_vis"].value = float(scene["ground_vis"])
            g["u_shadow"].value = 0
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.ONE, moderngl.ONE_MINUS_SRC_ALPHA)
            ctx.depth_mask = False
            self.ground_vao.render(moderngl.TRIANGLES)
            ctx.depth_mask = True
        p = self.prog
        p["u_proj"].write(gl_bytes(P))
        p["u_light"].write(gl_bytes(Lm))
        p["u_eye"].value = float(D)
        for k, v in (("u_key", scene["key"]), ("u_fill", scene["fill"]), ("u_rim", scene["rim"]),
                     ("u_rim_tint", scene["rim_tint"]), ("u_c", scene["C"])):
            p[k].value = tuple(float(x) for x in v)
        p["u_vinv"].write(np.asarray(scene["vinv"], np.float32).T.copy().tobytes())
        p["u_floor"].value = float(scene["floor"])
        p["u_R"].value = float(R)
        p["u_shadow"].value = 0
        opaque = [it for it in items if it["opac"] >= 0.99]
        glass = sorted((it for it in items if it["opac"] < 0.99), key=lambda it: it["mv"][2, 3])   # far first
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = (moderngl.ONE, moderngl.ONE_MINUS_SRC_ALPHA)
        def draw(it):
            m = self.mesh_for(it["part"])
            mv = it["mv"]
            nm = np.linalg.inv(mv[:3, :3]).T
            p["u_mv"].write(gl_bytes(mv))
            p["u_nm"].write(np.asarray(nm, np.float32).T.copy().tobytes())
            p["u_base"].value = tuple(float(x) for x in it["rgb"])
            p["u_mat"].value = (float(it["rough"]), float(it["metal"]), float(it["opac"]), float(it["coat"]))
            p["u_emit"].value = float(it["emit"])
            p["u_cut"].value = 1.0 if it["cut"] else 0.0
            m[1].render(moderngl.TRIANGLES, vertices=m[3])

        ctx.depth_mask = True
        for it in opaque:
            draw(it)
        # see-through parts, far ones first, each with its back faces before its front faces
        ctx.depth_mask = False
        ctx.enable(moderngl.CULL_FACE)
        for it in glass:
            for side in ("front", "back"):   # cull front (draw the back), then cull back (draw the front)
                ctx.cull_face = side
                draw(it)
        ctx.disable(moderngl.CULL_FACE)
        ctx.depth_mask = True
        ctx.front_face = "ccw"
        ctx.copy_framebuffer(self.rs_fbo, self.ms_fbo)
        data = self.rs_fbo.read(components=4, alignment=1)
        self.ms = 0.8 * self.ms + 0.2 * (time.perf_counter() - t0) * 1000
        return data
