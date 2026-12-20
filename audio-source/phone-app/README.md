# Android 音源

原生 Java 应用，适用于 Android 8.0 及以上。使用 Android Studio 打开当前目录，或配置 JDK 17/21、Android SDK 36 和 ANDROID_HOME 后在当前目录执行以下命令。

```powershell
.\gradlew.bat :app:assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Linux / macOS 使用 `./gradlew :app:assembleDebug`。调试包支持在可信局域网使用 WS，正式包应使用 WSS。

1. 在服务管理页添加音源，复制音源令牌，勾选需要接收文本的应用。
2. 填写完整地址和令牌。例如 `wss://example.org/v1/audio`。Android 模拟器连接电脑可用 `ws://10.0.2.2:8000/v1/audio`，真机使用服务器局域网地址。
3. 点击开始录音，允许麦克风权限，看到计时后开始讲话。音频每 40 毫秒上传。点击结束按钮或达到服务端上限后，等待转写结果。
4. 录音时保持应用在前台。切到后台会断开连接。已经发送结束帧的录音仍可能完成投递。应用保存服务器地址，令牌只在当前页面的内存中保留。
