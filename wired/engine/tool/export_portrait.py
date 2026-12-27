"""Build two independent GLBs and one interactive offline HTML viewer.

Run flutter pub get in example/, then run from the source root:
    python3 tool/export_portrait.py --out exports
Python 3.9+ and Flutter only. Meshes use the procedural robot's PNG palette.
The standalone viewer also embeds example/assets/model/dusk.webp.
"""
from array import array
import argparse
import base64
import hashlib
import json
import math
import shutil
from pathlib import Path
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.8.3'
NAME = f'Jimi-Engine-v{VERSION}-海岸机器人'
EXPRESSIONS = {'smile': '笑脸', 'serious': '严肃'}
ATTRIBUTES = ('POSITION', 'NORMAL', 'COLOR_0')
SHORE = ROOT / 'example' / 'assets' / 'model' / 'dusk.webp'
PLAIN = struct.Struct('<9f')
MAPPED = struct.Struct('<12f')


def fetch_meshes():
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp).resolve() / 'portrait.json'
        subprocess.run([shutil.which('flutter') or 'flutter', 'test', '--no-pub', '-r', 'expanded',
                        f'--dart-define=PORTRAIT_JSON={path}',
                        'tool/export_portrait_test.dart'], check=True,
                       cwd=ROOT / 'example')
        return json.loads(path.read_text(encoding='utf-8'))


def cross(a, b, c):
    x, y, z = (u - v for u, v in zip(b, a))
    i, j, k = (u - v for u, v in zip(c, a))
    return (y*k - z*j, z*i - x*k, x*j - y*i)


def unit(n):
    size = math.hypot(*n)
    if not size or not math.isfinite(size):
        raise ValueError('Invalid face normal after conversion to float32')
    return tuple(v / size for v in n)


def linear(byte):
    # glTF vertex colors multiply the material in linear RGB, not sRGB.
    s = (byte & 255) / 255
    return s / 12.92 if s <= .04045 else ((s + .055) / 1.055) ** 2.4


def split_faces(mesh):
    # One primitive per material. A triangle cannot straddle the boundary
    # between untextured vertices (negative U) and the texture atlas.
    uv = mesh.get('uv')
    if uv is not None and len(uv) != len(mesh['vertices']):
        raise ValueError('A UV entry is required for every vertex')
    groups = {False: [], True: []}
    for i, face in enumerate(mesh['faces']):
        a, b, c, _ = face
        mapped = False
        if uv is not None:
            coords = [uv[j] for j in (a, b, c)]
            mapped = all(x >= 0 for x, _ in coords)
            if any((x >= 0) != mapped or not math.isfinite(x+y)
                   or (mapped and (x > 1 or not 0 <= y <= 1)) for x, y in coords):
                raise ValueError(f'Invalid or mixed UVs at triangle {i}')
        groups[mapped].append(face)
    return [(key, faces) for key, faces in groups.items() if faces]


def smooth_normals(points, faces):
    # Area weighting and two-sided winding correction match engine_3d.
    sums = [(0., 0., 0.)] * len(points)
    for a, b, c, _ in faces:
        n = cross(points[a], points[b], points[c])
        for i in (a, b, c):
            current = sums[i]
            sign = -1 if sum(x*y for x, y in zip(n, current)) < 0 else 1
            sums[i] = tuple(x + sign*y for x, y in zip(current, n))
    # Merge normals on either side of a UV seam only when the two surfaces
    # have compatible tangents. Preserve creases and the rims of glasses.
    first, canonical = {}, []
    for i, point in enumerate(points):
        key = tuple(round(c * 1e8) for c in point)
        other = first.setdefault(key, i)
        a, b = sums[other], sums[i]
        dot = sum(u*v for u, v in zip(a, b))
        if other != i and abs(dot) >= .72 * math.hypot(*a) * math.hypot(*b):
            sign = -1 if dot < 0 else 1
            sums[other] = tuple(u + sign*v for u, v in zip(a, b))
            canonical.append(other)
        else:
            canonical.append(i)
    return [unit(sums[i]) if math.hypot(*sums[i]) > 1e-14 else (0., 0., 1.)
            for i in canonical]


