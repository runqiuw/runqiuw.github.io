"""Build the desk 奶蛙 (Milky Frog) figure in a separate review blend.

blender -b --python bin/room_milkyfrog_figure.py -- --out <review.blend> [--preview <dir>]
Then append it with room_model_assets.py --assets milkyfrog_figure and meshopt its GLB.
Original geometry in the pose of the official 「惊鸿一瞥」 picture (milkyfrog.com/design): standing,
both hands on the belly. The trunk's front and back follow the site's side view, its widths and the
arms, legs and belly patch were fitted to the picture's outline (REFERENCE is that camera, so the
`reference` preview lines up with it). Everything is one smoothly blended signed-distance field meshed
with OpenVDB; normals come from the field, colours and the warm crease shading are vertex colours.
"""
import argparse
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bmesh
import bpy
import numpy as np
import openvdb as vdb
from mathutils import Vector
from mathutils.bvhtree import BVHTree

parser = argparse.ArgumentParser()
parser.add_argument('--out', required=True, type=Path)
parser.add_argument('--preview', type=Path)
parser.add_argument('--views', nargs='+', default=['reference', 'front', 'three-quarter', 'side', 'back'])
args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

c = bpy.data.collections.new('asset_milkyfrog_figure')
scene.collection.children.link(c)
c.asset_mark()
c.asset_data.description = ('Original 奶蛙 (Milky Frog) vinyl figure, about 85 mm tall, standing with both hands on its big '
                            'belly: one smooth pear-shaped yellow body with no neck, a small beaked mouth, bulging green eyes '
                            'with black pupils, a cream belly patch, and hands and three-toed feet fading to olive.')
c['catalog'] = 'Room/Collectibles'
c['mount'] = 'desk'

HEIGHT_M = .085
TRIANGLES = 20000
# Skin runs from lemon at the head to a warmer yellow at the hips and orange at the ankles.
HEAD, HIPS, SHIN = '#f9cf4c', '#f7b03a', '#dc8b22'
BELLY_TOP, BELLY_LOW = '#e9ce94', '#e6bd78'
HAND, FOOT, TOE = '#7a6131', '#9a6b2a', '#5b4a20'
GREEN, HALO, PUPIL, MOUTH, FOLD = '#84bd7a', '#c4ddb8', '#0d0d0c', '#4a2f17', '#8a5a1e'


def rgb(h):
    return np.array([int(h[i:i+2], 16)/255 for i in (1, 3, 5)])


def smooth(e0, e1, x):
    t = np.clip((x-e0)/(e1-e0), 0, 1)
    return t*t*(3-2*t)


