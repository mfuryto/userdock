#!/bin/sh
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
scratch=$(mktemp -d)
image=userdock/samba-systemd-test:bookworm

cleanup() {
    if [ -s "$scratch/container.id" ]; then
        docker rm -f "$(cat "$scratch/container.id")" >/dev/null 2>&1 || true
    fi
    rm -rf "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM

docker build --tag "$image" "$project_dir/tests/integration/samba_systemd"
tar -C "$project_dir/src" --exclude=__pycache__ --exclude='*.pyc' \
    -cf "$scratch/source.tar" userdock

docker run --rm -i --network none --cidfile "$scratch/container.id" \
    "$image" < "$scratch/source.tar"