def sky_cover(vertices):
    """Bake engine_3d's overhead occlusion once, before triangle expansion.

    The custom attribute keeps the base color intact for standard glTF readers.
    Twelve orthographic depth maps sample the upper hemisphere. The 2.1 cell
    bias separates nearby points on the same surface from real occluders.
    """
    n, views = 96, 12
    center = tuple(sum(axis) / len(vertices) for axis in zip(*vertices))
    points = [tuple(a-b for a, b in zip(p, center)) for p in vertices]
    extent = max(math.hypot(*p) for p in points)
    scale = (n-4) * .5 / extent
    u, v, depth, cover = (array('f', [0]) * len(points) for _ in range(4))
    for j in range(views):
        angle = j * math.tau / views
        s, c = math.sin(angle), math.cos(angle)
        tilt = .27 + .24 * (j % 3)
        up = math.sqrt(1 - tilt*tilt)
        cells = [-math.inf] * (n*n)
        for i, (x, y, z) in enumerate(points):
            side = -s*x + c*z
            u[i] = scale * (c*x + s*z) + n*.5
            v[i] = scale * (up*side - tilt*y) + n*.5
            depth[i] = scale * (up*y + tilt*side)
            k = int(u[i]+.5) + n*int(v[i]+.5)
            cells[k] = max(cells[k], depth[i])
        for i, h in enumerate(depth):
            x, y = int(u[i]), int(v[i])
            a, b = u[i]-x, v[i]-y
            k = x + n*y
            def tap(t):
                return max(0., min(1., (cells[t]-h-2.1)*.28))
            top = (1-a)*tap(k) + a*tap(k+1)
            bottom = (1-a)*tap(k+n) + a*tap(k+n+1)
            cover[i] += ((1-b)*top + b*bottom) / views
    return cover


def build_glb(mesh, expression):
    vec = struct.Struct('<3f')
    points = [vec.unpack(vec.pack(*v)) for v in mesh['vertices']]
    scale = 1 / mesh['radius']
    local = [tuple((x-y)*scale for x, y in zip(v, mesh['focus']))
             for v in mesh['vertices']]
    body = bytearray()
    views, accessors, materials, primitives = [], [], [], []
    info = {
        'asset': {'version': '2.0', 'generator': f'Jimi Engine {VERSION}'},
        'scene': 0, 'scenes': [{'nodes': [0]}],
        'nodes': [{'name': f'海岸机器人 · {EXPRESSIONS[expression]}', 'mesh': 0}],
        'meshes': [{'primitives': primitives}],
        'materials': materials, 'accessors': accessors, 'bufferViews': views,
        'extras': {k: mesh[k] for k in ('focus', 'radius', 'ground')},
    }
    for mapped, faces in split_faces(mesh):
        normals = smooth_normals(local, faces) if mapped else None
        cover = sky_cover(local) if mapped else None
        offset = len(body)
        layout = MAPPED if mapped else PLAIN
        lo, hi = [math.inf]*3, [-math.inf]*3
        for a, b, c, rgb in faces:
            n = unit(cross(points[a], points[b], points[c]))
            color = tuple(linear(rgb >> shift) for shift in (16, 8, 0))
            # Retain each corner's original UVs, face color, winding and normal.
            for index in (a, b, c):
                v = points[index]
                lo, hi = list(map(min, lo, v)), list(map(max, hi, v))
                uv = (*mesh['uv'][index], cover[index]) if mapped else ()
                normal = n
                if mapped:
                    normal = normals[index]
                    # glTF readers use the normal with each face's winding.
                    if sum(x*y for x, y in zip(n, normal)) < 0:
                        normal = tuple(-x for x in normal)
                body.extend(layout.pack(*v, *normal, *color, *uv))
        attrs = {}
        layout_attrs = [(key, i*12, 'VEC3') for i, key in enumerate(ATTRIBUTES)]
        if mapped:
            layout_attrs += [('TEXCOORD_0', 36, 'VEC2'), ('_SKY_COVER', 44, 'SCALAR')]
        for attr, byte_offset, shape in layout_attrs:
            attrs[attr] = len(accessors)
            accessors.append(dict(bufferView=len(views), byteOffset=byte_offset,
                                  componentType=5126, count=len(faces)*3,
                                  type=shape))
        accessors[attrs['POSITION']].update(min=lo, max=hi)
        views.append(dict(buffer=0, byteOffset=offset, byteLength=len(body)-offset,
                          byteStride=layout.size, target=34962))
        primitives.append(dict(mode=4, material=len(materials), attributes=attrs))
        pbr = dict(metallicFactor=0, roughnessFactor=.9)
        if mapped:
            pbr['baseColorTexture'] = {'index': 0}
        materials.append(dict(doubleSided=True, pbrMetallicRoughness=pbr))
    if any('TEXCOORD_0' in p['attributes'] for p in primitives):
        image = base64.b64decode(mesh['palette'], validate=True)
        if not image.startswith(b'\x89PNG\r\n\x1a\n') or b'eXIf' in image:
            raise ValueError('Expected the embedded robot PNG palette')
        info['images'] = [dict(bufferView=len(views), mimeType='image/png')]
        info['textures'] = [dict(source=0, sampler=0)]
        info['samplers'] = [dict(magFilter=9729, minFilter=9729,
                                 wrapS=33071, wrapT=33071)]
        views.append(dict(buffer=0, byteOffset=len(body), byteLength=len(image)))
        body.extend(image)
        body.extend(b'\0' * (-len(body) % 4))
    info['buffers'] = [dict(byteLength=len(body))]
    text = json.dumps(info, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).encode('utf-8')
    text += b' ' * (-len(text) % 4)
    return b''.join([struct.pack('<4sII', b'glTF', 2, 28 + len(text) + len(body)),
                     struct.pack('<I4s', len(text), b'JSON'), text,
                     struct.pack('<I4s', len(body), b'BIN\0'), body])


