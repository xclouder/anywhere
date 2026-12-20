# Anywhere

按下 ESP32 按钮或在 Android 上点开始，音频通过 WebSocket 分块上传。松开按钮或点停止后，后台在本机用 faster-whisper 转写整段语音，把最终文本返回音源，并向每个已授权的应用发送带签名的 HTTP POST。当前不输出实时字幕。

这是单管理员、单进程的服务。每个设备使用独立令牌，每个接收应用有独立签名密钥。新应用默认没有任何授权。

## 本机试跑

需要 Python 3.11 或 3.12。以下命令在仓库根目录执行。首次转写会下载模型，也可以把 `WHISPER_MODEL` 设为已下载的 CTranslate2 模型目录。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:ADMIN_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:WHISPER_MODEL = "tiny"
$env:ALLOW_LOCAL_WEBHOOKS = "1"
$env:ADMIN_TOKEN
python -m server
```

Linux / macOS 下使用以下命令。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export WHISPER_MODEL=tiny ALLOW_LOCAL_WEBHOOKS=1
echo "$ADMIN_TOKEN"
python -m server
```

在第二个终端激活虚拟环境，将 `ADMIN_TOKEN` 设置为上面生成的同一个值。准备一段带人声的 16 kHz 单声道 16 位 PCM WAV，执行以下命令。可用 `ffmpeg -i input.m4a -ar 16000 -ac 1 -c:a pcm_s16le sample.wav` 转换。

```sh
python audio-source/test-source/demo.py sample.wav
```

脚本自动注册临时音源和应用、授权、发送语音、验证签名及文本一致性，并清理临时注册。出现 `Verified signed webhook` 即表示端到端验证成功。

## 接入自己的设备和应用

1. 打开 [管理页](http://127.0.0.1:8000)，输入管理密钥。将管理密钥留在可信管理端。
2. 添加音源，保存一次性显示的音源令牌。每个设备单独添加。
3. 注册应用，填写接收 POST 的完整地址，保存一次性显示的应用签名密钥。
4. 在授权表勾选对应的音源和应用。一个音源可以同时转发到多个应用。需要撤销时取消勾选。遗失密钥时删除并重新注册对应项。
5. 选择 [ESP32 接线与烧录](audio-source/esp32/README.md)、[Android 构建安装](audio-source/phone-app/README.md) 或 [极简测试客户端](audio-source/test-source/README.md)。录音结束后刷新管理页查看投递状态。

只有录音开始时已授权且转写结束时仍保留原授权的应用会收到文本。撤销会删除对应待发任务与投递记录，再次授权不会补发旧录音。已发出的请求无法撤回。删除音源会让令牌失效，后台在转写前后也会检查令牌。

## 配置与部署

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| ADMIN_TOKEN | 必填 | 随机管理密钥，至少 24 个字符 |
| HOST / PORT | 127.0.0.1 / 8000 | 监听地址和端口 |
| MAX_SECONDS | 60 | 每段录音的上限，整数 1–300 秒 |
| DB_PATH | var/anywhere.sqlite | SQLite 文件 |
| WHISPER_MODEL | small | 本地模型名或目录，CPU int8。tiny 适合快速试跑 |
| WHISPER_LANGUAGE | 自动 | 只说中文可设为 zh |
| ALLOW_LOCAL_WEBHOOKS | 关闭 | 设为 1 允许 HTTP 和内网目标，仅用于可信环境 |

局域网直连时将 `HOST` 设为 `0.0.0.0`，设备填写电脑的局域网 IP。明文 WS 和 HTTP 会暴露凭据与内容，仅在隔离测试网络使用。对外部署请在反向代理终止 TLS，使用 HTTPS 和 WSS，允许 WebSocket 升级，并让读取超时覆盖录音和推理时间。建议只对设备开放 `/v1/audio`，管理页与 `/api/` 限制在管理网络。默认回调仅允许 HTTPS，投递时校验解析出的公网地址，不跟随重定向。

使用 `python -m server` 启动单实例。每个音源最多一条在处理的会话，总计最多 8 条，模型逐段推理。音频仅在内存中处理，服务重启会丢失未入队的会话。SQLite 存放音源令牌摘要、应用签名密钥、授权、待投递文本与状态，请限制数据库及备份的访问权限。任务成功或最终失败后清空正文，记录最多保留约 24 小时，过期任务不再投递。重启后继续处理未过期任务。

## 接口

管理 API 使用 `Authorization: Bearer <ADMIN_TOKEN>`，请求正文采用 JSON。

| 方法和路径 | 请求或返回 |
| --- | --- |
| GET /api/state | 音源、应用、授权、最近 30 条投递状态与配置，不返回密钥 |
| POST /api/sources | 提交 `{"name":"书房"}`，返回 id 和 token |
| POST /api/apps | 提交 `{"name":"笔记","url":"https://example.org/events"}`，返回 id 和 secret |
| PUT /api/grants | 提交 `{"source_id":"…","app_id":"…","allowed":true}`，false 撤销 |
| DELETE /api/sources/{id} 或 /api/apps/{id} | 删除注册项和相关授权 |

### 发送音频

1. 连接 `/v1/audio`，握手头使用 `Authorization: Bearer <音源令牌>`。无效令牌会被拒绝。
2. 等待文本帧 `{"type":"ready","max_ms":60000,"sample_rate":16000}`。
3. 发送二进制帧，每帧为非空、偶数字节、最多 32768 字节的有符号 PCM16LE，16 kHz 单声道，无 WAV 头。每秒 32000 字节。帧间等待上限 10 秒，上传总耗时限额为音频时长上限加 10 秒。
4. 发送纯文本帧 `end`。提前断开会丢弃未结束片段。收到最终事件后连接关闭。失败时可能收到 `{"type":"error","error":"no_speech"}`，其他错误包括 `busy`、`timeout`、`too_long`、`invalid_frame`、`empty_audio`、`revoked` 和 `transcription_failed`。

### 接收文本

每个已授权应用都会收到 JSON POST。音源端另有 `queued` 字段，表示成功入队的应用数。应用在管理页显示为“已送达”才表示返回了 2xx。

```json
{"type":"transcript","id":"60e870d35d2b4b228268d7ea18965b84","source_id":"8d698fca3f8543fe8737eea38439e78c","duration_ms":3200,"text":"明天下午三点开会"}
```

应用应使用原始请求字节验签，限制时间偏差，并按 `Idempotency-Key`（等于事件 id）去重。同一事件可能重复投递。非 2xx 或连接失败会在 2、4、8、16 秒后重试，最多尝试 5 次。示例见 [demo.py](audio-source/test-source/demo.py)。

```python
import hmac
import time

def verify(headers, body: bytes, secret: str):
    stamp = headers.get("X-Anywhere-Timestamp", "")
    if not stamp.isascii() or not stamp.isdecimal() or len(stamp) > 12:
        return False
    if abs(time.time() - int(stamp)) > 300:
        return False
    mac = hmac.digest(secret.encode(), stamp.encode() + b"." + body, "sha256")
    return hmac.compare_digest(("sha256=" + mac.hex()).encode(),
                               headers.get("X-Anywhere-Signature", "").encode())
```

## 测试

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

自动化测试用可控的转写函数检查鉴权、分帧、时长、授权隔离、断流、撤权和持久化重试。真实模型与签名回调可用上面的本机试跑验证。
