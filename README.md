# dsh-gequhai-music

从 [gequhai.com（歌曲海）](https://www.gequhai.com/) 批量搜索并下载 MP3/AAC 音频到本地手机存储。

质量保证两件套（1.2.0 合并）：
- **波形校验防假版**（`lib/verify_recording.py`）：与官方参考做 FFT 互相关，识破「带官方标签的假版」
- **严格找版**（`tools/`）：按已核实清单审计错版 + 重下正版

## 核心原理

1. `web_fetch` / `curl` 访问 `https://www.gequhai.com/search?keyword=<歌名>` → 获取第一条 `/play/<ID>` 播放页
2. 抓取播放页 HTML，解析 `play_id`（哈希）和 `mp3_type`
3. `POST https://www.gequhai.com/api/music` 带 `id=play_id&type=mp3_type` → 返回 JSON `data.url`（真实音频直链，多指向 kuwo.cn CDN）
4. `curl` 下载该直链 → 保存到 `/sdcard/Download/DSH-Go/music/`

## ⚠️ 踩坑避坑（重点，必读）

### 坑 1：gequhai.com 根目录和 /search 被 WAF 拦截（HTTP 403）

直接 `curl https://www.gequhai.com/` 会返回 403。但是：
- 播放页 `/play/ID` 和 `/api/music` 是 **200** 的
- `/search` 在 `curl` 上也是 403，但带**会话 Cookie + 完整浏览器头部**后可访问

**避坑做法**：先 `curl` 访问一个已知可用的播放页（如 `/play/448053`）获取 `PHPSESSID` / `server_session` Cookie，写入 cookie jar；搜索页和播放页都带这个 Cookie 一起请求。

### 坑 2：kuwo.cn CDN 音频节点有防盗链（HTTP 403）

`/api/music` 返回的 `data.url` 大多指向 kuwo.cn 的 `car-bj` / `car-er` / `car-lv` 节点。
- `car-bj`：一般可直连下载
- `car-er` / `car-lv`：**直接 curl 返回 403 Forbidden**，即使有正确 Cookie 也不行

**避坑做法（关键）**：下载音频直链时，请求头必须包含：

```
Referer: https://www.kuwo.cn/
Accept: audio/mpeg, audio/*, */*; q=0.01
Accept-Encoding: identity
Range: bytes=0-
```

**必须同时满足**：
- `Referer` 必须是 `https://www.kuwo.cn/`（不能是 gequhai.com）
- **不能带** `Origin: https://www.gequhai.com/`（这个跨域标记会触发 403）
- `Accept-Encoding: identity` 不压缩，按原始音频流返回
- `Range: bytes=0-` 模拟浏览器分段读取

这样 kuwo.cn 会返回 **HTTP 206 Partial Content** 并把完整文件发下来。

### 坑 3：`/api/music` 要传 `play_id` 哈希，不是数字 `mp3_id`

播放页里有两个 ID：
- `mp3_id`：数字（如 `448053`），用于页面显示
- `play_id`：哈希字符串（如 `e0218bd31de7093e1bb4817e7925414e`），**才是调用 `/api/music` 的 `id` 参数**

传数字 `mp3_id` 会返回 `{"code":403,"msg":"访问异常"}`。

### 坑 4：`/api/music` 要传页面实时的 `mp3_type`

播放页里的 `mp3_type` 是动态的（常见值为 `3`）。`/api/music` 的 POST body 必须带 `type=<该页面的 mp3_type>`，传错可能返回 403 或空数据。

### 坑 5：`/api/music` 有频率限制（429 / 空响应）；`code=430` = 无音源

短时间内频繁调用会返回 `code=403` 或空 body。脚本中歌曲之间加 `sleep 2` 间隔；如果遇到空响应，等待 15~20 秒后重新抓取播放页获取新 `play_id` 再调用。

另：`code=430` + `msg=该歌曲无在线音源` 表示**该播放页存在但没有音频源**（页面 ≠ 有源），此曲换平台找。

### 坑 6：下载的文件格式不一定是 .mp3

- 有的直链以 `.mp3` 结尾，前 4 字节 `49 44 33 03`（ID3），是真正的 MP3
- 有的直链以 `.aac` 结尾，但前 4 字节 `00 00 00 20` + `ftyp mp42`，实际是 **MP4 容器内的 AAC 音频**
- 有的 `.aac` 前 2 字节 `ff f1`，是裸 ADTS AAC

全部都是有效音频，播放器通用。若播放器不认 `.aac` 后缀，可重命名为 `.m4a`。

### 坑 7：部分歌曲歌曲海站内未收录

如 `Watch Me Woke`、`Come Round Me` 在站内多次搜索（含 `Explicit`/`Remix`/`Live`/`Clean`/`Radio` 及拼写变体 `Come Around Me`）均无结果，无法下载。

## 为什么「按歌名下载」容易下错版（2026-12-18 实测总结）

聚合站（歌曲海/酷我这类）里**同一首歌名往往有多个上传**：官方页、翻唱、AI 生成版、不同母带、剪辑版、加速/减速版，全在同一个搜索结果里。常见翻车流程是「按歌名+歌手搜 → 取第一个通过检查的 → 下载」，而时长校验用**百分比容差**（±5%~18%），几秒的差距根本拦不住。

错版分两类：

**A. 不同剪辑/不同母带**——时长差几秒，能被严格时长校验拦下：

| 歌曲 | 正版时长 | 下到的版本 | 差 |
|------|---------|-----------|-----|
| 三葉のテーマ - RADWIMPS | 4:03 | 3:59 | 4s |
| Brother - Kodaline | 3:23 | 3:18 | 5s |
| Hey Mama - David Guetta | 3:12 | 3:19 | 7s |
| Red Moon - sledg3r | 2:45 | 2:43 | 2s |

**B. 带官方标签的假版**——同名、同歌手标签、时长几乎一样（实测差可低至 0.02%），但音频是翻唱/AI 生成版。实测：旧「BLUE - Troye Sivan」文件标签齐全、时长差 0.02%，旧的对账判为「版本一致」，但波形与官方录音互相关仅 **0.17**——根本不是 Troye Sivan 的录音。**标签和时长校验拦不住这类假版，必须比对音频本身**（见下节「波形校验」）。

另外，**时长接近 ≠ 正版**：See You Again 旧文件 229.7s、官方 229.6s，元数据全对，但 md5 不同——是 128k 转压的另一个文件。

## 正确找版方法（已验证可行）

原则：**先有标准答案，再去拿文件，最后硬核对**。

1. **定基准**：拿到已核实的清单（歌名/歌手/专辑/时长精确到秒）。没有清单时，先到网易云/酷我搜官方条目确认时长（见下方速查表）。
2. **找官方条目**：搜索用**歌手名单独搜**（`Kodaline` 能命中，`Brother Kodaline` 组合词可能一无所获），在结果里挑「歌手 + 专辑 + 时长」三者全对的条目；歌名相同但歌手不同的（翻唱/撞名）一律不算。
3. **交叉验证**：同一首歌在两个平台的官方条目时长应一致（差 ≤1s）。
4. **取文件**：优先官方条目所在平台；歌曲海只认「播放页标题含官方歌手名」的页面（`<title>絆-miu-clips-...`），翻唱页（`xxx (Cover miu-clips)`、`翻奏`、`翻唱`）一律跳过。
5. **下载后硬校验**（缺一不可）：
   - 时长与基准差 **≤3 秒**（用绝对秒数，不用百分比！）
   - 标题主体一致、歌手命中、清单给了专辑时专辑必须相关
   - 衍生版本标记一律拒收：翻唱/cover/翻奏/伴奏/纯音乐/Remix/DJ版/Live/现场/加速/减速/变速/Sped up/Nightcore/Instrumental/Karaoke/Mashup…
   - 与旧文件 **md5 对比**：完全相同说明源里没有新版本，别假装换成功了
6. **旧文件先备份**，全部候选失败就还原，宁可暂时缺着也不留错版。

时长都对上但仍怀疑是假版（B 类）时，上**波形校验**做最终裁定——这是唯一能识破「标签时长全对的假版」的手段。

## 波形校验（防假版）：`lib/verify_recording.py`

聚合站存在大量**带官方标签的假版**：与官方版同名、同歌手标签、时长几乎一样的翻唱/AI 生成版。
**标签和时长校验拦不住这类假版，必须比对音频本身。**

### 方法

1. 取官方参考音频：
   - iTunes 官方 30s 试听（US / JP / CN 三店；标题+歌手匹配，专辑+时长兜底，
     可识别「Theme of Mitsuha」这类官方英文曲名）
   - 网易云官方条目整曲兜底（fee≠1 时；独立音乐人 iTunes 没有，靠这个）
2. 本地文件与参考解码为 11kHz 单声道、去直流。
3. FFT 互相关，全偏移搜索（试听从歌曲中段开始也能对上），取归一化相关峰值。
4. 判定：

| 互相关 | 结论 |
|--------|------|
| ≥ 0.85 | 官方录音 |
| 0.40 ~ 0.85 | 疑似不同版本（Live/Acoustic/重制版，人工复核） |
| < 0.40 | 非官方录音（翻唱/AI 版/同名不同歌） |

### 实测（2026-12）

| 文件 | 与官方互相关 | 结论 |
|------|--------------|------|
| BLUE - Troye Sivan（新下） | 0.999 | 官方 |
| 三葉のテーマ - RADWIMPS（新下） | 0.988 | 官方 |
| Brother - Kodaline（新下） | 0.995 | 官方 |
| BLUE - Troye Sivan（旧文件） | 0.173 | 假版 |
| 三葉のテーマ（旧 3:59 文件） | 0.178 | 翻唱版 |
| Wavin' Flag - K'NAAN | 0.074 | 假版 |

### 注意

- iTunes 搜索接口约 20 次/分钟限流；批量校验时每首请求间隔 ≥10 秒，403/429 退避 90 秒。
- 网易云 `fee=1`（VIP）曲目拿不到直链，只能判「无参考」。
- 同一官方录音不同编码/码率：互相关 0.98~1.00；AI 版/不同录音 <0.3。
- 依赖：python3 + numpy + ffmpeg。

## 平台行为速查（2026-12-18 实测）

| 平台/接口 | 行为 |
|-----------|------|
| 网易云搜索 API | 候选自带 `fee` 字段：0=免费，1=VIP，8=免费（常给 320k） |
| 网易云 fee=1 | `enhance/player/url` 返回 null；`outer/url?id=` 返回 404 —— 免费拿不到 |
| 网易云 fee=8 / 0 | 有免费直链，br=320000 常能拿到 320kbps |
| 酷我搜索 | 部分大厂/日系歌缺库（Kodaline、Troye Sivan、RADWIMPS 都搜不到） |
| 酷我 anti.s 直链 | 多数 128k，偶尔 320k（如 Brother） |
| 酷我 playInfo | 大厂歌常返回「需要付费」，免费拿不到 |
| 歌曲海 `/api/music` | `code=430` = 该曲无在线音源（播放页存在 ≠ 有源） |
| 歌曲海搜索 | 歌手名单词比「歌名+歌手」组合可靠 |
| 歌曲海 → 酷我 CDN | 偶尔 320k；`.aac` 结尾但 `ftyp mp42` 容器的，扩展名用 `.m4a` |
| 酷狗 mobilecdn | https 证书 hostname mismatch，改 `http://` 或 `curl -k` 可用；大厂歌 playInfo 要付费 |
| QQ 音乐搜索 | `c.y.qq.com/soso/fcgi-bin/client_search_cp?format=json` 免登录可搜；取音源需 vkey 流程，VIP 歌拿不到 |
| iTunes 搜索/试听 | 官方 30s 参考音源（US/JP/CN），约 20 次/分钟限流；波形校验用 |

## tools/ 严格找版工具

两个纯 Python3 脚本，只依赖标准库（时长/码率探测优先用 `ffprobe`，装了 `mutagen` 也可用）。

### `tools/audit_playlist.py` —— 先审出库里的错版

对照已核实清单扫描音乐目录，输出每首的状态：`OK` / `MISSING` / `WRONG_DURATION` / `WRONG_ARTIST` / `WRONG_ALBUM` / `BAD_TAGS`。

```bash
python3 tools/audit_playlist.py playlist.json --music-dir /sdcard/Download/DSH-Go/music
# playlist.json: [{"title","artist","album","dur","outname"}, ...]（与 strict_fetch 同格式）
```

### `tools/strict_fetch.py` —— 按清单重下正版

对清单条目逐个「找官方条目 → 下载 → 硬校验 → 备份旧文件/失败还原」，杜绝错版入库。

```bash
python3 tools/strict_fetch.py tracks.json --music-dir /sdcard/Download/DSH-Go/music
# tracks.json 条目可选项：gequhai_play_id（已知歌曲海播放页）、netease_id（已知网易云 id）
# 搜索顺序：歌曲海(指定页/搜索) → 网易云(fee=1 自动跳过) → 酷我
```

## 使用示例

```bash
# 下载单首
bash lib/download_music.sh "https://www.gequhai.com/play/493403" "24K Magic"

# 文件保存到 /sdcard/Download/DSH-Go/music/24K Magic.mp3

# 波形校验单首是否官方录音（歌名/歌手缺省时从文件名或 ID3 解析）
python3 lib/verify_recording.py "BLUE - Troye Sivan.mp3" "BLUE" "Troye Sivan" "03:32"

# 严格找版：先审库，再按清单重下错版/缺失
python3 tools/audit_playlist.py playlist.json --music-dir /sdcard/Download/DSH-Go/music
python3 tools/strict_fetch.py tracks.json --music-dir /sdcard/Download/DSH-Go/music
```

## 文件说明

| 文件 | 用途 |
|------|------|
| `lib/download_music.sh` | 单首下载脚本（搜索 → 取 play_id → 调用 /api/music → 下载音频） |
| `lib/batch_download.sh` | 批量下载多首（歌曲之间 sleep 2 避免限速） |
| `lib/verify_recording.py` | 波形校验单首文件是否官方录音（iTunes/网易云官方参考 + FFT 互相关） |
| `tools/audit_playlist.py` | 对照清单审计音乐库，找出错版/缺失/标签问题 |
| `tools/strict_fetch.py` | 按清单严格找版下载：官方条目定位 + 时长/歌手/专辑硬校验 + 备份还原 |
| `README.md` | 本说明：防盗链绕过、API 坑点、错版成因、找版方法与波形校验 |

## License

MIT