def validate(glb, mesh):
    magic, version, total, length, kind = struct.unpack_from('<4sIII4s', glb)
    if (magic, version, total, kind) != (b'glTF', 2, len(glb), b'JSON'):
        raise ValueError('Invalid GLB header')
    doc = json.loads(glb[20:20+length])
    size, kind = struct.unpack_from('<I4s', glb, 20+length)
    data = memoryview(glb)[28+length:]
    if kind != b'BIN\0' or size != len(data) or size != doc['buffers'][0]['byteLength']:
        raise ValueError('Invalid GLB buffer')
    groups = split_faces(mesh)
    primitives = doc['meshes'][0]['primitives']
    if len(groups) != len(primitives):
        raise ValueError('GLB primitive count differs from input')
    for (mapped, faces), p in zip(groups, primitives):
        layout = MAPPED if mapped else PLAIN
        pos = doc['accessors'][p['attributes']['POSITION']]
        view = doc['bufferViews'][pos['bufferView']]
        if (view['byteLength'] != layout.size*3*len(faces)
                or pos['count'] != 3*len(faces) or view['byteStride'] != layout.size):
            raise ValueError('Invalid GLB layout')
        if mapped:
            atlas = doc['bufferViews'][doc['images'][0]['bufferView']]
            start = atlas['byteOffset']
            if data[start:start+atlas['byteLength']] != base64.b64decode(mesh['palette'], validate=True):
                raise ValueError('Atlas in GLB differs from in-app texture')
        for i, (a, b, c, rgb) in enumerate(faces):
            for j, vi in enumerate((a, b, c)):
                offset = view['byteOffset'] + (3*i+j)*layout.size
                row = layout.unpack_from(data, offset)
                expected = mesh['vertices'][vi]
                if (math.dist(row[:3], expected) > 2e-7 * max(1, math.hypot(*expected))
                        or abs(math.hypot(*row[3:6]) - 1) > 1e-6
                        or (mapped and (math.dist(row[9:11], mesh['uv'][vi]) > 1e-7
                                        or not 0 <= row[11] <= 1.000001))
                        or any(abs(x-linear(rgb >> shift)) > 1e-7
                               for x, shift in zip(row[6:9], (16, 8, 0)))):
                    raise ValueError(f'Invalid vertex at face {i}, corner {j}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'exports')
    out = parser.parse_args().out
    meshes = fetch_meshes()
    if meshes['smile'] == meshes['serious']:
        raise ValueError('Expected distinct smile and serious meshes')
    template = (ROOT / 'tool' / 'portrait_viewer.html').read_text(encoding='utf-8')
    tokens = {key: f'%%{key.upper()}_GLB%%' for key in EXPRESSIONS}
    if any(template.count(token) != 1 for token in (*tokens.values(), '%%DUSK_WEBP%%')):
        raise ValueError('Expected two embedded GLBs and one embedded backdrop')
    shore = SHORE.read_bytes()
    if (shore[:4] != b'RIFF' or shore[8:12] != b'WEBP'
            or b'EXIF' in shore or b'XMP ' in shore):
        raise ValueError('Use a WebP backdrop without EXIF or XMP metadata')
    html = template.replace('%%DUSK_WEBP%%', base64.b64encode(shore).decode('ascii'))
    files = {}
    for key, label in EXPRESSIONS.items():
        mesh = meshes[key]
        glb = build_glb(mesh, key)
        validate(glb, mesh)
        html = html.replace(tokens[key], base64.b64encode(glb).decode('ascii'))
        files[f'-{label}.glb'] = glb
        print(label, len(mesh['vertices']), 'mesh vertices,', len(mesh['faces']), 'triangles,',
              sum(len(g) for mapped, g in split_faces(mesh) if mapped), 'textured faces')
    files['.html'] = html.encode('utf-8')
    out.mkdir(parents=True, exist_ok=True)
    for suffix, data in files.items():
        path = out / (NAME + suffix)
        path.write_bytes(data)
        print(hashlib.sha256(data).hexdigest(), len(data), path)


if __name__ == '__main__':
    main()
