#!/usr/bin/env python3
"""Optional build-local Ubuntu mirror; retain signed apt metadata and ROS sources."""
from pathlib import Path
import sys
from urllib.parse import urlsplit

mirror = sys.argv[1].rstrip('/')
if mirror:
    parsed = urlsplit(mirror)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise SystemExit('UBUNTU_MIRROR must be an HTTPS repository URL without credentials')
    path = Path('/etc/apt/sources.list')
    text = path.read_text()
    for original in ['http://archive.ubuntu.com/ubuntu', 'http://security.ubuntu.com/ubuntu']:
        text = text.replace(original, mirror)
    path.write_text(text)
