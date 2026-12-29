#!/usr/bin/env bash
# TASK-031：部署主机隔离现场验证——Socket 持有者、Docker API 不对外、沙箱基线。
#
# 在部署主机上运行：./scripts/verify_host_isolation.sh
# 输出报告；任一断言失败退出码 1（供发布前检查使用）。
set -u
cd "$(dirname "$0")/.."

REPO_ROOT="$(pwd)"
fail=0
REQUIRE_LIVE=0
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
JSON_OUT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --require-live-containers) REQUIRE_LIVE=1 ;;
    --compose-file) shift; COMPOSE_FILE="$1" ;;
    --json-out) shift; JSON_OUT="$1" ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
  shift
done

echo "== 主机隔离验证（TASK-031）=="

# 1) Socket 持有者清单（compose 静态）
echo -n "1. Socket 持有者清单: "
holders=$(awk '
  { sub(/\r$/, "") }
  /^  [a-z][a-z0-9-]*:$/ { svc=$1 }
  /\/var\/run\/docker\.sock/ { gsub(":", "", svc); print svc }
' "$COMPOSE_FILE" | sort -u | tr '\n' ' ' | sed 's/ *$//')
expected="api environment-builder kernel-worker lab-worker practice-worker worker"
if [ "$holders" = "$expected" ]; then
  echo "OK ($holders)"
else
  echo "FAIL：实际 [$holders]，预期 [$expected]"
  fail=1
fi

# 2) Docker API 不对网络开放（2375/2376 无监听）
echo -n "2. Docker API 网络暴露: "
if command -v ss >/dev/null 2>&1; then
  open_ports=$(ss -lnt 2>/dev/null | grep -E ':(2375|2376)\b' || true)
else
  open_ports=$(netstat -lnt 2>/dev/null | grep -E ':(2375|2376)\b' || true)
fi
if [ -z "$open_ports" ]; then
  echo "OK（无 2375/2376 监听）"
else
  echo "FAIL：$open_ports"
  fail=1
fi

# 2b) daemon 配置未启用 tcp hosts
echo -n "2b. dockerd 配置 hosts: "
daemon_conf="/etc/docker/daemon.json"
if [ -f "$daemon_conf" ] && grep -q '"hosts"' "$daemon_conf" 2>/dev/null; then
  echo "FAIL：$daemon_conf 含 hosts 配置，请确认不含 tcp://"
  fail=1
else
  echo "OK（未启用 tcp hosts）"
fi

# 3) 学生容器沙箱基线（代码静态断言）
echo -n "3. 判题容器隔离参数: "
missing=""
for flag in '"--network", "none"' '"--cap-drop", "ALL"' '"--security-opt", "no-new-privileges"' '"--read-only"' '"--pids-limit"' '"--user", "1000:1000"'; do
  grep -qF "$flag" backend/app/worker/judge_worker.py || missing="$missing $flag"
done
if [ -z "$missing" ]; then
  echo "OK"
else
  echo "FAIL：缺失$missing"
  fail=1
fi

# 4) 全仓无 --privileged / host 网络
echo -n "4. 仓库无 privileged/host 网络: "
hits=$(grep -rn -- "--privileged" backend/app/ 2>/dev/null | grep -v test || true)
hostnet=$(grep -rn '"--network", "host"' backend/app/ 2>/dev/null | grep -v test || true)
if [ -z "$hits$hostnet" ]; then
  echo "OK"
else
  echo "FAIL：$hits $hostnet"
  fail=1
fi

# 5) 运行时：抽查判题 / 内核 / 实验三类学生沙箱的隔离参数与归属标签
echo -n "5. 运行中沙箱容器抽查: "
if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  echo "跳过（Docker daemon 不可达）"
  if [ "$REQUIRE_LIVE" -eq 1 ]; then
    echo "FAIL：--require-live-containers 要求可达的 Docker daemon 与真实样本"
    fail=1
  fi
else
  checked_judge=0; checked_kernel=0; checked_lab=0; checked_bad=0
  names=$(docker ps --format '{{.Names}}' 2>/dev/null | head -50)
  for name in $names; do
    labels=$(docker inspect --format '{{range $k,$v := .Config.Labels}}{{$k}}={{$v}};{{end}}' "$name" 2>/dev/null || true)
    kind=""
    case "$name" in
      dai-judge-*) kind="judge" ;;
      dai-kernel-*|dai-kernel:*) kind="kernel" ;;
    esac
    case "$labels" in
      *dai.task_type=kernel*) kind="kernel" ;;
      *dai.task_type=lab*) kind="lab" ;;
      *dai.task_type=judge*) kind="judge" ;;
    esac
    [ -z "$kind" ] && continue
    inspect=$(docker inspect --format '{{.HostConfig.NetworkMode}}|{{.HostConfig.CapDrop}}|{{.HostConfig.ReadonlyRootfs}}|{{.HostConfig.PidsLimit}}|{{.HostConfig.Privileged}}' "$name" 2>/dev/null)
    ok=1
    IFS='|' read -r net cap ro pids priv <<EOF
