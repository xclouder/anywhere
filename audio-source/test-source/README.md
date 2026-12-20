# 极简测试音源

在仓库根目录执行。只上传已有音频时，客户端仅需 `pip install "websockets>=14,<18"`。把管理页显示的音源令牌设为环境变量 `SOURCE_TOKEN`。

```powershell
$env:SOURCE_TOKEN = "替换为音源令牌"
python audio-source/test-source/send.py sample.wav
```

默认连接 `ws://127.0.0.1:8000/v1/audio`。也可以传入其他地址或把文件名换成 `-` 从标准输入读取原始 PCM16LE。下面的管道示例适用于 bash。

```sh
export SOURCE_TOKEN='替换为音源令牌'
ffmpeg -i input.mp3 -f s16le -ar 16000 -ac 1 - | python audio-source/test-source/send.py - --url wss://example.org/v1/audio
```

第一次联调可使用 `python audio-source/test-source/demo.py sample.wav`。该脚本使用管理密钥临时注册音源及接收端，详见[根目录说明](../../README.md)。