def pchip(x, y, at):
    """Shape-preserving cubic Hermite interpolation."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    h, s = np.diff(x), np.diff(y)/np.diff(x)
    m = np.zeros_like(y)
    m[0], m[-1] = s[0], s[-1]
    both = s[:-1]*s[1:] > 0
    m[1:-1][both] = 2*s[:-1][both]*s[1:][both]/(s[:-1][both]+s[1:][both])
    i = np.clip(np.searchsorted(x, at)-1, 0, len(x)-2)
    t = (at-x[i])/h[i]
    return ((2*t**3-3*t*t+1)*y[i]+(t**3-2*t*t+t)*h[i]*m[i]
            + (3*t*t-2*t**3)*y[i+1]+(t**3-t*t)*h[i]*m[i+1])


# ---------- trunk: height, front, back (units: the figure is 10 tall, facing -Y) ----------
PROFILE = np.array([
    (2.72, -.28, -.28), (2.82, -1.09, .52), (2.99, -1.38, .94), (3.32, -1.76, 1.41), (3.66, -2.00, 1.70),
    (3.99, -2.14, 1.89), (4.50, -2.26, 2.08), (5.00, -2.28, 2.13), (5.50, -2.17, 2.11), (6.00, -1.955, 2.02),
    (6.50, -1.68, 1.91), (7.00, -1.355, 1.79), (7.35, -1.12, 1.69), (7.68, -.95, 1.575), (7.93, -.905, 1.47),
    (8.18, -.965, 1.35), (8.35, -1.05, 1.27), (8.52, -1.19, 1.19), (8.64, -1.30, 1.14), (8.74, -1.385, 1.10),
    (8.85, -1.365, 1.05), (9.02, -1.32, .975), (9.19, -1.275, .905), (9.36, -1.21, .82), (9.52, -1.13, .73),
    (9.69, -1.00, .60), (9.86, -.79, .39), (9.94, -.60, .21), (10.01, -.17, -.17),
])
# Half-width over half-depth: broad at the belly, slightly narrower than deep at the head.
ASPECT = np.array([(2.7, 1.30), (3.4, 1.30), (4.1, 1.25), (4.9, 1.20), (5.7, 1.165), (6.5, 1.13), (7.2, 1.12),
                   (7.8, 1.07), (8.4, .97), (9.0, .93), (9.5, .93), (10.1, .95)])
above = np.maximum(PROFILE[:, 0]-8.74, 0)
PROFILE[:, 0] -= above*.10
LEAN = .058   # the picture leans about 3° further forward than the side view
Z0, Z1 = PROFILE[0, 0], PROFILE[-1, 0]
ZS = np.linspace(Z0, Z1, 2049)


def soften(v, sigma):
    # Take the measuring steps out of the outline; squared radii are linear at the poles, so
    # reflecting about them keeps the caps round.
    dz = ZS[1]-ZS[0]
    n = int(4*sigma/dz)
    k = np.exp(-.5*(np.arange(-n, n+1)*dz/sigma)**2)
    pad = np.r_[2*v[0]-v[n:0:-1], v, 2*v[-1]-v[-2:-n-2:-1]]
    return np.convolve(pad, k/k.sum(), 'valid')


depth2 = pchip(PROFILE[:, 0], ((PROFILE[:, 2]-PROFILE[:, 1])/2)**2, ZS)
centre = pchip(PROFILE[:, 0], (PROFILE[:, 2]+PROFILE[:, 1])/2, ZS)
# The muzzle keeps its beak at the front; everything else is smoothed harder.
front = centre-np.sqrt(np.maximum(depth2, 0))
depth2, centre = soften(depth2, .17), soften(centre, .17)
beak = (front-(centre-np.sqrt(np.maximum(depth2, 0))))*np.exp(-.5*((ZS-8.62)/.20)**4)
beak = np.convolve(beak, np.full(41, 1/41), 'same')
centre = centre-LEAN*np.maximum(ZS-3, 0)
aspect2 = soften(pchip(ASPECT[:, 0], ASPECT[:, 1], ZS), .3)**2
width2 = depth2*aspect2
SLOPE0, SLOPE1 = (depth2[8]-depth2[0])/(ZS[8]-ZS[0]), (depth2[-1]-depth2[-9])/(ZS[-1]-ZS[-9])


def sections(z):
    d2 = np.interp(z, ZS, depth2)+np.minimum(z-Z0, 0)*SLOPE0+np.maximum(z-Z1, 0)*SLOPE1
    return d2, np.interp(z, ZS, aspect2), np.interp(z, ZS, centre)


def trunk_field(p):
    x, y, z = np.moveaxis(p, -1, 0)
    d2, a2, cy = sections(z)
    # The beak moves the front of the section out or in, fading towards the cheeks.
    y = y-np.interp(z, ZS, beak)*np.exp(-(x/.78)**4)*smooth(.1, -.7, y-cy)
    return x*x/a2+(y-cy)**2-d2


def trunk_sdf(p, e=.01):
    # First-order distance: the implicit field over its gradient length.
    f = trunk_field(p)
    g = [trunk_field(p+np.eye(3)[i]*e)-trunk_field(p-np.eye(3)[i]*e) for i in range(3)]
    return f/np.maximum(np.sqrt(sum(q*q for q in g))/(2*e), .35)


def on_trunk(angle, z, off=0.):
    """Point `off` outside the trunk at a height and an angle from the front (degrees, + = its left)."""
    a = math.radians(angle)
    d2, a2, cy = sections(np.array(float(z)))
    w, d = math.sqrt(d2*a2), math.sqrt(d2)
    n = np.array((math.sin(a)/w, -math.cos(a)/d, 0))
    return np.array((w*math.sin(a), float(cy)-d*math.cos(a), z))+n/np.linalg.norm(n)*off


# ---------- limbs, modelled on the figure's left (+X) and mirrored ----------
def spline(points, n=7):
    """Catmull-Rom through (x, y, z, radius) joints, returned as a dense polyline."""
    q = np.array(points, float)
    q = np.vstack([2*q[0]-q[1], q, 2*q[-1]-q[-2]])
    out = []
    for i in range(1, len(q)-2):
        for t in np.linspace(0, 1, n, endpoint=False):
            out.append(.5*(2*q[i]+(q[i+1]-q[i-1])*t+(2*q[i-1]-5*q[i]+4*q[i+1]-q[i+2])*t*t
                           + (3*q[i]-q[i-1]-3*q[i+1]+q[i+2])*t**3))
    return np.array(out+[q[-2]])


FAR = .8   # beyond this the blends no longer reach, so the exact distance does not matter


def tube(p, line, want_t=False):
    if not want_t:
        pad = line[:, 3].max()+FAR
        near = np.all((p > line[:, :3].min(0)-pad) & (p < line[:, :3].max(0)+pad), axis=-1)
        if not near.all():
            out = np.full(p.shape[:-1], FAR)
            if near.any():
                out[near] = tube(p[near], line)
            return out
    best, at = np.full(p.shape[:-1], 1e9), np.zeros(p.shape[:-1])
    for i, (a, b) in enumerate(zip(line, line[1:])):
        ba = b[:3]-a[:3]
        t = np.clip(((p-a[:3])@ba)/(ba@ba), 0, 1)
        d = np.linalg.norm(p-(a[:3]+t[..., None]*ba), axis=-1)-(a[3]+(b[3]-a[3])*t)
        near = d < best
        best = np.where(near, d, best)
        at = np.where(near, (i+t)/(len(line)-1), at)
    return (best, at) if want_t else best


def ellipsoid(q, r):
    q = q/np.array(r)
    k0 = np.linalg.norm(q, axis=-1)
    k1 = np.linalg.norm(q/np.array(r), axis=-1)
    return k0*(k0-1)/np.maximum(k1, 1e-6)


def smin(a, b, k):
    h = np.clip(.5+.5*(b-a)/k, 0, 1)
    return b*(1-h)+a*h-k*h*(1-h)


def lay(joints):
    """Joints given on the belly as (angle, height, offset, radius)."""
    return [(*on_trunk(a, z, off), r) for a, z, off, r in joints]


ARM = spline([(1.00, .05, 7.25, .60), (1.47, -.17, 6.92, .62), (1.87, -.47, 6.42, .67), (2.27, -.84, 5.92, .60),
              (1.94, -1.34, 5.61, .53), (1.56, -1.72, 5.40, .455), (1.27, -2.05, 5.22, .36), (1.08, -2.24, 5.16, .33)])
PALM_AT = on_trunk(22, 5.12, .15)
FINGERS = [spline(lay(f), 6) for f in (
    [(27, 5.28, .20, .16), (21.5, 5.47, .20, .145), (16, 5.61, .15, .135)],     # thumb
    [(22, 5.24, .17, .15), (13, 5.27, .17, .135), (5.5, 5.25, .12, .125)],
    [(22, 5.08, .17, .15), (13, 5.02, .17, .135), (5.5, 4.98, .12, .125)],
    [(23, 4.93, .17, .15), (16, 4.80, .17, .135), (9.5, 4.72, .12, .12)])]
FLOOR = .24   # the sole; the picture stands on shorter feet than the side view
LEG = spline([(1.40, -.12, 3.25, .78), (1.50, -.12, 2.42, .635), (1.55, -.03, 1.96, .535), (1.58, .07, 1.54, .40),
              (1.61, .16, 1.17, .265), (1.62, .21, .93, .20), (1.62, .22, .70, .22)])
ANKLE, SPLAY = np.array((1.62, .22)), math.radians(20)


def palm_space(p):
    d2, a2, cy = sections(np.array(PALM_AT[2]))
    n = np.array((PALM_AT[0]/a2, PALM_AT[1]-cy, 0))
    n /= np.linalg.norm(n)
    q = p-PALM_AT
    return np.stack((q@np.array((-n[1], n[0], 0)), q@n, q[..., 2]), -1)


def foot_space(p):
    s, k = math.sin(SPLAY), math.cos(SPLAY)
    x, y = p[..., 0]-ANKLE[0], p[..., 1]-ANKLE[1]
    return np.stack((k*x+s*y, s*x-k*y, p[..., 2]-FLOOR), -1)   # across (outward), forward, up


def hand_sdf(p):
    d = ellipsoid(palm_space(p), (.44, .20, .36))
    for i, f in enumerate(FINGERS):
        t = tube(p, f)
        d = smin(d, t, .10) if i == 0 else smin(d, t, .06)
    return d


def arm_sdf(p):
    return smin(tube(p, ARM), hand_sdf(p), .16)


def foot_sdf(p):
    q = foot_space(p)
    d = ellipsoid(q-np.array((0, -.04, .27)), (.36, .40, .29))
    d = smin(d, tube(q, np.array([(0, .02, .42, .24), (0, .45, .31, .29), (0, .92, .22, .27)])), .20)
    toes = None
    for u, v, r in ((-.35, 1.16, .205), (.0, 1.28, .215), (.36, 1.15, .21)):
        t = tube(q, np.array([(u*.7, .55, .22, .22), (u, v, .185, r)]))
        toes = t if toes is None else smin(toes, t, .075)
    return smin(d, toes, .14)


def leg_sdf(p):
    return smin(tube(p, LEG), foot_sdf(p), .16)


CREASE = np.array([(1.60, -1.00, 6.92, 0), (1.80, -1.06, 6.55, 0), (1.98, -1.12, 6.20, 0)])   # armpit fold, on the chest


def crease(p):
    return tube(p, CREASE)


def sdf(p):
    p = np.stack((np.abs(p[..., 0]), p[..., 1], p[..., 2]), -1)
    # The arm grows out of the shoulder but only rests on the belly, which leaves the armpit crease.
    k = .04+.60*smooth(6.75, 7.55, p[..., 2])
    d = smin(trunk_sdf(p)+.17*np.exp(-(crease(p)/.15)**2), arm_sdf(p), k)
    d = smin(d, leg_sdf(p), .13)
    return -smin(-d, p[..., 2]-FLOOR, .05)   # flat soles with a soft edge


# ---------- mesh the field with OpenVDB (half, then mirrored) ----------
VOX = .036
nx, lo, hi = 96, np.array((0, -3.25, -.15)), np.array((0, 2.45, 10.2))
ny, nz = (np.ceil((hi-lo)[1:]/VOX).astype(int)+1)
yy, zz = np.meshgrid(lo[1]+np.arange(ny)*VOX, lo[2]+np.arange(nz)*VOX, indexing='ij')
with ThreadPoolExecutor(6) as pool:   # numpy releases the GIL
    half = np.stack(list(pool.map(
        lambda i: sdf(np.stack([np.full_like(yy, i*VOX), yy, zz], -1)).astype(np.float32), range(nx))))
field = np.concatenate((half[:0:-1], half))
origin = np.array((-(nx-1)*VOX, lo[1], lo[2]))
g = vdb.FloatGrid(1.0)
g.copyFromArray(field)
pts, quads = g.convertToQuads(0.0)
me = bpy.data.meshes.new('Milky frog')
me.from_pydata([tuple(v) for v in pts*VOX+origin], [], [tuple(q) for q in quads])
me.validate()
frog = bpy.data.objects.new('milkyfrog_figure', me)
c.objects.link(frog)
bm = bmesh.new(); bm.from_mesh(me)
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
bm.to_mesh(me); bm.free()
bpy.context.view_layer.objects.active = frog
frog.select_set(True)
co = np.array([v.co[:] for v in me.vertices])
detail = np.maximum(smooth(.62, .40, np.linalg.norm(np.stack((np.abs(co[:, 0])-.72, co[:, 1]+1.35, co[:, 2]-9.2), -1), axis=-1)),
                    smooth(.75, .45, np.linalg.norm(np.stack((np.abs(co[:, 0])-.75, co[:, 1]+2.5, co[:, 2]-5.2), -1), axis=-1)))
detail = np.maximum(detail, smooth(.35, .15, crease(np.stack((np.abs(co[:, 0]), co[:, 1], co[:, 2]), -1))))
detail = np.maximum(detail, .6*smooth(.75, .55, co[:, 2]))
group = frog.vertex_groups.new(name='Simplify')
for w in range(11):
    pick = np.nonzero(np.round((1-detail)*10) == w)[0]
    if len(pick):
        group.add(pick.tolist(), max(.03, .1*w), 'REPLACE')
m = frog.modifiers.new('Decimate', 'DECIMATE')
m.vertex_group, m.vertex_group_factor = group.name, 1.
m.ratio = min(1, TRIANGLES*.93/len(me.polygons)/2)
m.use_collapse_triangulate = True
bpy.ops.object.modifier_apply(modifier=m.name)


def gradient(p, e=.012):
    n = np.stack([sdf(p+np.eye(3)[i]*e)-sdf(p-np.eye(3)[i]*e) for i in range(3)], -1)
    return n/np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-9)


co = np.array([v.co[:] for v in me.vertices])
for _ in range(2):   # back onto the surface after the simplifier
    co = co-gradient(co)*np.clip(sdf(co), -.03, .03)[:, None]

# ---------- belly patch: half-angle over height, cut into the mesh for a clean edge ----------
PATCH = np.array([(4.05, 0), (4.25, 42), (4.6, 64), (5.3, 75), (6.2, 58), (6.5, 48), (6.78, 37), (7.05, 22), (7.22, 0)])


def limb_sdf(p):
    q = np.stack((np.abs(p[..., 0]), p[..., 1], p[..., 2]), -1)
    return np.minimum(arm_sdf(q), leg_sdf(q))


def belly_edge(p):
    x, y, z = np.moveaxis(p, -1, 0)
    d2, a2, cy = sections(z)
    angle = np.degrees(np.arctan2(np.abs(x)/np.sqrt(a2), cy-y))
    reach = np.sqrt(np.maximum(pchip(PATCH[:, 0], PATCH[:, 1]**2, np.clip(z, PATCH[0, 0], PATCH[-1, 0])), 0))
    outside = np.maximum(PATCH[0, 0]-z, z-PATCH[-1, 0])
    return np.maximum(np.maximum((angle-reach)/40, outside), trunk_sdf(p)-limb_sdf(p))


edge = belly_edge(co)
me.calc_loop_triangles()
triangles = [tuple(t.vertices) for t in me.loop_triangles]
faces, cream = [], []
# Bisect every mesh edge that crosses the outline.
pairs = np.array(sorted({(min(a, b), max(a, b)) for t in triangles for a, b in zip(t, t[1:]+t[:1])
                         if (edge[a] < 0) != (edge[b] < 0)}))
flip = edge[pairs[:, 0]] >= 0
inner, outer = co[np.where(flip, pairs[:, 1], pairs[:, 0])], co[np.where(flip, pairs[:, 0], pairs[:, 1])]
for _ in range(8):
    mid = (inner+outer)*.5
    within = (belly_edge(mid) < 0)[:, None]
    inner, outer = np.where(within, mid, inner), np.where(within, outer, mid)
cuts = {(int(a), int(b)): len(co)+i for i, (a, b) in enumerate(pairs)}

for tri in triangles:
    inside = [edge[i] < 0 for i in tri]
    if all(inside) or not any(inside):
        faces.append(tri)
        cream.append(inside[0])
        continue
    parts = {True: [], False: []}
    for k, a in enumerate(tri):
        b = tri[(k+1) % 3]
        parts[inside[k]].append(a)
        if inside[k] != inside[(k+1) % 3]:
            i = cuts[min(a, b), max(a, b)]
            parts[True].append(i)
            parts[False].append(i)
    for is_cream, polygon in parts.items():
        for k in range(1, len(polygon)-1):
            faces.append((polygon[0], polygon[k], polygon[k+1]))
            cream.append(is_cream)

co = np.vstack((co, (inner+outer)*.5))
skin = bpy.data.meshes.new('Painted skin')
skin.from_pydata([tuple(v) for v in co], [], faces)
frog.data = skin
bpy.data.meshes.remove(me)
normals = gradient(co)


# ---------- eyes: a green ball around a black pupil, one mesh each so the edges stay crisp ----------
def eye(centre, look, radius, pupil=29):
    look = np.array(look, float)/np.linalg.norm(look)
    side = np.cross((0, 0, 1), look); side /= np.linalg.norm(side)
    up = np.cross(look, side)
    rings, seg = [0, 10, 20, pupil, pupil+1.5, pupil+8, 46, 56, 68, 82, 98, 116], 36
    verts, polys, tones = [tuple(np.array(centre)+look*radius)], [], []
    for a in rings[1:]:
        for j in range(seg):
            t = 2*math.pi*j/seg
            d = look*math.cos(math.radians(a))+(side*math.cos(t)+up*math.sin(t))*math.sin(math.radians(a))
            verts.append(tuple(np.array(centre)+d*radius))
    tone = [PUPIL if a <= pupil else None for a in rings]
    green = [rgb(tone[i]) if tone[i] else rgb(HALO)*(1-m_)+rgb(GREEN)*m_
             for i, a in enumerate(rings) for m_ in (float(smooth(pupil+2, 62, a)),)]
    for j in range(seg):
        k = (j+1) % seg
        polys.append((0, 1+j, 1+k)); tones.append((green[0], green[1], green[1]))
        for r in range(len(rings)-2):
            a, b = 1+r*seg, 1+(r+1)*seg
            polys.append((a+j, b+j, b+k, a+k)); tones.append((green[r+1], green[r+2], green[r+2], green[r+1]))
    mesh = bpy.data.meshes.new('Eye')
    mesh.from_pydata(verts, [], polys)
    o = bpy.data.objects.new('Eye', mesh)
    c.objects.link(o)
    n = [tuple((np.array(v)-np.array(centre))/radius) for v in verts]
    paint(mesh, np.array([q for t in tones for q in t]), n)
    return o


def paint(mesh, corner_rgb, vertex_normals):
    attr = mesh.color_attributes.new(name='Color', type='FLOAT_COLOR', domain='CORNER')
    rgba = np.c_[np.clip(corner_rgb, 0, 1), np.ones(len(corner_rgb))]
    attr.data.foreach_set('color_srgb', rgba.astype(np.float32).ravel())
    mesh.color_attributes.active_color = attr
    for poly in mesh.polygons:
        poly.use_smooth = True
    mesh.normals_split_custom_set_from_vertices([tuple(n) for n in vertex_normals])


def on_skin(x, z):
    """Front skin point at a given x and height."""
    y = np.linspace(-3, 0, 1500)
    d = trunk_sdf(np.stack((np.full_like(y, x), y, np.full_like(y, z)), -1))
    return np.array((x, y[np.argmax(d < 0)], z))


EYE_R, EYE_Z, EYE_X = .315, 9.24, .64
eyes = []
for s, gaze in ((1, 60), (-1, 27)):
    p0 = on_skin(s*EYE_X, EYE_Z)
    n0 = gradient(p0[None])[0]
    a = math.radians(gaze)
    eyes.append(eye(p0-n0*.17, (s*math.sin(a), -math.cos(a), .02), EYE_R))

# ---------- mouth: a thin dark line just under the beak, tapering into both cheeks ----------
lip = [on_skin(x, 8.70+.02*(x/.58)**2)+np.array((0, .006, 0)) for x in np.linspace(-.58, .58, 29)]
curve = bpy.data.curves.new('Mouth', 'CURVE')
curve.dimensions, curve.bevel_depth, curve.bevel_resolution = '3D', .024, 1
spl = curve.splines.new('POLY'); spl.points.add(len(lip)-1)
for j, (pt, q) in enumerate(zip(spl.points, lip)):
    pt.co = (*q, 1)
    pt.radius = .15+.85*math.sin(math.pi*j/(len(lip)-1))**.5
mouth = bpy.data.objects.new('Mouth', curve); c.objects.link(mouth)
bpy.ops.object.select_all(action='DESELECT'); mouth.select_set(True); bpy.context.view_layer.objects.active = mouth
bpy.ops.object.convert(target='MESH')
paint(mouth.data, np.tile(rgb(MOUTH), (len(mouth.data.loops), 1)), [v.normal[:] for v in mouth.data.vertices])

# ---------- skin colour ----------
ax = np.stack((np.abs(co[:, 0]), co[:, 1], co[:, 2]), -1)
z = co[:, 2]
mix = lambda a, b, t: a*(1-t[:, None])+b*t[:, None]
tone = mix(rgb(HIPS)[None], rgb(HEAD)[None], smooth(3.2, 7.2, z))
# warm shade under the chin
tone = mix(tone, rgb(HIPS)[None], .7*np.exp(-((z-8.05)/.55)**2)*smooth(-.2, -.9, co[:, 1]))
tone = mix(tone, rgb(SHIN)[None], smooth(2.7, 1.1, z)*.85)
foot = foot_space(ax)
tone = mix(tone, rgb(FOOT)[None], smooth(.85, .35, foot[:, 2]))
tone = mix(tone, rgb(TOE)[None], smooth(.70, 1.25, foot[:, 1])*smooth(.8, .5, foot[:, 2]))
_, along = tube(ax, ARM, True)
on_arm = arm_sdf(ax) < np.minimum(trunk_sdf(ax)+.02, .1)
tone = mix(tone, rgb(FOLD)[None], .45*np.exp(-(crease(ax)/.10)**2)*smooth(6.95, 6.7, z))
wrist = np.where(on_arm, smooth(.76, .97, along), 0)
wrist = np.where(on_arm & (hand_sdf(ax) < tube(ax, ARM)), 1, wrist)
tone = mix(tone, rgb(HAND)[None], wrist)
patch = mix(rgb(BELLY_LOW)[None], rgb(BELLY_TOP)[None], smooth(4.1, 6.2, z))

# Ambient occlusion tinted warm, as light through vinyl: creases go orange before they go dark.
parts = [frog, *eyes]
bv, bf = [], []
for o in parts:
    base = len(bv)
    bv += [v.co.copy() for v in o.data.vertices]
    bf += [tuple(base+i for i in poly.vertices) for poly in o.data.polygons]
tree = BVHTree.FromPolygons(bv, bf)
rng = np.random.default_rng(3)
i = np.arange(48)+.5
rad, phi = np.sqrt(i/48), np.pi*(1+5**.5)*i
rays = np.stack((rad*np.cos(phi), rad*np.sin(phi), np.sqrt(1-rad**2)), -1)
open_ = np.empty(len(co))
REACH = 2.8
for k, (p, n) in enumerate(zip(co, normals)):
    t = np.cross(n, (0, 0, 1) if abs(n[2]) < .9 else (1, 0, 0)); t /= np.linalg.norm(t)
    d = rays @ np.stack((t, np.cross(n, t), n))
    start, total = Vector(p+n*.02), 0.
    for q in d:
        hit = tree.ray_cast(start, Vector(q), REACH)[3]
        total += 1 if hit is None else (hit/REACH)**.7
    open_[k] = total/len(d)
open_ = .22+.78*open_
shade = np.stack([open_**e for e in (.28, .66, 1.05)], -1)
loops = np.array([l.vertex_index for l in skin.loops])
face_cream = np.repeat(np.array(cream), 3)
corner = np.where(face_cream[:, None], (patch*shade**.6)[loops], (tone*shade)[loops])
paint(skin, corner, normals)

# ---------- join, scale to metres, centre on the base ----------
mat = bpy.data.materials.get('accent') or bpy.data.materials.new('accent')
bpy.ops.object.select_all(action='DESELECT')
for o in c.objects:
    o.select_set(True)
    o.data.materials.clear()
    o.data.materials.append(mat)
bpy.context.view_layer.objects.active = frog
bpy.ops.object.join()
fig = bpy.context.object
P = np.array([v.co[:] for v in fig.data.vertices])
lo_, hi_ = P.min(0), P.max(0)
k = HEIGHT_M/(hi_[2]-lo_[2])
shift = np.array(((lo_[0]+hi_[0])/2, (lo_[1]+hi_[1])/2, lo_[2]))
fig.location, fig.scale = tuple(-shift*k), (k, k, k)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
size = (hi_-lo_)*k
tris = sum(len(p.vertices)-2 for p in fig.data.polygons)
c['license'] = 'Original geometry after the official 奶蛙 design page (milkyfrog.com/design): its pose picture and side view.'
c['calibration'] = json.dumps({'height_m': HEIGHT_M, 'static': True})
print('ASSET milkyfrog_figure size', [round(float(x), 4) for x in size], 'triangles', tris, flush=True)

args.out.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(args.out))

# ---------- optional review renders ----------
if args.preview:
    args.preview.mkdir(parents=True, exist_ok=True)
    pm = bpy.data.materials.new('Preview vinyl')
    pm.use_nodes = True
    bs = next(nd for nd in pm.node_tree.nodes if nd.type == 'BSDF_PRINCIPLED')
    bs.inputs['Roughness'].default_value = .5
    vc = pm.node_tree.nodes.new('ShaderNodeVertexColor'); vc.layer_name = 'Color'
    pm.node_tree.links.new(vc.outputs['Color'], bs.inputs['Base Color'])
    fig.data.materials[0] = pm
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = 16
    scene.cycles.use_denoising = True
    scene.view_settings.view_transform = 'Standard'
    world = bpy.data.worlds.new('Review'); scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get('Background')
    bg.inputs['Color'].default_value = (.95, .96, 1, 1)
    bg.inputs['Strength'].default_value = .62
    target = Vector((0, 0, HEIGHT_M*.5))
    for name, energy, at in (('Key', 1.9, (.30, -.10, .50)), ('Fill', .5, (-.35, -.25, .2)), ('Rim', .5, (.1, .4, .3))):
        light = bpy.data.objects.new(name, bpy.data.lights.new(name, 'SUN'))
        light.data.energy = energy
        light.data.angle = math.radians(38)
        scene.collection.objects.link(light)
        light.rotation_euler = (target-Vector(at)).to_track_quat('-Z', 'Y').to_euler()
    cam = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    scene.collection.objects.link(cam)
    scene.camera = cam
    # The fitted camera of the 359 x 720 picture: azimuth, elevation (degrees), pixels per unit at the
    # target, the target's pixel, distance (units).
    REFERENCE = dict(az=55, el=3.3, scale=72.1, at=(198.5, 351.8), dist=45)
    views = {'front': (0, -.42, .06), 'three-quarter': (.21, -.357, .13), 'side': (.42, 0, .05), 'back': (-.12, .40, .09)}
    for view in args.views:
        if view == 'reference':
            r = REFERENCE
            a, e = math.radians(r['az']), math.radians(r['el'])
            aim = Vector((np.array((0, 0, 5))-shift)*k)
            cam.location = aim+Vector((math.sin(a)*math.cos(e), -math.cos(a)*math.cos(e), math.sin(e)))*r['dist']*k
            cam.data.sensor_fit, cam.data.sensor_height = 'VERTICAL', 24
            cam.data.lens = r['scale']*r['dist']/720*24
            cam.data.shift_x, cam.data.shift_y = (179.5-r['at'][0])/720, (r['at'][1]-360)/720
            scene.render.resolution_x, scene.render.resolution_y = 718, 1440
        else:
            aim, cam.location = target, views[view]
            cam.data.lens, cam.data.shift_x, cam.data.shift_y = 100, 0, 0
            scene.render.resolution_x = scene.render.resolution_y = 700
        scene.render.film_transparent = view == 'reference'
        cam.rotation_euler = (aim-cam.location).to_track_quat('-Z', 'Y').to_euler()
        scene.render.filepath = str(args.preview/f'milkyfrog-{view}.png')
        bpy.ops.render.render(write_still=True)
