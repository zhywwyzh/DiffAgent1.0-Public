"""Cache original CC0 texture maps. Recompute diffuse HDR probes only on request."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import tempfile
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / '.simulation/pbr'
CONFIG = ROOT / 'simulation/config'
SOURCES = CONFIG / 'pbr_sources.json'
PROBES = CONFIG / 'pbr_lighting.json'
ENVIRONMENTS = dict(office='unfinished_office', timber_house='lythwood_lounge',
                    neighborhood='suburban_garden')


def cached(name, meta):
    path = CACHE / name
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == meta['sha256']:
        return path
    CACHE.mkdir(exist_ok=True, parents=True)
    request = Request(meta['url'], headers={'User-Agent': 'DiffExec-Simulation/1.0'})
    print('Downloading Poly Haven asset', name, flush=True)
    with urlopen(request, timeout=40) as response:
        data = response.read(meta['size'] + 1)
    if hashlib.sha256(data).hexdigest() != meta['sha256']:
        raise ValueError('PBR asset checksum mismatch: ' + name)
    with tempfile.NamedTemporaryFile(dir=CACHE, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(path)
    return path


def irradiance_cube(rgb):
    """Integrate relative Lambertian irradiance on +X,-X,+Y,-Y,+Z,-Z in Unity."""
    import numpy as np
    h, w, _ = rgb.shape
    if w != 2*h or not np.isfinite(rgb).all() or rgb.min() < 0:
        raise ValueError('Expected a finite, nonnegative lat-long panorama')
    theta = (np.arange(h)[:, None] + .5) * math.pi / h
    phi = ((np.arange(w) + .5) / w - .5) * 2 * math.pi
    solid_angle = np.sin(theta)
    axes = (solid_angle*np.sin(phi), np.cos(theta), solid_angle*np.cos(phi))
    # Reject pinpoint emitters (including the solar disc) already represented by
    # direct lights. Limit luminance without independently clipping RGB channels.
    y = rgb @ np.array([.2126, .7152, .0722])
    rgb = rgb * np.minimum(1., np.percentile(y, 99.8) / np.maximum(y, 1e-10))[:, :, None]
    samples = []
    for axis in axes:
        for sign in (1, -1):
            weights = np.maximum(0, sign*axis) * solid_angle
            weights = np.broadcast_to(weights, (h, w))
            samples.append((rgb*weights[:, :, None]).sum((0, 1)) / weights.sum())
    mean = np.mean(samples, axis=0) @ [.2126, .7152, .0722]
    if mean <= 0:
        raise ValueError('Empty HDR probe')
    return [dict(zip('xyz', row.tolist())) for row in np.round(samples / mean, 6)]


def prepare(scene):
    for name, meta in json.loads(SOURCES.read_text()).items():
        if name.endswith('.jpg'):
            cached(name, meta)
    probe = json.loads(PROBES.read_text())[scene]
    return dict(pbrPath=str(CACHE), environment=ENVIRONMENTS[scene], irradiance=probe)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--measure', action='store_true', help='Regenerate the lighting data from HDRIs (OpenCV, NumPy)')
    if parser.parse_args().measure:
        import cv2
        probes = {}
        sources = json.loads(SOURCES.read_text())
        for scene, env in ENVIRONMENTS.items():
            name = env + '_hdri.hdr'
            path = cached(name, sources[name])
            bgr = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            if bgr is None or bgr.dtype.kind != 'f':
                raise ValueError('Cannot decode HDR panorama ' + str(path))
            probes[scene] = irradiance_cube(bgr[:, :, ::-1])
        PROBES.write_text(json.dumps(probes, indent=2) + '\n')
    prepare('office')
    print('Verified PBR textures in', CACHE)
