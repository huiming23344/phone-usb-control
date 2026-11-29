# USB 操作手册

在物理连接手机的主机执行命令。Python 3.9 及以上可运行读取脚本。Skill 根目录里的 `config.local.json` 只在本机使用，手动指定其他路径时，`--config` 放在子命令前。

## Android

1. 安装 [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools)。在手机的开发者选项打开 USB 调试，接线后在手机上确认 Mac 或电脑的调试授权。
2. 运行 `adb devices -l`。状态 `unauthorized` 时检查手机上的授权提示。只有一台 USB Android 时，脚本用 `adb -d`。多台时，将目标的有线序列号填入 `android.serial`。
3. 打开目标 App，再运行读取命令。脚本使用 `uiautomator dump` 和 `adb shell input`。若系统不支持把树写到终端，脚本会使用设备临时文件并在读取后清理。

## iPhone

需要 macOS、Xcode、Node.js，以及已安装的 [Appium XCUITest 驱动](https://appium.github.io/appium-xcuitest-driver/latest/)。脚本通过驱动依赖的 `appium-ios-device` 做 USB 转发。这个启动方式直接向 WebDriverAgent 发请求；无需另起 Appium HTTP 服务。

1. USB 连接 iPhone，在手机上信任这台电脑。确认 `xcrun devicectl list devices` 显示目标已配对，开启 iOS 开发者模式。
2. 按 [真机签名说明](https://appium.github.io/appium-xcuitest-driver/latest/getting-started/provisioning-profile/) 给 WebDriverAgent 配置团队和唯一 bundle ID。`appium driver run xcuitest open-wda` 可打开工程。用已签名的 `WebDriverAgentRunner` 对有线真机执行 **Build for Testing**。终端可用如下命令，先把工程路径、稳定的本地构建目录和 UDID 填入对应变量。

   ```sh
   xcodebuild -project "$WDA_PROJECT" -scheme WebDriverAgentRunner \
     -destination "platform=iOS,id=$IOS_DEVICE" -derivedDataPath "$WDA_BUILD" \
     build-for-testing
   ```

3. 将 `Build/Products` 下的 `.xctestrun` 绝对路径填入 `ios.xctestrun`，保留整个 `Products` 目录及其相对结构。把真机 UDID 填入 `ios.device`。默认寻找 Appium Home 中的 `appium-ios-device`。若安装布局不同，填 `ios.usbmux_module` 指向该包的目录。
4. 手机保持解锁。若 iOS 拒绝启动签名有效的 WDA，在「设置 → 通用 → VPN 与设备管理」找到对应开发者，由机主确认信任。换机或开发签名过期后，检查签名描述文件是否覆盖当前真机，再重新构建。
5. 运行 `python3 scripts/phone.py read ios --app com.apple.Preferences --launch`。启动慢时可先运行并调整 `--startup-timeout 120`，待出现等待提示再解锁。成功后检查前台 bundle ID 和返回的设置标签。

同一部 iPhone 同时只启动一个 WDA 测试会话。若已有 Appium 会话，沿用该会话或先结束它。直连脚本的 Mac 转发端口仅监听 `127.0.0.1`，用后关闭。若连接反复失败，先查锁屏和签名，避免重复构建。需要查看本地开发日志时，可在 Xcode 手动运行同一签名工程。

## 临时防休眠与锁屏

Android 可在系统开发者选项设置「保持唤醒」。iPhone 限时阻止系统空闲休眠可使用 [pymobiledevice3 的 power-assertion](https://doronz88.github.io/pymobiledevice3/latest/cli/power-assertion/)，例如在授权后保持 30 分钟：

```sh
uvx pymobiledevice3 power-assertion --udid "$IOS_DEVICE" PreventUserIdleSystemSleep "USB work session" 1800
```

该请求有时限，Ctrl+C 可提前退出。本方法作用于系统空闲休眠，iPhone 屏幕自动锁定和各 App 的验证各按其设置执行。测试启动仍需要一台已解锁的设备。

## 控制回传量

默认按页面提取可见标签并去重，最多返回 24 项。用 `--filter 'Wi-Fi|蓝牙|通用'` 只回传与任务相关的文字。若只是重复检查列表，可用 `--pages` 在本地连续读取，页面内容重复会停止。标签重复时不要拿汇总作为逐笔记录；需要保留行顺序或重复次数的任务应在本机按业务行解析。诊断和分享时应避免整屏页面树、敏感字段和设备标识进入日志或 Git。
