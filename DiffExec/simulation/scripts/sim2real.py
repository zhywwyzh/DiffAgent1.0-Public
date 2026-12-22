"""Compile the Unity sensor profile into ROS launch arguments and VLN YAML."""
import argparse
import json
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / 'config'


def parameters():
    p = json.loads((CONFIG / 'sim2real.json').read_text())
    bounds = dict(range=(1, 30), accumulate=(1, 10), horizontalRays=(32, 1440),
                  verticalRays=(2, 128), scanRate=(4, 30), rangeSigma=(0, .05),
                  dropout=(0, .25), delayMs=(0, 100), supersample=(1, 2),
                  exposureMs=(0, 30), noise=(0, .03))
    toggles = {'pbr', 'bakedLighting', 'detailMeshes', 'surfaceRefinement'}
    if set(p) != set(bounds) | toggles or any(type(p[k]) is not bool for k in toggles):
        raise ValueError('Unexpected or missing sim2real calibration fields')
    for key, (low, high) in bounds.items():
        if type(p[key]) not in (int, float) or not low <= p[key] <= high:
            raise ValueError('Invalid sim2real parameter: ' + key)
    for key in ('horizontalRays', 'verticalRays', 'accumulate', 'supersample'):
        if type(p[key]) is not int:
            raise ValueError('Expected integer: ' + key)
    return p


def configure(vln, p):
    ros = vln['ros']
    ros['topics']['rgb_topic'] = '/simulation/rgb/raw'
    # Both modes inherit the simulator camera, including its optical center.
    ros['pointcloud']['common']['pc_max_range'] = p['range']
    ros['pointcloud']['cloud']['cloud_accumulator_frame_count'] = p['accumulate']
    # The two streams are generated together. Never accept the previous scan.
    ros['sync']['sync_slop'] = .005
    return vln


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vln', type=Path)
    args = parser.parse_args()
    p = parameters()
    if args.exec_cfg:
        import yaml
        base = yaml.safe_load((CONFIG / 'exec.yaml').read_text())
        args.exec_cfg.write_text(yaml.safe_dump(configure(base, p), sort_keys=False))
    else:
        print(f"range:={p['range']}")
