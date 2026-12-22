#!/usr/bin/env bash
# Run with sudo from the host account that needs Docker access.
# Docker upstream installation: https://docs.docker.com/engine/install/ubuntu/
set -euo pipefail
PROXY="${DOCKER_SETUP_PROXY-http://127.0.0.1:7890}"
ACCESS_USER="${SUDO_USER:-${USER:-}}"
if [[ ${EUID} -ne 0 ]]; then
    echo 'Run from a normal host terminal: sudo bash simulation/scripts/install_docker_host.sh' >&2
    exit 1
fi
if [[ -z "$ACCESS_USER" || "$ACCESS_USER" == root ]]; then
    echo 'Run through sudo from the intended developer account so SUDO_USER is set.' >&2
    exit 1
fi
source /etc/os-release
[[ "$ID" == ubuntu ]] || { echo 'This installer supports Ubuntu only.' >&2; exit 1; }
SUITE="${UBUNTU_CODENAME:-$VERSION_CODENAME}"
case "$SUITE" in jammy|noble|resolute|stonking) ;; *) echo "Unsupported Ubuntu suite: $SUITE" >&2; exit 1;; esac
for package in docker.io docker-compose docker-compose-v2 docker-doc docker-buildx podman-docker containerd runc; do
    if dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -q 'install ok installed'; then
        echo "Conflicting package installed: $package. Review it explicitly; nothing was removed." >&2
        exit 1
    fi
done
if [[ -n "$PROXY" && ! "$PROXY" =~ ^https?://(127\.0\.0\.1|localhost):[0-9]+$ ]]; then
    echo 'DOCKER_SETUP_PROXY must be empty or a local HTTP proxy URL.' >&2; exit 1
fi
export http_proxy="$PROXY" https_proxy="$PROXY" HTTP_PROXY="$PROXY" HTTPS_PROXY="$PROXY"
export no_proxy='localhost,127.0.0.1,::1' NO_PROXY='localhost,127.0.0.1,::1'
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl acl
install -m 0755 -d /etc/apt/keyrings
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl --fail --location --retry 3 https://download.docker.com/linux/ubuntu/gpg -o "$TMP/docker.asc"
cat > "$TMP/docker.sources" <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $SUITE
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
for spec in 'docker.asc:/etc/apt/keyrings/docker.asc' 'docker.sources:/etc/apt/sources.list.d/docker.sources'; do
    src="${spec%%:*}"; dest="${spec#*:}"
    if [[ -f "$dest" ]] && ! cmp -s "$TMP/$src" "$dest"; then
        echo "Existing $dest differs; review before replacing it." >&2; exit 1
    fi
done
install -m 0644 "$TMP/docker.asc" /etc/apt/keyrings/docker.asc
install -m 0644 "$TMP/docker.sources" /etc/apt/sources.list.d/docker.sources
apt-get update
apt-get install -y --no-install-recommends docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
if [[ -n "$PROXY" ]]; then
    mkdir -p /etc/systemd/system/docker.service.d
    cat > "$TMP/diff-exec-proxy.conf" <<EOF
[Service]
Environment="HTTP_PROXY=$PROXY" "HTTPS_PROXY=$PROXY" "NO_PROXY=localhost,127.0.0.1,::1"
EOF
    dest=/etc/systemd/system/docker.service.d/diff-exec-proxy.conf
    if [[ -f "$dest" ]] && ! cmp -s "$TMP/diff-exec-proxy.conf" "$dest"; then
        echo "Existing $dest differs; review before replacing it." >&2; exit 1
    fi
    install -m 0644 "$TMP/diff-exec-proxy.conf" "$dest"
fi
systemctl daemon-reload
systemctl enable --now docker
if [[ -n "$PROXY" ]]; then systemctl restart docker; fi
# Grant Docker access only to the requesting account. No world-writable socket.
# The socket ACL grants immediate access. Docker group membership persists across logins.
usermod -aG docker "$ACCESS_USER"
setfacl -m "u:$ACCESS_USER:rw" /var/run/docker.sock
docker version
docker compose version
docker run --rm hello-world
echo "Docker installed and usable by $ACCESS_USER. Existing k3s services/configuration were not modified."
