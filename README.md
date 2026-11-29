# 手机 USB 操作 Skill

给能接触实体手机的 Agent 复用的 USB 操作流程。Android 走 ADB，iPhone 走 Xcode 签名的 WebDriverAgent。脚本可以确认目标 App、读取可见控件、按标签点击，并在一次调用里连续滚动读取。页面树在主机本地解析，只返回任务需要的文字。

## 开始使用

1. 将整个文件夹复制到 Codex 的技能目录，目录名为 `phone-usb-control`。其他 Agent 可以直接读取 [SKILL.md](SKILL.md)。
2. 按 [USB 操作手册](references/usb.md) 安装对应平台工具。需要指定设备或 WDA 构建时，复制 `config.example.json` 为 `config.local.json`，填入本机值。
3. 在文件夹内运行以下命令，再用系统「设置」做一次小范围验证。

   ```sh
   python3 scripts/phone.py devices
   python3 scripts/phone.py read android --app com.android.settings --filter 'Wi-Fi|蓝牙|设置'
   python3 scripts/phone.py read ios --app com.apple.Preferences --launch --filter 'Wi-Fi|蓝牙|通用'
   ```

在 Codex 中可以直接说「用 `$phone-usb-control` 检查 USB 手机，打开并读取系统设置」。复用发生在能访问该 USB 设备的主机上。配置示例只包含占位符，真机 ID、开发签名、私有路径和页面数据保留在本机。
