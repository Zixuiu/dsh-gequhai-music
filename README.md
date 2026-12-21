# dsh-gequhai-music

从 [gequhai.com（歌曲海）](https://www.gequhai.com/) 批量搜索并下载 MP3/AAC 音频到本地手机存储。

质量保证两件套（1.2.0 合并）：
- **波形校验防假版**（`lib/verify_recording.py`）：与官方参考做 FFT 互相关，识破「带官方标签的假版」
- **严格找版**（`tools/`）：按已核实清单审计错版 + 重下正版

两条渠道（1.3.0 新增）：
- **主渠道 歌曲海**：`lib/download_music.sh` / `lib/batch_download.sh`（kuwo.cn CDN 防盗链绕过）
- **备用渠道 B 站**：`lib/bilibili_fetch.sh` —— 歌曲海无音源（code=430）/未收录、或用户点名 B 站时用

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

### 坑 8：本机（DSH 手机 Ubuntu/proot）依赖不预装

`ffmpeg`、`curl` 都不预装，numpy 也要 `pip install`。缺 curl 时 `verify_recording.py` 直接 `FileNotFoundError: 'curl'`，`lib/*.sh` 全部失效。

**避坑**：先 `apt-get install -y ffmpeg curl`，再 `pip install numpy`。yt-dlp 是 python 模块，用 `python3 -m yt_dlp`（PATH 里没有 yt-dlp 命令）。

### 坑 9：`while read` 循环里的 ffmpeg / yt-dlp 会吞 stdin，清单行被吃

批量处理清单时只有开头几首被处理，中途读到的「文件名」变成残片（如 `mp3`）。2026-12-20 实测：9 首的清单只跑了 2 首。

**避坑（必守）**：
- ffmpeg 一律加 `-nostdin`；yt-dlp 等命令一律 `</dev/null`
- 清单用 fd 3 读：`while IFS=$'\t' read -r a b c <&3; do ... done 3< manifest.tsv`
- 跑完核对「成功数 == 清单行数」，少了逐条查日志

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
   - **音量检测**：`ffmpeg -i 文件 -af volumedetect` 的 mean_volume 不能是静音（正常歌曲约 -8 ~ -16 dB）。时长对但静音/坏掉的文件靠这步拦。
6. **旧文件先备份**，全部候选失败就还原，宁可暂时缺着也不留错版。
   - **旧文件必须一律备份**：全部替换进来的旧文件移动到带日期的备份目录 `music_replaced_backup_YYYYMMDD/`，**一律加 `假版-` 前缀**（不管它原本是错版还是未知版——替换动作的前提就是原文件有问题）；是否删除由用户决定。这条是硬规则（2026-12-20 用户确认），不得因备份目录为空或主观信心而省略。
   - 替换后播放器若仍显示旧信息，提醒用户重新扫描音乐库。

时长都对上但仍怀疑是假版（B 类）时，上**波形校验**做最终裁定——这是唯一能识破「标签时长全对的假版」的手段。

### 硬规则（2026-12-21 九首假版事故后新增/收紧）

1. **`dur` 时长基准是硬前提，代码强制**：`strict_fetch.py` 对无 `dur` 的条目直接拒下（`--allow-missing-dur` 才放行）。首批 44 首因 `dur` 留空，同歌手错曲、整张专辑、43s 试听片段全部放行——这是九首假版的总根因。基准来源优先级：**iTunes 官方条目（最权威）** > 网易云官方条目。注意网易云搜索候选本身会匹配错（本次审计有 5 个「基准」是翻唱/现场/删减版），拿不准时以 iTunes 时长为准。
2. **歌曲海候选必须同时校验歌手和标题**：旧代码只查 `artist_ok`，导致 Young 下回 Closer（歌手标签一样）。现在候选标题和下载后文件标签都要过 `title_tokens_ok`（清单标题括号/竖线拆词，至少一个实质 token 命中，支持 岔(暧昧|Some)→썸 这类跨语言映射）。
3. **码率下限 64kbps**：59kbps 的「凑热闹 (DJ LayE版)」类低质转码一律拒收（`MIN_BITRATE`）。
4. **衍生版标记补漏**：`DJ.{0,8}版`（原 `DJ版` 字面匹配漏掉「DJ LayE版」）、`隐藏和声`、`和声版`、`试听`、`片段`。
5. **校验异常也要清理**：`verify_file` 抛异常（如解码超时）时必须删掉半成品文件——七里香事故留下 30MB 坏文件在库里。
6. **文件名禁止 `? * : " < > |`**：sdcard（FAT/exFAT）不允许 `?`，`Is There Someone Else?` 曾因此入库 mv 失败。`safe_name()` 自动剔除。

### 为什么重下能找到正确版本（2026-12-21 复盘）

首批失败与重下成功的差别不在运气，在三件事：

1. **先拿标准答案再下载**：重下前先用 iTunes（台/港/韩区）和网易云把每首的官方时长核实出来（Young 224.8s、七里香 297.2s、彩虹 263.8s、Growl 207.1s、半岛铁盒 317.4s……），±3s 硬校验立刻拦掉 2451s 整张专辑、43s 片段、199.9s 删减版、244.8s 的 Growl。
2. **换更可靠的源**：歌曲海当时被限流（搜索返回 0 结果），改走 README 认可的备用渠道——网易云 fee=8 免费直链（山楂树之恋 320k）、B 站官方账号（索尼音乐中国的 Young）与高播放量 Hi-Res 频道（JLRS 400 万+、4K 修复 MV 140 万+）。
3. **下载工具自带硬校验**：`bilibili_fetch.sh` 每首过 时长±3s + 全文件解码 + 音量检测 + 320k 转码写标签，任一不过不入库。

### 案例：2026-12-21 九首假版事故（无时长基准 + 只校验歌手）

首批 44 首用歌曲海/网易云/酷我下载，`tracks.json` 的 `dur` 全部留空。用户试听后揪出 9 首错版，全部加 `假版-` 前缀移入 `music_wrong_backup_20261221/`，再从 B 站官方/高播放源 + 网易云免费直链重下：

| 歌曲 | 错版实际内容 | 官方基准（iTunes/网易云） | 重下源 |
|------|--------------|---------------------------|--------|
| Young — The Chainsmokers | 下成了 **Closer**（歌手标签一样） | 224.8s | B站·索尼音乐中国官方号 |
| 到时说爱我 — 茜拉 | 下成了**最长的电影** | 201.6s | B站 Hi-Res |
| 岔 — 昭宥/郑基高/IllBOI | **隐藏和声版**（旧 DERIV 没收录） | ~212s | B站·148 万播放 |
| 凑热闹 — BY2/林俊杰 | **DJ LayE 版 59kbps**（旧 `DJ版` 正则漏匹配） | 240.0s | B站·JLRS 432 万播放 |
| 山楂树之恋 — 程佳佳 | **115s 短版** | 184.5s | 网易云 fee=8 免费 320k |
| 七里香 — 周杰伦 | **2451s 整张专辑**坏文件 | 297.2s | B站 Hi-Res |
| 彩虹 — 周杰伦 | **199.9s 删减版**（标签却写彩虹/周杰伦） | 263.8s | B站·官方 MV 源 |
| 半岛铁盒 — 周杰伦 | **43s 试听片段**（酷我 anti.s） | 317.4s | B站·4K 修复 MV 140 万播放 |
| 咆哮（Growl）韩文版 — EXO | **244.8s 非韩文原版** | 207.1s（EXO-K） | B站·韩语版 308 万播放 |

教训汇总见上节「硬规则」。另： iTunes 是时长基准的最权威来源；网易云搜索候选会匹配错（本次审计有 5 个「基准」是翻唱/现场/删减版，如发如雪 225s、一路向北 119s、听妈妈的话 210s 全是错的，iTunes 官方分别为 301.6/294.2/266.0s，与库里文件一致——**基准错了会冤枉好文件**，拿不准必须交叉核对）。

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

### 低分不一定是假版：参考选错 / 版本差异（2026-12-20 实测）

互相关 <0.40 判「非官方录音」之前，先排除两种情况：

1. **参考本身选错了**（工具自动匹配的坑）：
   - 翻唱标题里带原歌手名（如 `前前前世 (movie ver.)(オリジナルアーティスト:RADWIMPS)/Uta-Cha-Oh`）能骗过歌手校验——校验拿 `artistName+trackName` 一起匹配，标题里的原歌手名会误命中；
   - 繁简未归一：日区官方条目常是繁体（`永不失聯的愛`），与简体歌名匹配失败，会掉到网易云兜底拿到 (Live) 版；
   - 跨语言曲名：官方 US 店叫 `Zenzenzense - Movie Ver.`（专辑 `Your Name.`），中文歌名/专辑名匹配不上。
   - **对策**：低分时先人工到 iTunes 三店核对条目（歌手名 + 专辑 + 时长），拿正确条目的 previewUrl 手动复验，别直接判假。
2. **同曲不同版本/混音**：`Take It All In - Russ` 与歌曲海(酷我源)文件原始波形互相关仅 0.32，但 **RMS 节奏包络互相关 0.991**——同一首歌、同一节奏结构，差异在混音/母带（疑似 explicit/clean 或不同母带处理）。
   - **判别技巧**：节奏包络（11kHz 单声道分帧 RMS 互相关）高 + 原始波形低 = 同曲不同版本，不是假歌；两者都低才是不同歌。
   - 这类情况交给人耳/用户确认，不要机械按 <0.40 判假。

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
| B 站音频 | 可用备用渠道；`python3 -m yt_dlp -f bestaudio` 拿约 192k m4a（免费档上限）；1080P 高码率需大会员，音频不受影响 |
| B 站搜索 | `bilisearch6:关键词`；纯英文歌名经常搜空 → 加 官方/中字/歌词/Hi-Res 等中文修饰词；官方账号（索尼音乐中国等）与高播放量 Hi-Res 频道最可靠 |
| YouTube / Google / Deezer | 被墙（connection reset / unreachable），不要试 |

## B 站备用渠道（2026-12-20 实测可用）

什么时候用：歌曲海 `code=430` 无音源、坑 7 未收录、或用户点名 B 站。

### 选源（按优先级）

1. **官方账号**：索尼音乐中国等厂牌号、艺人/厂牌官方号（标题带【官方】的 MV 等）
2. **高播放量可信频道**：Hi-Res/无损音频频道（如 JLRS 系列，几十万至几百万播放）
3. **MV / 歌词版**：选时长与官方一致的

搜索技巧：

- 纯英文歌名经常搜空：加中文修饰词——官方 / 中字 / 歌词 / Hi-Res / 无损 / 歌手中文译名；用 `bilisearch6:关键词`
- 搜不到换「歌名+歌手」「歌名 中字」「歌手 歌名 hi-res」等多种组合，别在一两个空结果上放弃
- 除用户特别要求，**排除**翻唱 / 现场 / 伴奏 / slowed / sped-up / 钢琴改编等版本，只要原版录音室或官方 MV
- 多候选时用官方时长或库内对账表（`音乐清单对账明细.csv` 清单时长）核对

### 下载与校验

```bash
# 时长硬校验(差≤3s) + 320k mp3 转码 + 写标签 + 解码/音量检测, 不过不入库存文件
bash lib/bilibili_fetch.sh "https://www.bilibili.com/video/av82156553" "Coming Down - KIDDO" 167 "KIDDO/GASHI" "Coming Down"
```

下载后仍按「正确找版方法」做硬校验，必要时上 `lib/verify_recording.py` 波形校验做最终裁定。

### 实测（2026-12-20）

重下 9 首（1000x / Coming Down / Dangerously / Take It All In / Lemon / 我知道你都知道 / 前前前世 / Rumors / 永不失联的爱）：时长与官方差全部 ≤3s，解码/音量全过。波形校验（iTunes 官方参考）：8 首官方录音（互相关 0.86~0.998），其中 前前前世/永不失联的爱 需人工纠正参考（见「波形校验·注意」）；Take It All In 无 iTunes/网易云免费参考，与歌曲海(酷我源)文件节奏包络 0.991 确认同曲（混音版本差异，用户听感确认）。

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

# B 站备用渠道：单首下载（时长硬校验 + 320k 转码 + 标签 + 音量检测）
bash lib/bilibili_fetch.sh "https://www.bilibili.com/video/av82156553" "Coming Down - KIDDO" 167 "KIDDO/GASHI" "Coming Down"
```

## 文件说明

| 文件 | 用途 |
|------|------|
| `lib/download_music.sh` | 单首下载脚本（搜索 → 取 play_id → 调用 /api/music → 下载音频） |
| `lib/batch_download.sh` | 批量下载多首（歌曲之间 sleep 2 避免限速） |
| `lib/verify_recording.py` | 波形校验单首文件是否官方录音（iTunes/网易云官方参考 + FFT 互相关） |
| `lib/quick_corr.py` | 快速互相关比对：用已知基准文件裁定候选（VIP 曲目拿不到官方参考时用，天若有情案例） |
| `lib/bilibili_fetch.sh` | B 站备用渠道单首下载：yt-dlp bestaudio → 时长硬校验 → 320k mp3 转码+标签 → 解码/音量检测 → 入库 |
| `tools/audit_playlist.py` | 对照清单审计音乐库，找出错版/缺失/标签问题 |
| `tools/strict_fetch.py` | 按清单严格找版下载：官方条目定位 + 时长/歌手/专辑硬校验 + 备份还原 |
| `README.md` | 本说明：防盗链绕过、API 坑点、错版成因、找版方法与波形校验 |

## License

MIT

### 案例：天若有情 - 黄丽玲（2026-12-21 实测，VIP 曲目拿不到参考时的裁定）

**问题**：库里 12-18 下载的 `天若有情 - 黄丽玲.mp3` 标签、时长（257.3s，清单 04:17）全对，但播放不是黄丽玲。

**排查过程**：

| 比对对象 | 互相关 | 结论 |
|----------|--------|------|
| 用户手机原有 A-Lin 版（`MyHarmonyOSDevice/Sounds/音乐/A-Lin - 天若有情 (电视剧《锦绣未央》主题曲).mp3`）vs 自身 | 1.000 | 对照组，方法可信 |
| 库里旧文件（12-18，320kbps）vs 用户原有 | **0.006** | 完全不同录音，假版 |
| 歌曲海重下载版（play/763087，128kbps）vs 用户原有 | **0.422** | 另一翻唱/改编版，不可用 |
| 歌曲海重下载版 vs 库里旧文件 | 0.011 | 两个假版互不相关 |

**关键发现 1：重下同一个源解决不了假版。** 歌曲海同一首在两个时间点下到的「假版」互相关只有 0.011——站内同名条目之间毫无关系，换来源（歌曲海 → 歌曲海）无效，必须换平台或换基准。

**关键发现 2：用户本地原有文件可作官方基准。** 网易云官方条目确认 id=438204707（天若有情 / 黄丽玲 / 专辑《天若有情》/ 257.3s / fee=1 VIP 无直链），用户原有文件时长 257.33s（差 0.03s）、标签为官方 OST 名、自 2026-08 起在手机收藏中，来源链干净且是聚合站假版的唯一来源之外。

**裁定**：原文件即官方录音，直接复制入库并重写标签（`-c:a copy` 不重编码），两个假版移入 `music_wrong_backup_20261221/`。

**新规则（写进流程）**：

1. **假版重下前先查旧文件与所有候选的互相关**——若全部 < 0.4 且彼此也 < 0.1，说明该源无正版，不要再试同源。
2. **VIP 曲目（fee=1）拿不到官方参考时**，若用户手机/其他目录已有该曲的原始文件（非本流程下载、非聚合站来源），可直接作为官方基准：
   - 与官方条目时长差 ≤ 0.1s
   - 标签含官方 OST/专辑名
   - 与所有候选互相关 < 0.4
   - 满足以上三点即裁定为官方，复制入库（`ffmpeg -c:a copy`），不再重下。
3. **入库格式**：从用户原文件复制时保留原始码率（不重编码），只重写 ID3 标签（title/artist/album 对齐清单）。
4. **两个假版全部保留在备份目录**，不删除，等用户确认。
