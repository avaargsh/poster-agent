#!/usr/bin/env bash
# Explicit one-shot staging. No download is performed by the service or isolated smoke.
set -euo pipefail
umask 077
work=$1
mkdir -p "$work/models"/{detection,recognition} "$work/out"
stage() {
  local role=$1 model=$2 rev=$3 file=$4 digest=$5
  local target="$work/models/$role/$file"
  curl --fail --silent --show-error --location --connect-timeout 30 --max-time 300 --retry 1 \
    "https://huggingface.co/PaddlePaddle/$model/resolve/$rev/$file" -o "$target"
  printf '%s  %s\n' "$digest" "$target" | sha256sum -c --status
  printf '%s %s %s %s %s\n' "$role" "$model" "$rev" "$file" "$digest" >> "$work/out/model-file-pins.txt"
  printf 'Verified %s %s\n' "$role" "$file"
}
d=PP-OCRv5_server_det
dr=ca867c897ecbca8873081573a802ad70d499cb94
r=PP-OCRv5_server_rec
rr=b26c3587fda8da3c8ec0ce357214b4d661ff1558
stage detection "$d" "$dr" config.json 436bf19010fe3879477e8599a870a0ec8ccd14ca39056805ec4ed20ab318ec04
stage detection "$d" "$dr" inference.json af5876933d8806a1b50d895867e0781e135cd92ff37381992828fc8d1b842d28
stage detection "$d" "$dr" inference.pdiparams 183146fe9d9910352f68482f623bcbbb9fa7b9e8fa1463b9ad288cef00524d2d
stage detection "$d" "$dr" inference.yml 28fb721efc3634fc8aa677e474b9602cb815a91cf569ef357a7a553d7b3ce685
stage recognition "$r" "$rr" config.json 6a780e213d7a830058ae1b6899c62cc13ca9c1f0f04ae39a27ebb2610fae7c51
stage recognition "$r" "$rr" inference.json 8e6e12e5d42531840310977fffb58165bf889fc5061408c5a8afdb6985f47fcb
stage recognition "$r" "$rr" inference.pdiparams 63853f062a5f4089befc16f565a68277618e0da5cb45468b49d11079de0ada77
stage recognition "$r" "$rr" inference.yml 2c719dba044c4e2228aef8ff92f5f575394d75d24c16de096a33b7cfd902f66d
echo '8 pinned official runtime files verified before isolation'
