#!/bin/bash
# Docker Rootless 安装与启动脚本
# 用法: bash scripts/setup-docker.sh
set -e

DOCKER_DIR="$HOME/docker/docker"
DOCKER_DATA="$HOME/.docker-rootless"
DOCKER_VERSION="27.3.1"
ROOTLESSKIT_VERSION="v2.3.1"
SLIRP4NETNS_VERSION="v1.3.1"

echo "=== 第 1 步：下载 Docker 静态二进制 ==="
if [ ! -f "$DOCKER_DIR/docker" ]; then
    mkdir -p "$DOCKER_DIR"
    curl -fsSL "https://download.docker.com/linux/static/stable/x86_64/docker-${DOCKER_VERSION}.tgz" -o /tmp/docker.tgz
    tar xzf /tmp/docker.tgz -C /tmp
    mv /tmp/docker/* "$DOCKER_DIR/"
    rm -rf /tmp/docker /tmp/docker.tgz
    echo "Docker $DOCKER_VERSION 安装完成"
else
    echo "Docker 已安装: $($DOCKER_DIR/docker --version)"
fi

echo ""
echo "=== 第 2 步：下载 rootlesskit + slirp4netns ==="
if [ ! -f "$DOCKER_DIR/rootlesskit" ]; then
    curl -fsSL "https://github.com/rootless-containers/rootlesskit/releases/download/${ROOTLESSKIT_VERSION}/rootlesskit-x86_64.tar.gz" -o /tmp/rootlesskit.tar.gz
    tar xzf /tmp/rootlesskit.tar.gz -C "$DOCKER_DIR"
    rm /tmp/rootlesskit.tar.gz
    echo "rootlesskit 安装完成"
fi

if [ ! -f "$DOCKER_DIR/slirp4netns" ]; then
    curl -fsSL "https://github.com/rootless-containers/slirp4netns/releases/download/${SLIRP4NETNS_VERSION}/slirp4netns-x86_64" -o "$DOCKER_DIR/slirp4netns"
    chmod +x "$DOCKER_DIR/slirp4netns"
    echo "slirp4netns 安装完成"
fi

echo ""
echo "=== 第 3 步：创建数据目录 ==="
mkdir -p "$DOCKER_DATA/data" "$DOCKER_DATA/run"

echo ""
echo "=== 第 4 步：启动 rootless Docker daemon ==="
export PATH="$DOCKER_DIR:$PATH"

# 杀掉已有的 dockerd
pkill -f "dockerd.*docker-rootless" 2>/dev/null || true
sleep 1

rootlesskit \
  --net=slirp4netns \
  --disable-host-loopback \
  --port-driver=builtin \
  --copy-up=/etc \
  --copy-up=/run \
  --single-entrypoint \
  dockerd \
  --data-root "$DOCKER_DATA/data" \
  --exec-root "$DOCKER_DATA/run" \
  --storage-driver vfs \
  --host "unix://$DOCKER_DATA/run/docker.sock" \
  --pidfile "$DOCKER_DATA/run/docker.pid" \
  --bridge none \
  --iptables=false \
  --log-level warn \
  > /tmp/dockerd-rootless.log 2>&1 &

sleep 3

echo ""
echo "=== 第 5 步：验证 ==="
export DOCKER_HOST="unix://$DOCKER_DATA/run/docker.sock"
docker version 2>&1 | head -5

echo ""
echo "=== 第 6 步：安装 docker-compose ==="
if [ ! -f "$DOCKER_DIR/docker-compose" ]; then
    curl -fsSL "https://github.com/docker/compose/releases/download/v2.32.4/docker-compose-linux-x86_64" -o "$DOCKER_DIR/docker-compose"
    chmod +x "$DOCKER_DIR/docker-compose"
    echo "docker-compose 安装完成"
fi

echo ""
echo "✅ Docker Rootless 安装完成！"
echo ""
echo "使用方法："
echo "  export PATH=$DOCKER_DIR:\$PATH"
echo "  export DOCKER_HOST=unix://$DOCKER_DATA/run/docker.sock"
echo "  docker ps"
echo "  docker-compose up -d"
