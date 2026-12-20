# ESP32 按键音源

使用 ESP32 DevKit（esp32dev）、INMP441 I²S 数字麦克风、常开按钮和 PlatformIO。使用 3.3 V 供电，断电后接线。

| 引脚 | ESP32 |
| --- | --- |
| INMP441 VDD | 3V3 |
| GND 和 L/R | GND，选择左声道 |
| SCK / BCLK | GPIO26 |
| WS / LRCLK | GPIO25 |
| SD | GPIO33 |
| 按钮两端 | GPIO27 和 GND，启用内部上拉 |
| 录音指示灯 | GPIO2，使用板载 LED 或串联限流电阻的外接 LED |

1. 在管理页添加专用音源，给接收应用授权。
2. 将 `include/secrets.example.h` 复制到 `include/secrets.h`（已忽略），填写 Wi-Fi、服务器主机名或 IP、端口及音源令牌。主机名不用带协议和路径。无配置时可用示例值编译。
3. 本地明文测试使用空的 `ROOT_CA`。外部网络使用 WSS，把 `ROOT_CA` 设为服务证书对应的根 CA PEM 字符串，通常端口为 443，并确保设备能访问 NTP。
4. 在本目录执行以下命令，串口波特率 115200。

```sh
python -m pip install platformio
pio run
pio run -t upload
pio device monitor
```

按住按钮，等指示灯亮起后讲话。每 20 毫秒上传一帧，松开或达到服务端时长上限会结束本次录音。串口显示状态，出现 `Transcribed` 后可再次按下。若出现削波或音量过小，可调整 `src/main.cpp` 中的采样右移位数。固件包含配置中的令牌和 Wi-Fi 密码，请妥善保管。
