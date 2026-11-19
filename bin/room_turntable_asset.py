"""Build the desk figure turntable in a separate review blend.

blender -b --python bin/room_turntable_asset.py -- --out <review.blend>
Then append it with room_model_assets.py --assets turntable turntable_platter and meshopt the GLBs.
Original geometry: a low charcoal motorised display turntable (90 mm across, 10 mm tall, a small
status light at the front) and its separate 84 mm light-grey platter with a groove ring, so the room
can turn the platter and the figure on it while the housing stays put. Colours are vertex colours.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy

parser = argparse.ArgumentParser()
parser.add_argument('--out', required=True, type=Path)
args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
frame = bpy.data.materials.new('frame')


def collection(name, description):
    c = bpy.data.collections.new('asset_'+name)
    scene.collection.children.link(c)
    c.asset_mark()
    c.asset_data.description = description
    c['catalog'] = 'Room/Collectibles'
    c['mount'] = 'desk'
    return c


def rgb(h):
    return tuple(int(h[i:i+2], 16)/255 for i in (1, 3, 5))


def disc(c, name, radius, z0, z1, bevel, color, seg=64):
    bpy.ops.mesh.primitive_cylinder_add(vertices=seg, radius=radius, depth=z1-z0, location=(0, 0, (z0+z1)/2))
    o = bpy.context.object
    o.name = name
    for old in list(o.users_collection):
        old.objects.unlink(o)
    c.objects.link(o)
    m = o.modifiers.new('Bevel', 'BEVEL'); m.width = bevel; m.segments = 3; m.limit_method = 'ANGLE'
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.modifier_apply(modifier=m.name)
    o.data.materials.append(frame)
    paint(o, lambda co: color)
    for p in o.data.polygons:
        p.use_smooth = True
    return o


def paint(o, fn):
    a = o.data.color_attributes.get('Color') or o.data.color_attributes.new(name='Color', type='FLOAT_COLOR', domain='CORNER')
    for lp in o.data.loops:
        a.data[lp.index].color_srgb = (*rgb(fn(o.data.vertices[lp.vertex_index].co)), 1)
    o.data.color_attributes.active_color = a


def joined(c, name):
    bpy.ops.object.select_all(action='DESELECT')
    meshes = [o for o in c.objects if o.type == 'MESH']
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    if len(meshes) > 1:
        bpy.ops.object.join()
    o = bpy.context.object
    o.name = name
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    # Smooth curved walls, crisp rims: split normals at sharp angles.
    bm = bmesh.new(); bm.from_mesh(o.data)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-6)
    bm.to_mesh(o.data); bm.free()
    return o


H, R = .010, .045
c = collection('turntable', 'Original low motorised display turntable for a desk figure: 90 mm across and 10 mm tall, '
                            'charcoal matte housing with a softly bevelled rim and a small blue status light at the '
                            'front. The platter is the separate turntable_platter asset.')
disc(c, 'Housing', R, 0, H, .0022, '#2b2e36')
# A shallow recess ring around the platter's spindle shows between housing and platter.
disc(c, 'Spindle collar', .036, H-.0006, H+.0004, .0003, '#1d1f25')
bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=6, radius=.0013, location=(0, -R+.0004, H*.5))
led = bpy.context.object
led.name = 'Status light'
for old in list(led.users_collection):
    old.objects.unlink(led)
c.objects.link(led)
led.scale = (1, .45, 1)
led.data.materials.append(frame)
paint(led, lambda co: '#7fc6ff')
joined(c, 'turntable')
c['calibration'] = json.dumps({'diameter_m': 2*R, 'height_m': H, 'platter_top_m': H+.004, 'static': True})
c['license'] = 'Original geometry.'

P = .042
c = collection('turntable_platter', 'Light-grey 84 mm turntable platter, 4 mm thick with a darker groove ring; '
                                    'it turns with the figure standing on it.')
platter = disc(c, 'Platter', P, 0, .004, .0012, '#e6e3dd', 72)
paint(platter, lambda co: '#c9c4bb' if abs(math.hypot(co.x, co.y)-.034) < .0012 and co.z > .0035 else '#e6e3dd')
joined(c, 'turntable_platter')
c['calibration'] = json.dumps({'diameter_m': 2*P, 'thickness_m': .004})
c['license'] = 'Original geometry.'

args.out.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(args.out))
for c in scene.collection.children:
    pts = [v.co for o in c.objects for v in o.data.vertices]
    print('ASSET', c.name, [round(max(p[i] for p in pts)-min(p[i] for p in pts), 4) for i in range(3)], flush=True)
