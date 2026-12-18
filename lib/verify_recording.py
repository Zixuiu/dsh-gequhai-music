#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_recording.py — 校验本地音乐文件是否官方录音（波形互相关法）

背景
    聚合站存在大量带官方标签的「假版」：与官方版同名、同歌手标签、
    时长几乎一样的翻唱/AI 生成版（实测时长差可低至 0.02%）。
    标签和时长校验拦不住这类假版，必须比对音频本身。

方法
    1. 取官方参考音频：
       - iTunes 官方 30s 试听（US / JP / CN 三店，标题+歌手匹配，专辑+时长兜底）
       - 网易云官方条目整曲（fee≠1 时可用，取前 40s 作参考）
    2. 本地文件与参考都解码为 11kHz 单声道、去直流。
    3. FFT 互相关，全偏移搜索（兼容试听从歌曲中段开始的情况），
       取归一化相关峰值。
    4. 判定：
       ≥ 0.85        官方录音
       0.40 ~ 0.85   疑似不同版本（Live / Acoustic / 重制版等，建议人工复核）
       < 0.40        非官方录音（翻唱 / AI 版 / 同名不同歌）

用法
    python3 verify_recording.py <本地文件> [歌名] [歌手] [期望时长 MM:SS]

    python3 verify_recording.py "BLUE - Troye Sivan.mp3"
    python3 verify_recording.py "BLUE - Troye Sivan.mp3" "BLUE" "Troye Sivan" "03:32"

    歌名/歌手缺省时从文件名「歌名 - 歌手.扩展名」或 ID3 标签解析。

依赖
    python3 + numpy + ffmpeg（网络请求走 curl，只用标准库 + numpy）

实测参考值（2026-12）
    同一官方录音（不同编码/码率）:   0.98 ~ 1.00
    同曲不同编曲 / Live / 翻唱弹唱:   0.4 ~ 0.8（少见，取决于编曲差异）
    AI 版 / 完全不同录音:             < 0.3

已知限制
    - 独立音乐人（如 sledg3r / 范倪Liu / WiFi歪歪）iTunes 通常没有，
      走网易云官方条目兜底；网易云 VIP（fee=1）曲目拿不到直链时只能判「无参考」。
    - iTunes 搜索接口约 20 次/分钟限流，批量校验时请求间隔建议 ≥10 秒。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import unicodedata
import urllib.parse
from pathlib import Path

import numpy as np

SR = 11025
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
SEARCH_INTERVAL = 10.0  # iTunes 搜索最小间隔（秒）
EXTS = (".mp3", ".flac", ".m4a", ".aac", ".wav", ".ogg")


# ---------------- 文本归一 ----------------

def norm(x):
    x = unicodedata.normalize("NFKC", x or "").lower()
    for a, b in [("–", "-"), ("—", "-"), ("’", "'"), ("‘", "'"),
                 ("“", '"'), ("”", '"'), ("（", "("), ("）", ")")]:
        x = x.replace(a, b)
    return re.sub(r"[\s_\-–—,，。.、/\\()\[\]{}（）【】“”‘’!！?？:：'\"~+&]",
                  "", x)


def core(x):
    x = re.sub(r"\s*[\(\[（【][^\)\]）】]*[\)\]）】]\s*", " ", x or "")
    x = re.sub(r"\s+[-–—]\s*.*$", " ", x)
    return norm(x)


def dur_secs(t):
    try:
        parts = str(t).strip().split(":")
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    except Exception:
        pass
    return None


# ---------------- 参考源：iTunes ----------------

def itunes_search(term, country):
    url = (f"https://itunes.apple.com/search?term={urllib.parse.quote(term)}"
           f"&country={country}&entity=song&limit=15")
    for _ in range(2):
        r = subprocess.run(["curl", "-s", "--max-time", "25", "-A", UA,
                            "-w", "\n%{http_code}", url],
                           capture_output=True, text=True)
        body, _, code = r.stdout.rpartition("\n")
        if code.strip() == "200":
            try:
                return json.loads(body).get("results", []), True
            except Exception:
                return [], False
        if code.strip() in ("403", "429"):
            time.sleep(90)
            continue
        time.sleep(5)
    return [], False


