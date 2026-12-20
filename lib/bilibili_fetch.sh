#!/bin/bash
# =====================================================================
# dsh-gequhai-music: B 站备用渠道单首下载
# =====================================================================
# 用法: bash lib/bilibili_fetch.sh "<B站视频URL>" "<输出文件名(不含扩展名)>" [期望时长秒] [歌手] [专辑]
# 示例: bash lib/bilibili_fetch.sh "https://www.bilibili.com/video/av82156553" "Coming Down - KIDDO" 167 "KIDDO/GASHI" "Coming Down"
# 输出: $MUSIC_DIR/<输出文件名>.mp3 (320k, 默认 /sdcard/Download/DSH-Go/music, 可用环境变量 MUSIC_DIR 覆盖)
# 校验: 时长与期望差 ≤3s(绝对秒) + 解码 + 音量检测, 任一不过不入库存文件
# 注意: 选源规则见 README「B 站备用渠道」——官方账号 > 高播放量 Hi-Res 频道 > 时长吻合的 MV
# =====================================================================
set -u

URL="$1"
OUTNAME="$2"
EXPECT="${3:-}"
ARTIST="${4:-}"
ALBUM="${5:-}"
MUSIC_DIR="${MUSIC_DIR:-/sdcard/Download/DSH-Go/music}"

if [ -z "${URL:-}" ] || [ -z "${OUTNAME:-}" ]; then
  echo "用法: bash $0 '<B站视频URL>' '<输出文件名(不含扩展名)>' [期望时长秒] [歌手] [专辑]"
  echo "示例: bash $0 'https://www.bilibili.com/video/av82156553' 'Coming Down - KIDDO' 167 'KIDDO/GASHI' 'Coming Down'"
  exit 1
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$MUSIC_DIR"

echo "[$OUTNAME] step1: yt-dlp 下载 bestaudio"
# PATH 里没有 yt-dlp 命令, 必须 python3 -m yt_dlp; </dev/null 防吞 stdin
if ! timeout 300 python3 -m yt_dlp -f bestaudio --no-playlist --retries 3 --socket-timeout 30 \
    -o "$WORK/src.%(ext)s" "$URL" </dev/null; then
  echo "[$OUTNAME] ❌ 下载失败"
  exit 1
fi
SRC=$(ls "$WORK"/src.* 2>/dev/null | head -1)
[ -z "$SRC" ] && { echo "[$OUTNAME] ❌ 未拿到下载文件"; exit 1; }

probe_dur() { ffprobe -v error -show_entries format=duration -of csv=p=0 "$1" 2>/dev/null | cut -d. -f1; }

echo "[$OUTNAME] step2: 时长校验"
DUR=$(probe_dur "$SRC")
[ -z "$DUR" ] && { echo "[$OUTNAME] ❌ 时长解析失败"; exit 1; }
echo "[$OUTNAME] 下载时长: ${DUR}s"
if [ -n "$EXPECT" ]; then
  DIFF=$(( DUR > EXPECT ? DUR - EXPECT : EXPECT - DUR ))
  if [ "$DIFF" -gt 3 ]; then
    echo "[$OUTNAME] ❌ 时长与期望差 ${DIFF}s (>3s), 拒收——可能是错版"
    exit 1
  fi
  echo "[$OUTNAME] ✅ 时长差 ${DIFF}s ≤3s"
fi

echo "[$OUTNAME] step3: 转 320k mp3 + 写标签"
# title = 输出文件名最后一个「 - 」之前的部分; 歌手/专辑由参数传入
TITLE="${OUTNAME% - *}"
META=(-metadata title="$TITLE")
[ -n "$ARTIST" ] && META+=(-metadata artist="$ARTIST")
[ -n "$ALBUM" ] && META+=(-metadata album="$ALBUM")
if ! ffmpeg -nostdin -v error -y -i "$SRC" -c:a libmp3lame -b:a 320k \
    "${META[@]}" "$WORK/out.mp3" </dev/null; then
  echo "[$OUTNAME] ❌ 转码失败"
  exit 1
fi

echo "[$OUTNAME] step4: 解码 + 音量 + 时长复核"
DEC=$(ffmpeg -nostdin -v error -i "$WORK/out.mp3" -f null - </dev/null 2>&1)
[ -n "$DEC" ] && { echo "[$OUTNAME] ❌ 解码有错误: $DEC"; exit 1; }
VOL=$(ffmpeg -nostdin -i "$WORK/out.mp3" -af volumedetect -f null - </dev/null 2>&1 | grep mean_volume | awk '{print $5}')
echo "[$OUTNAME] mean_volume=${VOL}dB"
case "$VOL" in
  ""|-[5-9][0-9]*) echo "[$OUTNAME] ❌ 音量异常(疑似静音/坏文件): '${VOL}'"; exit 1 ;;
esac
ODUR=$(probe_dur "$WORK/out.mp3")
if [ -n "$EXPECT" ] && [ -n "$ODUR" ]; then
  ODIF=$(( ODUR > EXPECT ? ODUR - EXPECT : EXPECT - ODUR ))
  [ "$ODIF" -gt 3 ] && { echo "[$OUTNAME] ❌ 转码后时长差 ${ODIF}s, 异常"; exit 1; }
fi

echo "[$OUTNAME] step5: 入库"
TARGET="$MUSIC_DIR/$OUTNAME.mp3"
if [ -f "$TARGET" ]; then
  OLD="$TARGET.old-$(date +%Y%m%d%H%M%S)"
  mv "$TARGET" "$OLD"
  echo "[$OUTNAME] 旧文件已备份: $OLD"
fi
mv "$WORK/out.mp3" "$TARGET"
FDUR=$(probe_dur "$TARGET")
FSIZE=$(stat -c%s "$TARGET")
echo "[$OUTNAME] ✅ 完成: $TARGET (${FDUR}s, ${FSIZE} 字节, 320k mp3)"
