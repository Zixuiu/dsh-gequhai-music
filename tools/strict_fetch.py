#!/usr/bin/env python3
"""严格找版下载：按「已核实清单」定位正版并下载，杜绝错版/翻唱/衍生版入库。

方法论（详见仓库 README「正确找版方法」）：
  先有标准答案（清单时长），再去拿文件，最后硬核对：
    - 时长与基准差 ≤ --tol-sec 秒（绝对秒数，不是百分比！）
    - 标题主体一致、歌手命中、专辑相关（可 --allow-other-album 放宽）
    - 翻唱/伴奏/Remix/Live/变速等衍生标记一律拒收（清单标题本身要求的除外）
    - 与旧文件 md5 相同 = 源里没有新版本，还原旧文件并如实报告
    - 旧文件先备份，全部候选失败自动还原

用法:
  python3 strict_fetch.py tracks.json [--music-dir DIR] [--backup-dir DIR]
                                      [--tol-sec 3] [--allow-other-album]

tracks.json 为数组，每项:
  {
    "title": "絆",                  # 必填，清单歌名
    "artist": "miu-clips",          # 必填，清单歌手（/ 分隔多歌手）
    "album": "Rhythm of My Heart",  # 选填，清单专辑
    "dur": "04:31",                 # 必填，已核实时长（基准）
    "outname": "絆 - miu-clips",    # 必填，输出文件名（不含扩展名）
    "gequhai_play_id": "141739",    # 选填，已知歌曲海播放页数字 ID
    "netease_id": "618325"          # 选填，已知网易云 id
  }

源顺序: 歌曲海(指定页/搜索) → 网易云(fee=1 VIP 自动跳过) → 酷我。
依赖: 仅需 python3 标准库；时长探测优先 ffprobe，其次 mutagen（都无则跳过时长校验并警告）。

⚠️ 假版重下规则（2026-12-21 天若有情案例）:
  - 时长/标签全对的假版，重下同一个源无效（歌曲海同名条目之间互相关仅 0.011）。
  - VIP 曲目拿不到官方参考时，可用用户手机原有的原始文件（非聚合站来源）作基准:
    与官方条目时长差 ≤0.1s + 标签含官方 OST 名 + 与所有候选互相关 <0.4 → 裁定官方，复制入库。
  - 详见 README「案例：天若有情 - 黄丽玲」。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
AUDIO_EXTS = (".mp3", ".flac", ".m4a", ".aac", ".wav")

# 衍生版本标记：候选标题/专辑里出现即拒收（清单标题本身要求的除外）
# 2026-12-21 假版事故补充：「DJ LayE版」逃过旧 `DJ版` 字面匹配；「隐藏和声」版不是原曲
DERIV = re.compile(
    r"伴奏|纯音乐|钢琴版|吉他版|instrumental|karaoke|卡啦|消音|空唱|免唱|"
    r"铃声|加速版|慢速版|变速|remix|DJ.{0,8}版|Rap版|翻自|翻唱|翻奏|演奏|cover|"
    r"slowed|sped|nightcore|live|现场|抖音|bootleg|mashup|extended mix|"
    r"\binst\b|reprise|tribute|acoustic|acustica|卡拉|OK版|降调|升调|"
    r"隐藏和声|和声版|试听|片段|"
    r"\d+(?:\.\d+)?\s*[倍xX]|\d+\.\d+x", re.I)

# 码率下限：59kbps 的「凑热闹 (DJ LayE版)」类低质转码一律拒收（2026-12-21 事故）
MIN_BITRATE = 64_000


# ---------- 基础工具 ----------

def norm(x: str) -> str:
    x = unicodedata.normalize("NFKC", x or "").lower()
    for a, b in [("–", "-"), ("—", "-"), ("’", "'"), ("‘", "'"),
                 ("“", '"'), ("”", '"'), ("（", "("), ("）", ")")]:
        x = x.replace(a, b)
    return re.sub(r"[\s_\-–—,，。.、/\\()\[\]{}（）【】“”‘’!！?？:：'\"~+&*#]+", "", x)


def core(text: str) -> str:
    """标题主体：去括号补充、去 - 后面的内容。"""
    text = re.sub(r"\s*[\(\[（【][^\)\]）】]*[\)\]）】]\s*", " ", text or "")
    text = re.sub(r"\s+[-–—]\s*.*$", " ", text)
    return norm(text)


# 英文虚词：拆词后剔除，避免 "as/it/was" 这类碎片造成误放行
_STOP = {"the", "a", "an", "is", "it", "was", "of", "in", "on", "to", "and",
         "my", "me", "i", "we", "you", "at", "be", "do", "go", "so", "up",
         "us", "or", "no", "for", "with", "from", "as", "ah", "oh", "la", "ha"}


def title_tokens(title: str) -> list[str]:
    """清单标题拆成匹配 token：括号/竖线/分隔符里的内容各自成 token。
    例：岔(暧昧|Some) → [岔, 暧昧, some]；跨语言曲名（썸/Some/暧昧）也能命中。"""
    toks = []
    for p in re.split(r"[\(\[（【|/、,，;；\s]+", title or ""):
        p = re.sub(r"[\)\]）】]", "", p).strip()
        if not p:
            continue
        n = norm(p)
        if not n:
            continue
        if re.fullmatch(r"[a-z]+", n) and (len(n) < 2 or n in _STOP):
            continue
        toks.append(n)
    return toks


def title_tokens_ok(want_title: str, cand_text: str) -> bool:
    """清单标题至少一个实质 token 须出现在候选文本里——防「同歌手不同歌」。
    2026-12-21 事故：请求 Young 下回 Closer（歌手标签一样、时长基准缺失时全过）。"""
    hay = norm(cand_text or "")
    toks = title_tokens(want_title)
    if not toks:
        return True
    return any(t in hay for t in toks)


def safe_name(name: str) -> str:
    """sdcard(FAT/exFAT) 禁止 ? * : " < > | 与控制字符。
    2026-12-21 实测：文件名带 ? 导致入库 mv 失败（Is There Someone Else?）。"""
    return re.sub(r'[?*:"<>/\\|\x00-\x1f]', "", name or "").strip() or "untitled"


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


def curl(args: list[str], timeout: int = 60) -> str:
    try:
        r = subprocess.run(["curl", "-sL", "--max-time", str(timeout), "-A", UA] + args,
                           capture_output=True, text=True, timeout=timeout + 10)
        return r.stdout
    except Exception:
        return ""


def probe(path: Path) -> tuple[float | None, int]:
    """返回 (时长秒, 码率bps)。优先 ffprobe，其次 mutagen。"""
    if shutil.which("ffprobe"):
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration,bit_rate", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True).stdout.replace(",", " ").split()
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
    """读标题/歌手/专辑标签（ffprobe 优先，mutagen 兜底）。读不到返回空串。"""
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
                        v = m.tags.get(k) or m.tags.get_mutations and None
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


def write_tags(path: Path, title: str, artist: str, album: str) -> None:
    try:
        import mutagen
        from mutagen.id3 import ID3, TIT2, TPE1, TALB
        from mutagen.mp3 import MP3
        from mutagen.mp4 import MP4
        if path.suffix.lower() == ".mp3":
            media = MP3(str(path))
            if media.tags is None:
                media.add_tags()
            media.tags.add(TIT2(encoding=3, text=title))
            media.tags.add(TPE1(encoding=3, text=artist))
            if album:
                media.tags.add(TALB(encoding=3, text=album))
            media.save()
        elif path.suffix.lower() in (".m4a", ".mp4"):
            media = MP4(str(path))
            media["\xa9nam"] = [title]
            media["\xa9ART"] = [artist]
            if album:
                media["\xa9alb"] = [album]
            media.save()
    except Exception:
        pass


def md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def http_json(url: str, referer: str = ""):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Referer": referer or "https://music.163.com/"})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8", "ignore"))
    except Exception:
        return None


# ---------- 校验 ----------

def artist_ok(want_artist: str, cand_artists: str, cand_name: str = "") -> bool:
    hay = norm(cand_artists + " " + cand_name)
    parts = [p.strip() for p in re.split(r"[/、,，;；+·&]+", want_artist) if p.strip()]
    if not parts:
        return True
    for p in parts:
        loose = re.sub(r"[\(\[（【][^\)\]）】]*[\)\]）】]", "", p)
        if norm(p) in hay or (loose and norm(loose) in hay):
            return True
    return False


def deriv_ok(want_title: str, cand_text: str) -> tuple[bool, str]:
    want_low = (want_title or "").lower()
    for m in DERIV.finditer(cand_text or ""):
        w = m.group(0).lower()
        if w in want_low:
            continue
        return False, w
    return True, ""


def album_related(want_album: str, cand_album: str) -> bool:
    if not want_album or not cand_album:
        return True
    nw, na = norm(want_album), norm(cand_album)
    return nw == na or (nw and na and (nw in na or na in nw))


# ---------- 源：歌曲海 ----------

class Gequhai:
    def __init__(self, seed_play_id: str = "448053"):
        self.jar = tempfile.mktemp(suffix=".cj")
        curl(["-c", self.jar, f"https://www.gequhai.com/play/{seed_play_id}",
              "-o", "/dev/null"], timeout=25)

    def close(self):
        Path(self.jar).unlink(missing_ok=True)

    def _get(self, url: str, referer: str = "https://www.gequhai.com/") -> str:
        return curl(["-b", self.jar, "-c", self.jar, "-H", f"Referer: {referer}", url],
                    timeout=30)

    def search(self, kw: str) -> list[tuple[str, str, str]]:
        enc = urllib.parse.quote(kw)
        page = self._get(f"https://www.gequhai.com/search?s={enc}&page=1")
        rows = re.findall(
            r'<a href="/play/(\d+)"[^>]*>(.*?)</a>\s*</td>\s*<td[^>]*>(.*?)</td>',
            page, re.S)
        out = []
        for pid, t, a in rows:
            t = html.unescape(re.sub(r"<[^>]+>", "", t)).strip()
            a = html.unescape(re.sub(r"<[^>]+>", "", a)).strip()
            out.append((pid, t, a))
        return out

    def url_for(self, play_num_id: str) -> tuple[str, str]:
        """返回 (直链, 播放页标题)。直链为空表示该页无音源（如 code=430）。"""
        page = self._get(f"https://www.gequhai.com/play/{play_num_id}")
        m_title = re.search(r"<title>([^<]+)", page)
        page_title = html.unescape(m_title.group(1)) if m_title else ""
        m_pid = re.search(r"play_id = '([^']+)'", page)
        m_type = re.search(r"mp3_type = ([0-9]+)", page)
        if not m_pid:
            return "", page_title
        body = (f"id={m_pid.group(1)}&type={m_type.group(1) if m_type else '0'}")
        api = curl(["-b", self.jar, "-c", self.jar,
                    "-H", "Accept: application/json", "-H", "X-Requested-With: http",
                    "-H", "X-Custom-Header: Key",
                    "-H", f"Referer: https://www.gequhai.com/play/{play_num_id}",
                    "-H", "Origin: https://www.gequhai.com",
                    "-H", "Content-Type: application/x-www-form-urlencoded; charset=UTF-8",
                    "-d", body, "https://www.gequhai.com/api/music"], timeout=35)
        try:
            d = json.loads(api)
        except Exception:
            return "", page_title
        if d.get("code") != 200:
            return "", page_title
        return ((d.get("data") or {}).get("url") or ""), page_title


# ---------- 源：网易云 / 酷我 ----------

def search_keys(title: str, artist: str) -> list[str]:
    bare = re.sub(r"\s*[\(\[（【][^\)\]）】]*[\)\]）】]\s*", " ", title).strip()
    bare = re.sub(r"\s+[-–—]\s*.*$", " ", bare).strip()
    first = artist.split("/")[0].strip() if artist else ""
    keys = []
    for k in (title, bare, f"{bare} {first}", f"{first} {bare}"):
        if k and k not in keys:
            keys.append(k)
    return keys


def netease_candidates(title: str, artist: str) -> list[dict]:
    seen, out = set(), []
    for key in search_keys(title, artist):
        data = http_json("https://music.163.com/api/search/get?s="
                         + urllib.parse.quote(key) + "&type=1&limit=40&offset=0")
        songs = ((data or {}).get("result", {}) or {}).get("songs", []) or []
        for s in songs:
            sid = str(s.get("id") or "")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            out.append({"id": sid, "name": s.get("name") or "",
                        "artists": [a.get("name") or "" for a in (s.get("artists") or [])],
                        "album": ((s.get("album") or {}).get("name") or ""),
                        "duration": (s.get("duration") or 0) / 1000.0,
                        "fee": s.get("fee")})
        time.sleep(0.6)
    return out


def netease_url(sid: str) -> str:
    resp = http_json("https://music.163.com/api/song/enhance/player/url?ids=%5B"
                     + sid + "%5D&br=320000")
    try:
        return ((resp.get("data") or [{}])[0]).get("url") or ""
    except Exception:
        return ""


def kuwo_candidates(title: str, artist: str) -> list[dict]:
    seen, out = set(), []
    for key in search_keys(title, artist):
        data = http_json("https://www.kuwo.cn/search/searchMusicBykeyWord?all="
                         + urllib.parse.quote(key)
                         + "&vipver=1&client=kt&ft=music&cluster=0&strategy=2012"
                         + "&encoding=utf8&rformat=json&mobi=1&issubtitle=1"
                         + "&show_copyright_off=1&pn=1&rn=40", "https://www.kuwo.cn/")
        for s in ((data or {}).get("abslist") or []):
            rid = str(s.get("DC_TARGETID") or s.get("MUSICRID") or "").replace(
                "MUSIC_", "").strip()
            if not rid or rid in seen:
                continue
            seen.add(rid)
            out.append({"id": rid, "name": s.get("SONGNAME") or s.get("NAME") or "",
                        "artists": [s.get("ARTIST") or ""],
                        "album": s.get("ALBUM") or "",
                        "duration": float(s.get("DURATION") or 0)})
        time.sleep(0.4)
    return out


def kuwo_url(rid: str) -> str:
    for endpoint in (
        f"https://antiserver.kuwo.cn/anti.s?format=mp3&rid={rid}&type=convert_url&response=url",
        f"https://mobi.kuwo.cn/mobi.s?f=web&type=convert_url_with_sign"
        f"&source=kwplayer_ar_4.4.2.7_B_nuoweida_vh.apk&rid={rid}&format=mp3&br=128kmp3",
    ):
        req = urllib.request.Request(endpoint, headers={
            "User-Agent": UA, "Referer": "https://www.kuwo.cn/"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = resp.read().decode("utf-8", "ignore").strip()
        except Exception:
            continue
        url = body if body.startswith("http") else ""
        if not url:
            try:
                url = ((json.loads(body).get("data") or {}).get("url")) or ""
            except Exception:
                url = ""
        if not url:
            continue
        for host in ("kw-bj", "kw-lw"):
            if host in url:
                url = url.replace(f"//{host}.kuwo.cn", "//kw-lw.kuwo.cn")
        return url
    return ""


def download(url: str, referer: str, dest: Path) -> bool:
    tmp = Path(str(dest) + ".part")
    curl(["-H", f"Referer: {referer}",
          "-H", "Accept: audio/mpeg, audio/*, */*; q=0.01",
          "-H", "Accept-Encoding: identity", "-H", "Range: bytes=0-",
          "-o", str(tmp), url], timeout=180)
    if tmp.exists() and tmp.stat().st_size >= 200_000:
        tmp.replace(dest)
        return True
    tmp.unlink(missing_ok=True)
    return False


# ---------- 主流程 ----------

def existing_file(music_dir: Path, outname: str) -> Path | None:
    for ext in AUDIO_EXTS:
        p = music_dir / f"{outname}{ext}"
        if p.exists() and p.stat().st_size > 100_000:
            return p
    return None


def verify_file(dest: Path, track: dict, tol_sec: float,
                allow_other_album: bool) -> tuple[bool, str]:
    want = dur_secs(track["dur"])
    got, br = probe(dest)
    if got is None:
        return False, "无法探测时长（需要 ffprobe 或 mutagen）"
    if want and abs(got - want) > tol_sec:
        return False, f"时长不符 实得{got:.1f}s 基准{want}s (容差{tol_sec}s)"
    if br and 0 < br < MIN_BITRATE:
        return False, f"码率过低 {br // 1000}kbps (<{MIN_BITRATE // 1000}k)，疑似低质转码"
    # 全文件解码检测：防损坏/不完整下载（截断文件时长探测可能照常通过——2026-12-20 实测「晚风 - Copy」网易云下载缺帧混过时长校验）
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(dest), "-f", "null", "-"],
                       capture_output=True, text=True, timeout=300)
    if r.stderr.strip():
        return False, f"解码错误(文件损坏/不完整): {r.stderr.strip()[:80]}"
    tags = read_tags(dest)
    real_title = tags.get("title") or track["title"]
    real_artist = tags.get("artist") or ""
    real_album = tags.get("album") or ""
    ok, w = deriv_ok(track["title"], real_title)
    if not ok:
        return False, f"标签是衍生版({w}): {real_title!r}"
    if real_title and not title_tokens_ok(track["title"], real_title + " " + real_album):
        return False, f"标签标题与清单不符: {real_title!r}（防同歌手不同歌，2026-12-21 Young→Closer 事故）"
    if real_artist and not artist_ok(track["artist"].split("/")[0], real_artist, real_title):
        return False, f"标签歌手不符: {real_artist!r}"
    album = track.get("album", "")
    if album and real_album and not album_related(album, real_album):
        if not (allow_other_album and want and abs(got - want) <= 2):
            return False, f"专辑不符 实得{real_album!r} 基准{album!r}"
    return True, f"{real_title!r}/{real_album or '?'} {got:.1f}s {br // 1000}kbps"


def fetch_track(track: dict, music_dir: Path, backup_dir: Path, gq: Gequhai,
                tol_sec: float, allow_other_album: bool,
                allow_missing_dur: bool = False) -> dict:
    outname = safe_name(track["outname"])
    # 硬规则（2026-12-21 假版事故）：没有已核实时长基准就不下载。
    # 首批 44 首因 dur 缺省，同歌手错曲/整张专辑/43s 试听片段全部放行。
    if not track.get("dur") and not allow_missing_dur:
        err = ("缺少时长基准 dur——无基准不下载（先拿 iTunes/网易云官方时长再下）；"
               "确认风险可加 --allow-missing-dur")
        print(f"    [跳过] {err}", flush=True)
        return {"outname": outname, "ok": False, "err": err}
    old = existing_file(music_dir, outname)
    old_md5 = md5(old) if old else None
    if old:
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(backup_dir / old.name))
    result = {"outname": outname, "ok": False}

    def restore():
        if old:
            shutil.move(str(backup_dir / old.name), str(music_dir / old.name))
            result["restored_old"] = True

    def try_url(url: str, ext_hint: str, src: str, cand_label: str) -> bool:
        ext = ext_hint
        if url:
            low = url.lower().split("?")[0]
            for e in ("flac", "m4a", "aac", "wav", "mp3"):
                if low.endswith("." + e):
                    ext = e
                    break
        dest = music_dir / f"{outname}.{ext}"
        if not url or not download(url, "https://www.kuwo.cn/" if "kuwo" in url
                                   else "https://music.163.com/", dest):
            return False
        try:
            ok, why = verify_file(dest, track, tol_sec, allow_other_album)
        except Exception as exc:
            # 2026-12-21 七里香事故：解码超时抛异常，30MB 坏文件留在库里没清理
            print(f"    [异常清理] {src}: {str(exc)[:100]}", flush=True)
            dest.unlink(missing_ok=True)
            return False
        if not ok:
            print(f"    [拒收] {src} {cand_label}: {why}", flush=True)
            dest.unlink(missing_ok=True)
            return False
        if old_md5 and md5(dest) == old_md5:
            print(f"    [相同] {src} {cand_label}: 与旧文件完全一致，源无新版本", flush=True)
            dest.unlink(missing_ok=True)
            return False
        write_tags(dest, track["title"], track["artist"], track.get("album", ""))
        got, br = probe(dest)
        result.update(ok=True, source=src, picked=cand_label, file=dest.name,
                      duration=round(got, 1) if got else None,
                      bitrate=br, size=dest.stat().st_size, verify=why)
        print(f"    [OK] {src} {cand_label} → {dest.name} {why}", flush=True)
        return True

    # 1) 歌曲海：指定播放页优先，其次搜索（只认歌手命中的页面）
    pids = []
    if track.get("gequhai_play_id"):
        pids.append(str(track["gequhai_play_id"]))
    else:
        for kw in (track["title"], f"{track['artist'].split('/')[0]}"):
            for pid, t, a in gq.search(kw):
                # 2026-12-21 事故：歌曲海候选原来只查歌手不查标题，
                # 同歌手的另一首歌（Young→Closer）会被直接放行
                if (artist_ok(track["artist"], a, t)
                        and title_tokens_ok(track["title"], t) and pid not in pids):
                    pids.append(pid)
            if pids:
                break
    for pid in pids[:6]:
        url, page_title = gq.url_for(pid)
        if not artist_ok(track["artist"], page_title.replace("-MP3下载-歌曲海-海量高品质MP3音乐免费下载", "")):
            print(f"    [跳过] gequhai play/{pid}: 页面标题歌手不符 {page_title[:40]!r}",
                  flush=True)
            continue
        if try_url(url, "mp3", "gequhai", f"play/{pid}"):
            return result
        time.sleep(2)

    # 2) 网易云：指定 id 优先；fee=1 (VIP) 无直链自动跳过
    ne_ids = [str(track["netease_id"])] if track.get("netease_id") else []
    cands = netease_candidates(track["title"], track["artist"])
    for c in cands:
        if c["id"] in ne_ids:
            continue
        if core(c["name"]) != core(track["title"]) and not (
                core(c["name"]) and core(track["title"])
                and (core(c["name"]).startswith(core(track["title"]))
                     or core(track["title"]).startswith(core(c["name"])))):
            continue
        if not artist_ok(track["artist"], " ".join(c["artists"]), c["name"]):
            continue
        ok, _ = deriv_ok(track["title"], c["name"] + " " + c.get("album", ""))
        if not ok:
            continue
        want = dur_secs(track["dur"])
        if want and c["duration"] and abs(c["duration"] - want) > max(tol_sec, want * 0.03):
            continue
        ne_ids.append(c["id"])
    for sid in ne_ids[:12]:
        url = netease_url(sid)
        if not url:
            print(f"    [跳过] netease {sid}: 无直链（VIP/无版权）", flush=True)
            continue
        if try_url(url, "mp3", "netease", f"id={sid}"):
            return result
        time.sleep(1)

    # 3) 酷我
    for c in kuwo_candidates(track["title"], track["artist"])[:40]:
        if core(c["name"]) != core(track["title"]) and not (
                core(c["name"]) and core(track["title"])
                and (core(c["name"]).startswith(core(track["title"]))
                     or core(track["title"]).startswith(core(c["name"])))):
            continue
        if not artist_ok(track["artist"], " ".join(c["artists"]), c["name"]):
            continue
        ok, _ = deriv_ok(track["title"], c["name"] + " " + c.get("album", ""))
        if not ok:
            continue
        want = dur_secs(track["dur"])
        if want and c["duration"] and abs(c["duration"] - want) > max(tol_sec, want * 0.03):
            continue
        url = kuwo_url(c["id"])
        if url and try_url(url, "mp3", "kuwo", f"{c['name']!r} id={c['id']}"):
            return result
        time.sleep(1)

    result["err"] = "所有源都没找到通过校验的正版"
    restore()
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="按已核实清单严格找版下载")
    ap.add_argument("tracks_json", help='条目数组 JSON 文件（见文件头注释）')
    ap.add_argument("--music-dir", default="/sdcard/Download/DSH-Go/music")
    ap.add_argument("--backup-dir", default="")
    ap.add_argument("--tol-sec", type=float, default=3.0,
                    help="时长容差（绝对秒，默认 3）")
    ap.add_argument("--allow-other-album", action="store_true",
                    help="专辑不符时，若时长差≤2s 且歌手命中也放行（合辑兜底）")
    ap.add_argument("--allow-missing-dur", action="store_true",
                    help="允许无时长基准的条目下载（默认拒绝；2026-12-21 假版事故后新增）")
    args = ap.parse_args()

    tracks = json.loads(Path(args.tracks_json).read_text(encoding="utf-8"))
    music_dir = Path(args.music_dir)
    backup_dir = Path(args.backup_dir) if args.backup_dir else \
        music_dir.parent / f"{music_dir.name}_wrong_backup_{time.strftime('%Y%m%d')}"
    gq = Gequhai()
    results = []
    try:
        for i, t in enumerate(tracks):
            print(f"\n===== [{i + 1}/{len(tracks)}] {t['outname']} "
                  f"基准 {t['dur']}", flush=True)
            try:
                r = fetch_track(t, music_dir, backup_dir, gq,
                                args.tol_sec, args.allow_other_album,
                                args.allow_missing_dur)
            except Exception as exc:
                r = {"outname": t.get("outname"), "ok": False, "err": str(exc)}
            results.append(r)
            print(f"  → {'✅ ' + r.get('verify', '') if r['ok'] else '❌ ' + r.get('err', '?')}",
                  flush=True)
            time.sleep(2)
    finally:
        gq.close()
    ok = sum(1 for r in results if r["ok"])
    print(f"\n完成：成功 {ok}/{len(results)}", flush=True)
    report = Path(args.tracks_json).with_suffix(".result.json")
    report.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告: {report}", flush=True)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