def artist_ok(want_artist, r):
    hay = norm((r.get("artistName") or "") + " " + (r.get("trackName") or ""))
    parts = [p.strip() for p in re.split(r"[/、,，;；+·&]+", want_artist) if p.strip()]
    if not parts:
        return True
    return any(norm(p) and norm(p) in hay for p in parts)


def title_ok(want, got):
    nw, ng = norm(want), norm(got)
    if not nw or not ng:
        return False
    if nw == ng:
        return True
    cw, cg = core(want), core(got)
    return bool(cw and cg and (cw == cg or cw.startswith(cg) or cg.startswith(cw)))


def pick_itunes(results, title, artist, want_dur, list_album):
    best = None
    for r in results:
        if not r.get("previewUrl") or not artist_ok(artist, r):
            continue
        ttime = (r.get("trackTimeMillis") or 0) / 1000.0
        dt = abs(ttime - want_dur) if (ttime and want_dur) else 9
        if title_ok(title, r.get("trackName") or ""):
            score = (0, dt)
        else:
            ca, la = norm(r.get("collectionName") or ""), norm(list_album or "")
            if la and ca and (la in ca or ca in la) and dt <= 6:
                score = (1, dt)  # 专辑+时长兜底（官方英文曲名等情况）
            else:
                continue
        if best is None or score < best[0]:
            best = (score, r)
    return best[1] if best else None


def itunes_reference(title, artist, want, list_album, last_search):
    for country in ("US", "JP", "CN"):
        if last_search[0]:
            wait = SEARCH_INTERVAL - (time.time() - last_search[0])
            if wait > 0:
                time.sleep(wait)
        results, ok = itunes_search(f"{title} {artist}", country)
        last_search[0] = time.time()
        if not ok:
            continue
        hit = pick_itunes(results, title, artist, want or 0, list_album)
        if hit:
            return (hit["previewUrl"], f"itunes-{country}",
                    f"{hit.get('trackName')}/{hit.get('artistName')}")
    return None, None, None


# ---------------- 参考源：网易云兜底 ----------------

def netease_reference(title, artist, want):
    try:
        url = ("https://music.163.com/api/search/get?s="
               + urllib.parse.quote(f"{title} {artist}") + "&type=1&limit=30&offset=0")
        r = subprocess.run(["curl", "-s", "--max-time", "25", "-A", UA,
                            "-H", "Referer: https://music.163.com/", url],
                           capture_output=True, text=True)
        data = json.loads(r.stdout)
        songs = (data.get("result") or {}).get("songs") or []
    except Exception:
        return None, None
    for s in songs:
        d = (s.get("duration") or 0) / 1000.0
        if not d or not want or abs(d - want) > 3:
            continue
        if not title_ok(title, s.get("name") or ""):
            continue
        arts = norm(" ".join(a.get("name") or "" for a in (s.get("artists") or [])))
        first = artist.split("/")[0].strip()
        if first and norm(first) not in arts:
            continue
        if s.get("fee") == 1:
            continue  # VIP 曲目拿不到直链
        sid = str(s.get("id") or "")
        if not sid:
            continue
        try:
            r2 = subprocess.run(
                ["curl", "-s", "--max-time", "25", "-A", UA,
                 "https://music.163.com/api/song/enhance/player/url?ids=%5B"
                 + sid + "%5D&br=320000"], capture_output=True, text=True)
            item = (json.loads(r2.stdout).get("data") or [{}])[0]
            song_url, size = item.get("url") or "", item.get("size") or 0
        except Exception:
            continue
        if song_url and (not str(size).isdigit() or int(size) >= 200_000):
            return song_url, f"netease:{s.get('name')}"
        time.sleep(0.6)
    return None, None


# ---------------- 波形 ----------------

def decode(path, slice_end=None):
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR),
           "-f", "f32le", "-acodec", "pcm_f32le", "-"]
    if slice_end:
        cmd[3:3] = ["-t", f"{slice_end:.1f}"]
    r = subprocess.run(cmd, capture_output=True)
    x = np.frombuffer(r.stdout, dtype=np.float32).astype(np.float64)
    if len(x) < SR:
        return None
    return x - x.mean()