$inspect
EOF
    [ "$net" = "none" ] || ok=0
    case "$cap" in
      *ALL*) ;;
      *) ok=0 ;;
    esac
    [ "$ro" = "true" ] || ok=0
    case "$pids" in
      ''|*[!0-9]*) ok=0 ;;
      *) [ "$pids" -gt 0 ] || ok=0 ;;
    esac
    [ "$priv" = "false" ] || ok=0
    # 归属标签：实例、任务类型、执行标识
    case "$labels" in
      *dai.instance_id=*) ;;
      *) ok=0 ;;
    esac
    case "$labels" in
      *dai.task_type=*) ;;
      *) ok=0 ;;
    esac
    case "$labels" in
      *dai.execution_id=*) ;;
      *) ok=0 ;;
    esac
    # 挂载限制：学生沙箱不得挂载 docker.sock
    if docker inspect --format '{{range .Mounts}}{{.Source}};{{end}}' "$name" 2>/dev/null | grep -q 'docker.sock'; then
      ok=0
    fi
    if [ "$ok" -eq 1 ]; then
      case "$kind" in
        judge) checked_judge=$((checked_judge + 1)) ;;
        kernel) checked_kernel=$((checked_kernel + 1)) ;;
        lab) checked_lab=$((checked_lab + 1)) ;;
      esac
    else
      checked_bad=$((checked_bad + 1))
      echo "FAIL：$name($kind) inspect=$inspect labels=$labels"
      fail=1
    fi
  done
  if [ "$checked_bad" -eq 0 ]; then
    echo "OK（判题 $checked_judge / 内核 $checked_kernel / 实验 $checked_lab）"
  fi
  if [ "$REQUIRE_LIVE" -eq 1 ]; then
    [ "$checked_judge" -gt 0 ] || { echo "FAIL：--require-live-containers 缺少运行中判题容器样本"; fail=1; }
    [ "$checked_kernel" -gt 0 ] || { echo "FAIL：--require-live-containers 缺少运行中内核容器样本"; fail=1; }
    [ "$checked_lab" -gt 0 ] || { echo "FAIL：--require-live-containers 缺少运行中实验容器样本"; fail=1; }
  fi
fi

# 6) 编排中不得使用 privileged 或 host 网络
echo -n "6. 编排无 privileged / host 网络: "
if grep -nE '^\s*privileged:\s*true|network_mode:\s*host' "$COMPOSE_FILE" >/dev/null 2>&1; then
  echo "FAIL：$COMPOSE_FILE 含 privileged 或 host network"
  fail=1
else
  echo "OK"
fi

# 7) 服务挂载边界：只有明确的执行服务持有 docker.sock；前端/数据库/缓存不得持有
echo -n "7. 非执行服务无 docker.sock: "
bad_mount=$(awk '
  { sub(/\r$/, "") }
  /^  [a-z][a-z0-9-]*:$/ { svc=$1; gsub(":", "", svc) }
  /\/var\/run\/docker\.sock/ { if (svc=="frontend" || svc=="mysql" || svc=="redis" || svc=="migrate" || svc=="ai-worker" || svc=="account-worker") print svc }
' "$COMPOSE_FILE" | tr '\n' ' ')
if [ -z "$bad_mount" ]; then
  echo "OK"
else
  echo "FAIL：$bad_mount"
  fail=1
fi

# 8) 可选 GPU 设备台账（仅当部署配置了 GPU_DEVICES 时核对 /dev 设备存在）
if [ -n "${GPU_DEVICES:-}" ]; then
  echo -n "8. GPU 设备存在性: "
  gpu_fail=0
  for dev in $(printf '%s' "$GPU_DEVICES" | tr ',' ' '); do
    case "$dev" in
      *[!0-9a-zA-Z_-]*) echo "FAIL：非法 GPU 标识 $dev"; gpu_fail=1; continue ;;
    esac
    case "$dev" in
      [0-9]*) path="/dev/nvidia$dev" ;;
      *) path="/dev/$dev" ;;
    esac
    [ -e "$path" ] || { echo "FAIL：缺少 $path"; gpu_fail=1; }
  done
  if [ "$gpu_fail" -eq 0 ]; then echo "OK（$GPU_DEVICES）"; else fail=1; fi
fi

if [ -n "$JSON_OUT" ]; then
  mkdir -p "$(dirname "$JSON_OUT")"
  printf '{"generated_at":"%s","ok":%s,"compose_file":"%s","require_live_containers":%s}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$([ "$fail" -eq 0 ] && echo true || echo false)" "$COMPOSE_FILE" "$([ "$REQUIRE_LIVE" -eq 1 ] && echo true || echo false)" > "$JSON_OUT"
fi

if [ "$fail" -eq 0 ]; then
  echo "全部通过。"
else
  echo "存在失败项，禁止发布。"
fi
exit "$fail"
