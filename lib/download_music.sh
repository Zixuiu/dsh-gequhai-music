#!/bin/bash
# =====================================================================
# dsh-gequhai-music: 从 gequhai.com 下载单首歌曲
# =====================================================================
# 用法：bash lib/download_music.sh "<gequhai 播放页URL>" "<输出文件名(不含扩展名)>"
# 示例：bash lib/download_music.sh "https://www.gequhai.com/play/493403" "24K Magic"
# 输出：/sdcard/Download/DSH-Go/music/<输出文件名>.<mp3|aac>
# =====================================================================
set -u

PLAY_URL="$1"
OUTNAME="$2"
MUSIC_DIR="/sdcard/Download/DSH-Go/music"
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

mkdir -p "$MUSIC_DIR"

if [ -z "$PLAY_URL" ] || [ -z "$OUTNAME" ]; then
  echo "用法：bash $0 '<gequhai播放页URL>' '<输出文件名>'"
  echo "示例：bash $0 'https://www.gequhai.com/play/493403' '24K Magic'"
  exit 1
fi

COOKIE=$(mktemp)
trap 'rm -f "$COOKIE"' EXIT

echo "[$OUTNAME] step1: 访问播放页并建立会话 Cookie"
curl -sL --max-time 20 -c "$COOKIE" -b "$COOKIE" -A "$UA" "$PLAY_URL" -o /tmp/page_$$.html
HTML=$(cat /tmp/page_$$.html)

# 解析 play_id（哈希，不是数字 mp3_id）和 mp3_type
PID=$(echo "$HTML" | grep -oE "play_id = '([^']+)'" | head -1 | sed "s/play_id = '//;s/'//")
MT=$(echo "$HTML" | grep -oE "mp3_type = [0-9]+" | head -1 | grep -oE "[0-9]+")
TITLE=$(echo "$HTML" | grep -oE 'mp3_title":"[^"]+' | head -1 | sed 's/mp3_title":"//')
AUTHOR=$(echo "$HTML" | grep -oE 'mp3_author":"[^"]+' | head -1 | sed 's/mp3_author":"//')

if [ -z "$PID" ]; then
  echo "[$OUTNAME] ❌ 失败：播放页未找到 play_id，可能歌曲未收录或页面结构变动"
  exit 1
fi
echo "[$OUTNAME] play_id=$PID  mp3_type=$MT  title=$TITLE  author=$AUTHOR"

echo "[$OUTNAME] step2: 调用 /api/music 获取真实音频直链"
API=$(curl -s --max-time 25 -b "$COOKIE" -c "$COOKIE" -X POST -A "$UA" \
  -H "Accept: application/json, text/javascript, */*; q=0.01" \
  -H "X-Requested-With: http" \
  -H "X-Custom-Header: Key" \
  -H "Referer: $PLAY_URL" \
  -H "Origin: https://www.gequhai.com" \
  -H "Content-Type: application/x-www-form-urlencoded; charset=UTF-8" \
  -d "id=$PID&type=$MT" \
  "https://www.gequhai.com/api/music")
CODE=$(echo "$API" | grep -oE '"code":[0-9]+' | head -1 | grep -oE "[0-9]+")
URL=$(echo "$API" | grep -oE '"url":"[^"]+' | head -1 | sed 's/"url":"//; s/\\//g')

if [ "$CODE" != "200" ] || [ -z "$URL" ]; then
  echo "[$OUTNAME] ❌ 失败：/api/music 返回 code=$CODE body=$API"
  echo "   提示：若 code=403 或 body 为空，可能触发频率限制，请等待 15~20 秒后重新运行本脚本（会刷新 play_id）"
  exit 1
fi
echo "[$OUTNAME] 音频直链：$URL"

echo "[$OUTNAME] step3: 下载音频（绕过 kuwo.cn CDN 防盗链）"
EXT="${URL##*.}"
[ -z "$EXT" ] && EXT="aac"
OUTFILE="$MUSIC_DIR/${OUTNAME}.${EXT}"

# ⚠️ 关键：Referer 必须是 kuwo.cn，不能带 Origin: gequhai.com，
#       同时加 Accept-Encoding: identity + Range: bytes=0-
#       否则 car-er/car-lv 节点会返回 HTTP 403
curl -sL --max-time 60 -A "$UA" \
  -H "Referer: https://www.kuwo.cn/" \
  -H "Accept: audio/mpeg, audio/*, */*; q=0.01" \
  -H "Accept-Encoding: identity" \
  -H "Range: bytes=0-" \
  -o "$OUTFILE" "$URL"

HTTP=$(curl -sL --max-time 60 -o /dev/null -w "%{http_code}" -A "$UA" \
  -H "Referer: https://www.kuwo.cn/" \
  -H "Accept-Encoding: identity" \
  -H "Range: bytes=0-" \
  "$URL")

SIZE=$(wc -c < "$OUTFILE" 2>/dev/null || echo 0)
echo "[$OUTNAME] 保存：$OUTFILE  HTTP=$HTTP  大小=$SIZE 字节"

if [ "$SIZE" = "0" ] || [ "$HTTP" != "200" ] && [ "$HTTP" != "206" ]; then
  echo "[$OUTNAME] ⚠️  下载可能未成功，HTTP=$HTTP 大小=$SIZE"
  exit 1
fi

echo "[$OUTNAME] ✅ 下载完成"