def best_match(file_sig, ref_sig, topk=60):
    n, m = len(file_sig), len(ref_sig)
    if n < m:
        return -1.0, -1
    N = 1
    while N < n + m:
        N <<= 1
    c = np.fft.irfft(np.fft.rfft(file_sig, N) * np.conj(np.fft.rfft(ref_sig, N)),
                     N)[:n - m + 1]
    idx = np.argsort(c)[::-1][:topk * 4]
    best, best_k, seen = -1.0, -1, []
    for k in idx:
        k = int(k)
        if any(abs(k - s) < m // 4 for s in seen):
            continue
        seen.append(k)
        w = file_sig[k:k + m]
        den = np.linalg.norm(w) * np.linalg.norm(ref_sig)
        v = float(np.dot(w, ref_sig) / den) if den > 0 else -1.0
        if v > best:
            best, best_k = v, k
        if len(seen) >= topk:
            break
    return best, best_k


def verdict(score):
    if score >= 0.85:
        return "官方录音"
    if score >= 0.40:
        return "疑似不同版本"
    return "非官方录音"


# ---------------- 元数据 ----------------

def meta_from_tags(path):
    try:
        import mutagen
        m = mutagen.File(str(path))
        if m is None or not m.tags:
            return "", "", ""
        tags = m.tags
        if hasattr(tags, "get"):
            t = tags.get("\xa9nam") or tags.get("TIT2") or ""
            a = tags.get("\xa9ART") or tags.get("TPE1") or ""
            al = tags.get("\xa9alb") or tags.get("TALB") or ""
            conv = lambda v: str(v[0]) if isinstance(v, list) and v else str(v or "")
            return conv(t), conv(a), conv(al)
    except Exception:
        pass
    return "", "", ""


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    path = Path(sys.argv[1])
    if not path.exists():
        # 允许只给文件名主体，在常见目录找
        for d in ("/sdcard/Download/DSH-Go/music", "."):
            q = Path(d) / path.name
            if q.exists():
                path = q
                break
        else:
            print(f"文件不存在: {path}")
            sys.exit(2)

    title, artist, album = meta_from_tags(path)
    stem = path.stem
    if " - " in stem and not title:
        title, artist = [x.strip() for x in stem.split(" - ", 1)]
    if len(sys.argv) > 2:
        title = sys.argv[2] or title
    if len(sys.argv) > 3:
        artist = sys.argv[3] or artist
    want = dur_secs(sys.argv[4]) if len(sys.argv) > 4 else None
    if not want:
        try:
            import mutagen
            m = mutagen.File(str(path))
            if m is not None and getattr(m, "info", None) is not None:
                want = int(m.info.length)
        except Exception:
            pass

    print(f"文件: {path.name}")
    print(f"歌名: {title!r}  歌手: {artist!r}  期望时长: {want}s")
    if not title:
        print("无法确定歌名，请作为第 2 个参数传入")
        sys.exit(2)

    last = [0.0]
    ref, src, rname = itunes_reference(title, artist, want, album, last)
    if not ref:
        ref, rname = netease_reference(title, artist, want or 0)
        src = "netease" if ref else None
    if not ref:
        print("❌ 找不到官方参考（iTunes 三店 + 网易云均无），无法校验")
        sys.exit(1)
    print(f"参考: {src} {rname!r}")

    tmp = "/tmp/.verify_ref.bin"
    r = subprocess.run(["curl", "-sL", "--max-time", "90", "-A", UA, "-o", tmp, ref],
                       capture_output=True)
    if r.returncode != 0 or not Path(tmp).exists():
        print("❌ 参考音频下载失败")
        sys.exit(1)
    fsig = decode(path)
    rsig = decode(tmp, slice_end=40 if src == "netease" else None)
    Path(tmp).unlink(missing_ok=True)
    if fsig is None or rsig is None:
        print("❌ 解码失败（需要 ffmpeg）")
        sys.exit(1)

    score, off = best_match(fsig, rsig)
    v = verdict(score)
    mark = {"官方录音": "✅", "疑似不同版本": "⚠️"}.get(v, "❌")
    print(f"{mark} {v}  互相关={score:.3f}"
          + (f"  参考起点在文件 {off / SR:.1f}s 处" if off >= 0 else ""))
    sys.exit(0 if v == "官方录音" else 1)


if __name__ == "__main__":
    main()
