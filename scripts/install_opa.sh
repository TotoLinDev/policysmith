#!/usr/bin/env bash
set -euo pipefail

VERSION="${OPA_VERSION:-1.23.3}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${ROOT_DIR}/bin/opa"

os="$(uname -s)"
arch="$(uname -m)"

case "${os}/${arch}" in
  Darwin/arm64) asset="opa_darwin_arm64" ;;
  Darwin/x86_64) asset="opa_darwin_amd64" ;;
  Linux/x86_64) asset="opa_linux_amd64_static" ;;
  Linux/aarch64|Linux/arm64) asset="opa_linux_arm64_static" ;;
  *)
    echo "Unsupported platform: ${os}/${arch}" >&2
    exit 1
    ;;
esac

mkdir -p "${ROOT_DIR}/bin"
base="https://github.com/open-policy-agent/opa/releases/download/v${VERSION}"
tmp="$(mktemp -d)"
trap 'rm -rf "${tmp}"' EXIT

curl -fsSL "${base}/${asset}" -o "${tmp}/opa"
curl -fsSL "${base}/${asset}.sha256" -o "${tmp}/opa.sha256"
expected="$(awk '{print $1}' "${tmp}/opa.sha256")"
if command -v sha256sum >/dev/null 2>&1; then
  actual="$(sha256sum "${tmp}/opa" | awk '{print $1}')"
else
  actual="$(shasum -a 256 "${tmp}/opa" | awk '{print $1}')"
fi
if [[ "${expected}" != "${actual}" ]]; then
  echo "OPA checksum mismatch" >&2
  exit 1
fi
install -m 0755 "${tmp}/opa" "${TARGET}"
echo "Installed OPA v${VERSION} at ${TARGET}"
"${TARGET}" version | head -4
