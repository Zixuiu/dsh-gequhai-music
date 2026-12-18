#!/usr/bin/env python3
"""对照已核实清单审计音乐库：找出错版/缺失/标签问题。

对清单每一首，在音乐目录里按 outname 找文件（任意音频扩展名），然后核对：
  - 时长与清单差 ≤ --tol-sec 秒        否则 WRONG_DURATION
  - 标题不含翻唱/伴奏/Remix 等衍生标记  否则 BAD_TAGS
  - 歌手命中（清单第一位歌手）          否则 WRONG_ARTIST
  - 专辑相关（清单给了专辑时）          否则 WRONG_ALBUM
  - 找不到文件                          MISSING
  - 读不到任何标签                      NO_TAGS（时长对但来源不明，建议 strict_fetch 重下）

用法:
  python3 audit_playlist.py playlist.json --music-dir /sdcard/Download/DSH-Go/music
  python3 audit_playlist.py playlist.json --json report.json   # 另存 JSON 报告

playlist.json 格式与 strict_fetch.py 的 tracks.json 相同:
  [{"title","artist","album","dur","outname"}, ...]
（album/dur 缺失时跳过对应检查）

依赖: 仅需 python3 标准库；时长/标签探测优先 ffprobe，其次 mutagen。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

AUDIO_EXTS = (".mp3", ".flac", ".m4a", ".aac", ".wav")

DERIV = re.compile(
    r"伴奏|纯音乐|钢琴版|吉他版|instrumental|karaoke|卡啦|消音|空唱|免唱|"
    r"铃声|加速版|慢速版|变速|remix|DJ版|Rap版|翻自|翻唱|翻奏|演奏|cover|"
    r"slowed|sped|nightcore|live|现场|抖音|bootleg|mashup|extended mix|"
    r"\binst\b|reprise|tribute|acoustic|acustica|卡拉|OK版|降调|升调|"
    r"\d+(?:\.\d+)?\s*[倍xX]|\d+\.\d+x", re.I)


def norm(x: str) -> str:
    x = unicodedata.normalize("NFKC", x or "").lower()
    for a, b in [("–", "-"), ("—", "-"), ("’", "'"), ("‘", "'"),
                 ("“", '"'), ("”", '"'), ("（", "("), ("）", ")")]:
        x = x.replace(a, b)
    return re.sub(r"[\s_\-–—,，。.、/\\()\[\]{}（）【】“”‘’!！?？:：'\"~+&*#]+", "", x)


def dur_secs(text) -> float | None:
    try:
        parts = str(text).strip().split(":")
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        return float(parts[0])
    except Exception:
        return None


def probe(path: Path) -> tuple[float | None, int]:
    if shutil.which("ffprobe"):
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration,bit_rate", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True).stdout.split()
        try:
            return float(out[0]), int(float(out[1]))
        except Exception:
            pass
    try:
        import mutagen
        m = mutagen.File(str(path))
        if m is not None and getattr(m, "info", None) is not None:
            return float(m.info.length), int(getattr(m.info, "bitrate", 0) or 0)
    except Exception:
        pass
    return None, 0


def read_tags(path: Path) -> dict:
    if shutil.which("ffprobe"):
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format_tags=title,artist,album", "-of", "json", str(path)],
            capture_output=True, text=True).stdout
        try:
            tags = (json.loads(out).get("format") or {}).get("tags") or {}
            return {k.lower(): tags.get(k, "") or "" for k in ("title", "artist", "album")}
        except Exception:
            pass
    try:
        import mutagen
        m = mutagen.File(str(path))
        if m is not None and m.tags:
            def g(*keys):
                for k in keys:
                    try:
                        v = m.tags.get(k)
                    except Exception:
                        v = None
                    if v:
                        return str(v[0] if isinstance(v, list) else v)
                return ""
            return {"title": g("title", "\xa9nam", "TIT2"),
                    "artist": g("artist", "\xa9ART", "TPE1"),
                    "album": g("album", "\xa9alb", "TALB")}
    except Exception:
        pass
    return {"title": "", "artist": "", "album": ""}


def artist_ok(want_artist: str, cand_artist: str, cand_title: str = "") -> bool:
    hay = norm(cand_artist + " " + cand_title)
    parts = [p.strip() for p in re.split(r"[/、,，;；+·&]+", want_artist) if p.strip()]
    if not parts:
        return True
    for p in parts:
        loose = re.sub(r"[\(\[（【][^\)\]）】]*[\)\]）】]", "", p)
        if norm(p) in hay or (loose and norm(loose) in hay):
            return True
    return False


def album_related(want_album: str, cand_album: str) -> bool:
    if not want_album or not cand_album:
        return True
    nw, na = norm(want_album), norm(cand_album)
    return nw == na or (nw and na and (nw in na or na in nw))


def find_file(music_dir: Path, outname: str) -> Path | None:
    for ext in AUDIO_EXTS:
        p = music_dir / f"{outname}{ext}"
        if p.exists() and p.stat().st_size > 50_000:
            return p
    return None


def audit_entry(t: dict, music_dir: Path, tol_sec: float) -> dict:
    outname = t.get("outname") or t.get("title", "?")
    r = {"outname": outname, "title": t.get("title"), "artist": t.get("artist"),
         "state": "OK", "detail": ""}
    path = find_file(music_dir, outname)
    if path is None:
        r["state"] = "MISSING"
        return r
    r["file"] = path.name
    got, br = probe(path)
    r["duration"] = round(got, 1) if got else None
    r["bitrate"] = br
    tags = read_tags(path)
    r["tags"] = tags
    if not any(tags.values()):
        r["state"] = "NO_TAGS"
        r["detail"] = "无标签，来源不明"
        return r
    real_title = tags.get("title") or ""
    real_artist = tags.get("artist") or ""
    real_album = tags.get("album") or ""
    # 衍生标记
    want_low = (t.get("title") or "").lower()
    for m in DERIV.finditer(real_title):
        w = m.group(0).lower()
        if w not in want_low:
            r["state"] = "BAD_TAGS"
            r["detail"] = f"标题含衍生标记 {w!r}: {real_title!r}"
            return r
    # 时长
    want = dur_secs(t.get("dur")) if t.get("dur") else None
    if want and got and abs(got - want) > tol_sec:
        r["state"] = "WRONG_DURATION"
        r["detail"] = f"实得{got:.1f}s 基准{want:.0f}s 差{got - want:+.1f}s"
        return r
    # 歌手
    first = (t.get("artist") or "").split("/")[0].strip()
    if first and real_artist and not artist_ok(first, real_artist, real_title):
        r["state"] = "WRONG_ARTIST"
        r["detail"] = f"实得{real_artist!r} 基准{first!r}"
        return r
    # 专辑
    if t.get("album") and real_album and not album_related(t["album"], real_album):
        r["state"] = "WRONG_ALBUM"
        r["detail"] = f"实得{real_album!r} 基准{t['album']!r}"
        return r
    return r


def main() -> int:
    ap = argparse.ArgumentParser(description="对照清单审计音乐库")
    ap.add_argument("playlist_json")
    ap.add_argument("--music-dir", default="/sdcard/Download/DSH-Go/music")
    ap.add_argument("--tol-sec", type=float, default=3.0)
    ap.add_argument("--json", default="", help="另存 JSON 报告路径")
    args = ap.parse_args()

    tracks = json.loads(Path(args.playlist_json).read_text(encoding="utf-8"))
    music_dir = Path(args.music_dir)
    results = [audit_entry(t, music_dir, args.tol_sec) for t in tracks]

    bad = [r for r in results if r["state"] != "OK"]
    for r in results:
        mark = "✅" if r["state"] == "OK" else "❌"
        line = f"{mark} {r['outname']}"
        if r["state"] != "OK":
            extra = f" [{r['state']}]" + (f" {r['detail']}" if r.get("detail") else "")
            line += extra
        elif r.get("duration"):
            line += f"  {r['duration']}s {r.get('bitrate', 0) // 1000}kb"
        print(line, flush=True)
    print(f"\n共 {len(results)} 首：OK {len(results) - len(bad)}，"
          f"问题 {len(bad)}（" + "，".join(
              f"{s}×{sum(1 for r in bad if r['state'] == s)}"
              for s in sorted({r['state'] for r in bad})) + "）")
    if args.json:
        Path(args.json).write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告: {args.json}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
