#!/bin/sh
# 03.2 网关信任链：仅当部署方登记了可信网关 CIDR 时渲染 real_ip 配置。
# 未设置 DAI_TRUSTED_GATEWAY_CIDRS 时保留默认直连配置（直接使用本层 peer）。
set -eu

TEMPLATE="/etc/nginx/templates/dai-default.conf.template"
TARGET="/etc/nginx/conf.d/default.conf"

if [ -z "${DAI_TRUSTED_GATEWAY_CIDRS:-}" ]; then
  exit 0
fi

if [ ! -f "$TEMPLATE" ] || [ ! -f "$TARGET" ]; then
  exit 0
fi

block=""
old_ifs="$IFS"
IFS=','
for raw in $DAI_TRUSTED_GATEWAY_CIDRS; do
  cidr=$(printf '%s' "$raw" | tr -d ' ')
  [ -z "$cidr" ] && continue
  case "$cidr" in
    *[!0-9a-fA-F:./]*) echo "invalid trusted gateway cidr: $cidr" >&2; exit 1 ;;
  esac
  case "$cidr" in
    0.0.0.0/0|::/0) echo "trusted gateway cidrs must not trust all addresses" >&2; exit 1 ;;
  esac
  block="${block}    set_real_ip_from ${cidr};
"
done
IFS="$old_ifs"

if [ -z "$block" ]; then
  exit 0
fi

tmp="/etc/nginx/conf.d/.default.conf.$$"
{
  printf '%s' "$block"
  printf '    real_ip_header X-Forwarded-For;\n    real_ip_recursive on;\n'
  grep -v '^# __DAI_GATEWAY_REAL_IP__$' "$TEMPLATE"
} > "$tmp"
mv "$tmp" "$TARGET"
echo "rendered nginx gateway trust config (${DAI_TRUSTED_GATEWAY_CIDRS})"
