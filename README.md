# dsh-gequhai-music

从 [gequhai.com（歌曲海）](https://www.gequhai.com/) 批量搜索并下载 MP3/AAC 音频到本地手机存储。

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

### 坑 5：`/api/music` 有频率限制（429 / 空响应）

短时间内频繁调用会返回 `code=403` 或空 body。脚本中歌曲之间加 `sleep 2` 间隔；如果遇到空响应，等待 15~20 秒后重新抓取播放页获取新 `play_id` 再调用。

### 坑 6：下载的文件格式不一定是 .mp3

- 有的直链以 `.mp3` 结尾，前 4 字节 `49 44 33 03`（ID3），是真正的 MP3
- 有的直链以 `.aac` 结尾，但前 4 字节 `00 00 00 20` + `ftyp mp42`，实际是 **MP4 容器内的 AAC 音频**
- 有的 `.aac` 前 2 字节 `ff f1`，是裸 ADTS AAC

全部都是有效音频，播放器通用。若播放器不认 `.aac` 后缀，可重命名为 `.m4a`。

### 坑 7：部分歌曲地quhai.com 站内未收录

如 `Watch Me Woke`、`Come Round Me` 在站内多次搜索（含 `Explicit`/`Remix`/`Live`/`Clean`/`Radio` 及拼写变体 `Come Around Me`）均无结果，无法下载。

## 波形校验（防假版）

聚合站存在大量**带官方标签的假版**：与官方版同名、同歌手标签、时长几乎一样的翻唱/AI 生成版。
实测案例：某「BLUE - Troye Sivan」文件标签齐全、时长差 0.02%，旧的对账判为「版本一致」，
但波形与官方录音互相关仅 **0.17**——根本不是 Troye Sivan 的录音。
**标签和时长校验拦不住这类假版，必须比对音频本身。**

### 方法（`lib/verify_recording.py`）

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

## 使用示例

```bash
# 下载单首
bash lib/download_music.sh "https://www.gequhai.com/play/493403" "24K Magic"

# 文件保存到 /sdcard/Download/DSH-Go/music/24K Magic.mp3
```

## 文件说明

| 文件 | 用途 |
|------|------|
| `lib/download_music.sh` | 单首下载脚本（搜索 → 取 play_id → 调用 /api/music → 下载音频） |
| `lib/batch_download.sh` | 批量下载多首（歌曲之间 sleep 2 避免限速） |
| `lib/verify_recording.py` | 波形校验单首文件是否官方录音（iTunes/网易云官方参考 + FFT 互相关） |
| `README.md` | 本说明，重点记录防盗链绕过与 API 坑点 |

## License

MIT
