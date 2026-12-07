#!/bin/bash
# =====================================================================
# dsh-gequhai-music: 批量下载多首歌曲
# =====================================================================
# 用法：bash lib/batch_download.sh "<播放页URL>|<输出文件名>" 每行一首
# 示例：
#   https://www.gequhai.com/play/493403|24K Magic
#   https://www.gequhai.com/play/101|IF YOU
# =====================================================================
set -u

MUSIC_DIR="/sdcard/Download/DSH-Go/music"
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
mkdir -p "$MUSIC_DIR"

DATA="${1:-}"
if [ -z "$DATA" ]; then
  echo "用法：bash $0 '<播放页URL>|<输出文件名>'"
  echo "可多行输入，Ctrl+D 结束"
  DATA=$(cat)
fi

echo "$DATA" | while IFS='|' read -r url out; do
  [ -z "$url" ] && continue
  echo "############################################"
  echo "DOWNLOADING: $out  ($url)"
  bash "$(dirname "$0")/download_music.sh" "$url" "$out"
  RC=$?
  echo "exit=$RC"
  echo
  # 歌曲之间休眠 2 秒，避免 /api/music 频率限制
  sleep 2
done

echo "========== 批量下载完毕 =========="
ls -lh "$MUSIC_DIR"
