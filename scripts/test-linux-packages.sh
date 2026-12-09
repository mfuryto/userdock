#!/bin/sh
set -eu

case "${1:-jammy}" in
    jammy) guest=ubuntu:22.04 ;;
    noble) guest=ubuntu:24.04 ;;
    resolute) guest=ubuntu:26.04 ;;
    bookworm) guest=debian:12 ;;
    trixie) guest=debian:13 ;;
    *) echo "Usage: $0 [jammy|noble|resolute|bookworm|trixie]" >&2; exit 2 ;;
esac

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
fixture="$project_dir/tests/integration/linux_packages"
scratch=$(mktemp -d)
image="userdock/linux-package-test:${guest%:*}-${guest#*:}"
case "$guest" in
    ubuntu:*) kernel_package=linux-image-virtual ;;
    debian:*) kernel_package=linux-image-amd64 ;;
esac

cleanup() {
    if [ -s "$scratch/container.id" ]; then
        docker rm -f "$(cat "$scratch/container.id")" >/dev/null 2>&1 || true
    fi
    rm -rf "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM

for version in 1.1.2 1.2.0; do
    asset="userdock_${version}_amd64.deb"
    curl --fail --location --silent --show-error --retry 3 \
        --output "$scratch/$asset" \
        "https://github.com/mfuryto/userdock/releases/download/v$version/$asset"
done
(
    cd "$scratch"
    sha256sum -c "$fixture/SHA256SUMS"
    tar -cf packages.tar userdock_1.1.2_amd64.deb userdock_1.2.0_amd64.deb
)

docker build --build-arg "GUEST_IMAGE=$guest" --build-arg "KERNEL_PACKAGE=$kernel_package" \
    --tag "$image" "$fixture"
docker run --rm -i --network none --cidfile "$scratch/container.id" \
    "$image" < "$scratch/packages.tar"
