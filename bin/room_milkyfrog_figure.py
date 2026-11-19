"""Build the desk 奶蛙 (Milky Frog) figure in a separate review blend.

blender -b --python bin/room_milkyfrog_figure.py -- --out <review.blend> [--preview <dir>]
Then append it with room_model_assets.py --assets milkyfrog_figure and meshopt its GLB.
Original geometry after the official design notes (milkyfrog.com/design: one pear-shaped piece with no
neck, cream-yellow #F8D060 body, green #83CC73 eye rings, black pupils with no whites, hands and feet
fading to dark olive) in the kung-fu stance of zeshentian1's CC0 Meshy model, used for its views only.
The body is a smoothly blended signed-distance field meshed with OpenVDB; colours are vertex colours.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
import openvdb as vdb
from mathutils import Vector

parser = argparse.ArgumentParser()
parser.add_argument('--out', required=True, type=Path)
parser.add_argument('--preview', type=Path)
args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

c = bpy.data.collections.new('asset_milkyfrog_figure')
scene.collection.children.link(c)
c.asset_mark()
c.asset_data.description = ('Original 奶蛙 (Milky Frog) vinyl figure, about 85 mm tall, in a wide kung-fu stance: one soft '
                            'pear-shaped cream-yellow body with no neck, cream belly, bulging green-ringed black eyes, a thin '
                            'smile, one palm pushed forward and one fist at the belly, hands and webbed feet fading to dark olive.')
c['catalog'] = 'Room/Collectibles'
c['mount'] = 'desk'

HEIGHT_M = .085
YELLOW, BELLY, OLIVE = '#f5d580', '#f6e4d3', '#493a25'
GREEN, PUPIL, MOUTH = '#8fbd7d', '#141513', '#a07a64'


def rgb(h):
    return np.array([int(h[i:i+2], 16)/255 for i in (1, 3, 5)])


# ---------- signed-distance primitives (units: the figure is ~10.2 tall, facing -Y) ----------
def ellipsoid(p, c, r):
    q = (p-np.array(c))/np.array(r)
    k0 = np.linalg.norm(q, axis=-1)
    k1 = np.linalg.norm(q/np.array(r), axis=-1)
    return k0*(k0-1)/np.maximum(k1, 1e-6)


def capsule(p, a, b, ra, rb):
    a, b = np.array(a), np.array(b)
    ba = b-a
    t = np.clip(((p-a)@ba)/(ba@ba), 0, 1)
    return np.linalg.norm(p-(a+t[..., None]*ba), axis=-1)-(ra+(rb-ra)*t)


def smin(a, b, k):
    h = np.clip(.5+.5*(b-a)/k, 0, 1)
    return b*(1-h)+a*h-k*h*(1-h)


S = (-1, 1)
# Horizontal sections of the trunk, in sculpt units: height, half-width, front,
# back. The mouth shelf sits above an inset chin; the belly peaks much lower.
SECTIONS = np.array([
    (1.53, 0, .00, .00), (1.87, 1.24, -1.06, 1.19),
    (2.58, 2.05, -1.95, 1.90), (3.42, 2.47, -2.51, 2.31),
    (4.32, 2.56, -2.68, 2.37), (5.40, 2.45, -2.56, 2.23),
    (6.25, 2.17, -2.15, 1.99), (7.02, 1.87, -1.69, 1.74),
    (7.66, 1.58, -1.38, 1.42), (8.01, 1.43, -1.33, 1.23),
    (8.28, 1.34, -1.58, 1.03), (8.54, 1.30, -1.89, .89),
    (8.76, 1.27, -1.91, .77), (9.23, 1.18, -1.82, .55),
    (9.65, .94, -1.59, .26), (9.88, .63, -1.31, -.02),
    (10.02, 0, -.68, -.68),
])
Z = SECTIONS[:, 0]


def section_curve(values):
    # Shape-preserving cubic Hermite interpolation. Squared radii close both
    # poles with round caps; interpolation of the centreline controls the lean.
    slopes = np.diff(values) / np.diff(Z)
    tangent = np.zeros_like(Z)
    tangent[0], tangent[-1] = slopes[0], slopes[-1]
    for i, (a, b) in enumerate(zip(slopes, slopes[1:]), 1):
        if a * b > 0:
            tangent[i] = 2 * a * b / (a + b)
    samples = np.linspace(Z[0], Z[-1], 2049)
    idx = np.clip(np.searchsorted(Z, samples) - 1, 0, len(Z) - 2)
    dz = Z[idx + 1] - Z[idx]
    t = (samples - Z[idx]) / dz
    v = ((2*t**3 - 3*t*t + 1)*values[idx] + (t**3 - 2*t*t + t)*dz*tangent[idx]
         + (3*t*t - 2*t**3)*values[idx+1] + (t**3 - t*t)*dz*tangent[idx+1])
    return samples, v


width2 = section_curve(SECTIONS[:, 1]**2)
depth2 = section_curve(((SECTIONS[:, 3] - SECTIONS[:, 2]) * .5)**2)
centre_y = section_curve((SECTIONS[:, 3] + SECTIONS[:, 2]) * .5)


def body_sdf(p):
    x, y, z = np.moveaxis(p, -1, 0)
    w2 = np.interp(z, *width2)
    d2 = np.interp(z, *depth2)
    cy = np.interp(z, *centre_y)
    r = np.sqrt(x*x + (y-cy)**2 * (w2+.001)/(d2+.001))
    # Extend the squared-radius field through the two poles.
    cap = 4.8*np.maximum(Z[0]-z, 0) + 2.7*np.maximum(z-Z[-1], 0)
    return (r*r - w2 + cap) / np.maximum(r + np.sqrt(w2), 1.35)


# Asymmetric guard, facing -Y. The open hand leads the elbow diagonally;
# the other elbow hangs low with a clear crease between forearm and stomach.
PUSH = [(-1.16, .03, 7.05), (-2.65, -.58, 6.34), (-4.00, -2.08, 7.17)]
GUARD = [(1.39, -.02, 7.12), (2.94, -.86, 5.75), (3.02, -1.48, 5.16),
         (2.48, -2.16, 5.11), (1.67, -2.81, 5.06)]
PALM = np.array((-4.20, -2.28, 7.39))
FIST = np.array((1.42, -3.04, 5.06))


def chain_sdf(p, joints, radii, blend):
    d = capsule(p, joints[0], joints[1], radii[0], radii[1])
    for i in range(1, len(joints)-1):
        d = smin(d, capsule(p, joints[i], joints[i+1], radii[i], radii[i+1]), blend)
    return d


def foot_space(p, s):
    # Local v points from heel to toes and u across the metatarsals.
    x = s*p[..., 0] - 2.69
    y = p[..., 1] - .03
    return np.stack((.66*x+.75*y, .75*x-.66*y, p[..., 2]), -1)


def limbs_sdf(p):
    push = chain_sdf(p, PUSH, (.82, .65, .36), .27)
    guard = chain_sdf(p, GUARD, (.82, .72, .65, .60, .37), .22)
    # Fingers fan from a single palm, tilted up and away from the shoulder.
    q = p-PALM
    palm = np.stack((.64*q[...,0]+.43*q[...,1]+.64*q[...,2],
                     .32*q[...,0]-.90*q[...,1]+.29*q[...,2],
                     -.70*q[...,0]-.02*q[...,1]+.72*q[...,2]), -1)
    hand = ellipsoid(palm, (0, 0, .03), (.45, .235, .47))
    for u, length in ((-.30, .56), (-.11, .72), (.095, .70), (.28, .58)):
        hand = smin(hand, capsule(palm, (u*.90, .01, .23), (u*1.28, -.07, length),
                                  .138, .108), .085)
    hand = smin(hand, capsule(palm, (.28, 0, -.12), (.64, .10, .25), .175, .125), .11)
    push = smin(push, hand, .19)

    q = p-FIST
    fist = ellipsoid(q, (0, 0, 0), (.46, .40, .40))
    for i, dz in enumerate((-.24, -.075, .09, .24)):
        fist = smin(fist, ellipsoid(q, (-.38, -.20, dz),
                                   (.20-.028*abs(i-1), .20, .133)), .055)
    fist = smin(fist, capsule(q, (-.24, -.02, .25), (.05, -.27, .32), .17, .15), .10)
    d = np.minimum(push, smin(guard, fist, .22))
    for s in S:
        leg = chain_sdf(p, [(s*1.32, .05, 2.94), (s*3.00, -1.03, 1.96),
                            (s*2.72, .02, .42)], (.88, .61, .265), .24)
        q = foot_space(p, s)
        foot = ellipsoid(q, (0, .64, .25), (.59, 1.14, .285))
        for u, length in ((-.36, 1.64), (-.09, 1.97), (.22, 1.88), (.41, 1.52)):
            foot = smin(foot, capsule(q, (u*.72, .88, .22),
                                      (u*1.41, length*1.14, .17), .24, .168), .13)
        d = np.minimum(d, smin(leg, foot, .21))
    return d


def sdf(p):
    return np.maximum(smin(body_sdf(p), limbs_sdf(p), .37), .055-p[..., 2])


# ---------- mesh the field with OpenVDB ----------
VOX = .045
lo, hi = np.array((-5.65, -4.0, -.2)), np.array((4.65, 3.05, 10.4))
n = np.ceil((hi-lo)/VOX).astype(int)+1
grid = []
yy, zz = np.meshgrid(lo[1]+np.arange(n[1])*VOX, lo[2]+np.arange(n[2])*VOX, indexing='ij')
for i in range(n[0]):   # slab by slab to keep memory down
    x = lo[0]+i*VOX
    p = np.stack([np.full_like(yy, x), yy, zz], -1)
    grid.append(sdf(p).astype(np.float32))
field = np.stack(grid)
field[:, :, 0] = np.maximum(field[:, :, 0], .01)   # flat soles: nothing below the floor slab
g = vdb.FloatGrid(1.0)
g.copyFromArray(field)
pts, quads = g.convertToQuads(0.0)
pts = pts*VOX+lo
me = bpy.data.meshes.new('Milky frog')
me.from_pydata([tuple(v) for v in pts], [], [tuple(q) for q in quads])
me.validate()
frog = bpy.data.objects.new('milkyfrog_figure', me)
c.objects.link(frog)
bm = bmesh.new(); bm.from_mesh(me)
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
bm.to_mesh(me); bm.free()
bpy.context.view_layer.objects.active = frog
frog.select_set(True)
m = frog.modifiers.new('Smooth', 'SMOOTH'); m.factor = .5; m.iterations = 2
bpy.ops.object.modifier_apply(modifier=m.name)
m = frog.modifiers.new('Decimate', 'DECIMATE'); m.ratio = min(1, 16000/len(me.polygons)/2); m.use_collapse_triangulate = True
bpy.ops.object.modifier_apply(modifier=m.name)
# Keep enough samples on the almost flat forearms for the wrist gradient.
bm = bmesh.new()
bm.from_mesh(me)
for _ in range(3):
    edges = []
    for e in bm.edges:
        if e.calc_length() < .26:
            continue
        mid = (e.verts[0].co + e.verts[1].co)*.5
        if ((mid-Vector(PALM)).length < 1.8 or (mid-Vector(FIST)).length < 1.8):
            edges.append(e)
    if not edges:
        break
    bmesh.ops.subdivide_edges(bm, edges=edges, cuts=1, use_grid_fill=True)
bmesh.ops.triangulate(bm, faces=list(bm.faces))
bm.to_mesh(me)
bm.free()

# Cut the boundary of the belly into the mesh. Painting a binary mask on the
# decimated triangles makes the pale patch follow the random simplifier edges.
co = np.array([v.co[:] for v in me.vertices])


def belly_edge(p):
    x, y, z = np.moveaxis(p, -1, 0)
    cy = np.interp(z, *centre_y)
    aspect = np.sqrt((np.interp(z, *width2)+.001)/(np.interp(z, *depth2)+.001))
    angle = np.arctan2(x, (cy-y)*aspect)
    oval = (angle/1.34)**2 + ((z-4.81)/1.98)**2 - 1
    return np.maximum(oval, body_sdf(p)-limbs_sdf(p))


edge = belly_edge(co)
me.calc_loop_triangles()
triangles = [tuple(t.vertices) for t in me.loop_triangles]
vertices = list(co)
cuts = {}
faces, cream = [], []


def cut(a, b):
    key = tuple(sorted((a, b)))
    if key not in cuts:
        # Bisect on the original triangle edge so the patch stays on the skin.
        lo, hi = (co[a], co[b]) if edge[a] < 0 else (co[b], co[a])
        for _ in range(7):
            mid = (lo+hi)*.5
            if belly_edge(mid) < 0:
                lo = mid
            else:
                hi = mid
        cuts[key] = len(vertices)
        vertices.append((lo+hi)*.5)
    return cuts[key]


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
            i = cut(a, b)
            parts[True].append(i)
            parts[False].append(i)
    for is_cream, polygon in parts.items():
        for k in range(1, len(polygon)-1):
            faces.append((polygon[0], polygon[k], polygon[k+1]))
            cream.append(is_cream)

skin = bpy.data.meshes.new('Painted skin')
skin.from_pydata(vertices, [], faces)
frog.data = skin
bpy.data.meshes.remove(me)
me = skin
co = np.asarray(vertices)
z = co[:, 2]
# Colour follows the wrist and ankle; all toes stay dark right to the tip.
def smooth(e0, e1, x):
    t = np.clip((x-e0)/(e1-e0), 0, 1)
    return t*t*(3-2*t)


def wrist_color(joints, centre):
    axis = centre-np.array(joints[-2])
    axis /= np.linalg.norm(axis)
    return smooth(-1.14, -.19, (co-centre) @ axis)


dark = np.maximum(wrist_color(PUSH, PALM)*(co[:, 0]<-2.8),
                  wrist_color(GUARD, FIST)*(co[:, 0]>0)*(co[:, 1]<-1.8)*(body_sdf(co) > limbs_sdf(co)))
dark = np.maximum(dark, 1-smooth(.38, 1.34, z))
colors = rgb(YELLOW)*(1-dark[:, None])+rgb(OLIVE)*dark[:, None]
belly_rgb = (*rgb(BELLY), 1)
attr = me.color_attributes.new(name='Color', type='FLOAT_COLOR', domain='CORNER')
for poly in me.polygons:
    poly.use_smooth = True
    for i in poly.loop_indices:
        attr.data[i].color_srgb = belly_rgb if cream[poly.index] else (*colors[me.loops[i].vertex_index], 1)
me.color_attributes.active_color = attr
# ---------- bulging eyes: green ring, black pupil, a small glint ----------
def sphere(name, centre, radius, color, scale=(1, 1, 1), seg=20, rings=10, look=None):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=seg, ring_count=rings, radius=radius, location=centre)
    o = bpy.context.object
    o.name = name
    o.scale = scale
    if look is not None:
        o.rotation_euler = Vector(look).to_track_quat('Z', 'Y').to_euler()
    for old in list(o.users_collection):
        old.objects.unlink(o)
    c.objects.link(o)
    a = o.data.color_attributes.new(name='Color', type='FLOAT_COLOR', domain='CORNER')
    for d in a.data:
        d.color_srgb = (*rgb(color), 1)
    o.data.color_attributes.active_color = a
    for poly in o.data.polygons:
        poly.use_smooth = True
    return o


def surface(origin, direction):
    o, d = np.array(origin, float), np.array(direction, float)/np.linalg.norm(direction)
    t = 0.0
    for _ in range(200):
        dist = float(body_sdf((o+d*t)[None])[0])
        if dist < .002:
            break
        t += max(dist*.8, .002)
    return o+d*t


# The smile follows the projecting edge of the muzzle and tapers into both cheeks.
lip = []
for k in range(17):
    x = -.68+1.36*k/16
    z = 8.51+.060*(x/.68)**2
    lip.append(surface((x, -4, z), (0, 1, 0))+np.array((0, .008, 0)))
curve = bpy.data.curves.new('Smile', 'CURVE'); curve.dimensions = '3D'; curve.bevel_depth = .026; curve.bevel_resolution = 2
spl = curve.splines.new('POLY'); spl.points.add(len(lip)-1)
for j, (pt, q) in enumerate(zip(spl.points, lip)):
    pt.co = (*q, 1)
    pt.radius = .12 + .88*math.sin(math.pi*j/(len(lip)-1))**.55
smile = bpy.data.objects.new('Smile', curve); c.objects.link(smile)
bpy.ops.object.select_all(action='DESELECT'); smile.select_set(True); bpy.context.view_layer.objects.active = smile
bpy.ops.object.convert(target='MESH')
a = smile.data.color_attributes.new(name='Color', type='FLOAT_COLOR', domain='CORNER')
for d in a.data:
    d.color_srgb = (*rgb(MOUTH), 1)
smile.data.color_attributes.active_color = a
for poly in smile.data.polygons:
    poly.use_smooth = True

head_c = np.array((0, -.60, 9.10))
for s in S:
    look = np.array((s*.58, -.81, .015)); look /= np.linalg.norm(look)
    hit = surface(head_c+look*4, -look)
    sphere('Eye ring', tuple(hit+look*.02), .355, GREEN, (1, 1.04, .66), look=look)
    sphere('Iris rim', tuple(hit+look*.195+np.array((0, 0, -.030))), .225, '#c0d39e',
           (1, 1, .39), look=look)
    sphere('Pupil', tuple(hit+look*.215+np.array((0, 0, -.028))), .201, PUPIL, (1, 1, .48), look=look)
    side = np.cross(look, (0, 0, 1)); side /= np.linalg.norm(side)
    sphere('Glint', tuple(hit+look*.302+np.array((0, 0, .038))-side*.052), .027, '#ffffff', seg=10, rings=6)

# ---------- join, scale to metres, centre on the base ----------
mat = bpy.data.materials.get('accent') or bpy.data.materials.new('accent')
bpy.ops.object.select_all(action='DESELECT')
for o in c.objects:
    o.select_set(True)
    o.data.materials.clear()
    o.data.materials.append(mat)
bpy.context.view_layer.objects.active = frog
bpy.ops.object.join()
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
fig = bpy.context.object
P = np.array([v.co[:] for v in fig.data.vertices])
lo_, hi_ = P.min(0), P.max(0)
k = HEIGHT_M/(hi_[2]-lo_[2])
shift = np.array(((lo_[0]+hi_[0])/2, (lo_[1]+hi_[1])/2, lo_[2]))
for v in fig.data.vertices:
    v.co = Vector((np.array(v.co[:])-shift)*k)
size = (hi_-lo_)*k
tris = sum(len(p.vertices)-2 for p in fig.data.polygons)
c['license'] = 'Original geometry after the official 奶蛙 design notes and the CC0 Meshy model by zeshentian1 (views only).'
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
    scene.cycles.samples = 18
    scene.cycles.use_denoising = True
    scene.render.resolution_x = scene.render.resolution_y = 700
    scene.view_settings.view_transform = 'Standard'
    world = bpy.data.worlds.new('Review'); scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get('Background')
    bg.inputs['Color'].default_value = (.78, .80, .84, 1)
    bg.inputs['Strength'].default_value = .72
    target = Vector((0, 0, HEIGHT_M*.5))
    for name, energy, at in (('Key', 1.75, (-.25, -.35, .45)), ('Fill', .8, (.35, -.25, .2)), ('Rim', .65, (.1, .4, .3))):
        light = bpy.data.objects.new(name, bpy.data.lights.new(name, 'SUN'))
        light.data.energy = energy
        light.data.angle = math.radians(38)
        scene.collection.objects.link(light)
        light.rotation_euler = (target-Vector(at)).to_track_quat('-Z', 'Y').to_euler()
    cam = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    cam.data.lens = 85
    scene.collection.objects.link(cam)
    scene.camera = cam
    for view, at in (('front', (0, -.3, .06)), ('three-quarter', (.15, -.255, .103)), ('side', (.3, 0, .05)), ('back', (0, .3, .06))):
        cam.location = at
        cam.rotation_euler = (target-Vector(at)).to_track_quat('-Z', 'Y').to_euler()
        scene.render.filepath = str(args.preview/f'milkyfrog-{view}.png')
        bpy.ops.render.render(write_still=True)
