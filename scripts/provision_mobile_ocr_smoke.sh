#!/usr/bin/env bash
# Opt-in synthetic smoke only: fixed vendor source, revision and all file hashes.
set -euo pipefail
[[ $# -eq 1 && "$1" == /* && ! -e "$1" && ! -L "$1" ]] || {
  echo 'usage: bash scripts/provision_mobile_ocr_smoke.sh /absolute/new-directory' >&2
  exit 2
}
root="$1"
mkdir -m 700 -- "$root"
mkdir -- "$root/detector" "$root/recognizer"
while read -r role model revision file sha; do
  part="$root/$role/$file.part"
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --connect-timeout 15 --max-time 120 --retry 1 --max-filesize 30000000 \
    "https://huggingface.co/PaddlePaddle/$model/resolve/$revision/$file" -o "$part"
  printf '%s  %s\n' "$sha" "$part" | sha256sum -c -
  mv -- "$part" "$root/$role/$file"
done <<'PINS'
detector PP-OCRv5_mobile_det 0d63e78e2b680928f6b1747d76a08db6e645efb7 inference.json 05feef1acb00aa4cd7362b15f7f501fc4f99d7b1fa73c1c871e0c7b1504b0f5c
detector PP-OCRv5_mobile_det 0d63e78e2b680928f6b1747d76a08db6e645efb7 inference.pdiparams afa1820cb16c1fd0dad589d0f8b389139061c1ef6d68019685fd07be997dda5b
detector PP-OCRv5_mobile_det 0d63e78e2b680928f6b1747d76a08db6e645efb7 inference.yml 98069072e1b6b37d727fd9d9f11725faa46d6ea0de012f2ed26caea011c37699
recognizer PP-OCRv5_mobile_rec 682f20538d8c086cb2128e5cfac775e6c4904e85 inference.json 24587345250c7332d0fc6f9a44e794d078cdaeb64c302fef906f325619de2569
recognizer PP-OCRv5_mobile_rec 682f20538d8c086cb2128e5cfac775e6c4904e85 inference.pdiparams 2460da90875937c94db97eba74ae3d9e5d4c4c57c42f1f41531c09a26bcc771a
recognizer PP-OCRv5_mobile_rec 682f20538d8c086cb2128e5cfac775e6c4904e85 inference.yml 5dfeb2777f6d0db8177d8128a8acfcf6e6276dc4ac73ea3bf0dc06d6a5e85d8e
PINS
