# 参考与许可

## 罗技优联电量查询

本项目的 [logitech.py](../src/akko_monitor/logitech.py) 使用自己的 Win32 传输层。以下三个项目提供了设计参考，项目中未引入它们的源文件或二进制依赖。

- [BatterySenti · core/logitech_hidpp.py](https://github.com/sayuriovo/BatterySenti/blob/main/core/logitech_hidpp.py) 按接收器的 1 至 6 号槽位查询设备名称和各自支持的电量功能。
- [BatteryHub · src/drivers/logitech.cpp](https://github.com/krisgfx9/Wireless-Device-Battery-Monitor/blob/main/src/drivers/logitech.cpp) 将同一接收器的短报文和长报文接口配对，按设备和请求匹配回复。该项目的仓库名为 `Wireless-Device-Battery-Monitor`。
- [Octans · engine/hidpp.c](https://github.com/s0ng1v/Octans/blob/main/engine/hidpp.c) 对每次查询设置超时，并区分充电状态与有效电量。部分设备在充电时会返回无效的零值。
- [Logitech HID++ 2.0](https://github.com/Logitech/cpg-docs/blob/master/hidpp20/README.rst) 和 [Linux HID++ 驱动](https://github.com/torvalds/linux/blob/master/drivers/hid/hid-logitech-hidpp.c) 用于核对 0x1000 能力和充电状态。

## 托盘、启动策略与 AKKO 协议

- [2.4G-battery-viewer 的 PROMPT.md](https://github.com/yszyszysz233/2.4G-battery-viewer/blob/main/PROMPT.md)：参考其数字托盘、Win32 生命周期、启动文件夹和 HID 并发注意事项。没有采用其中其他设备的私有协议；保留本项目诊断日志。
- [SteamMonitorTray](https://github.com/Jazzwind/SteamMonitorTray)：参考并移植其自启动状态处理和三档启动显示策略，Python 实现独立维护，不读取或修改 SteamMonitorTray 配置。
- AKKO 3098N 电量读取使用本项目验证的设备协议；官方安装包、固件和个人分析资料不随源码发布。

SteamMonitorTray 原始许可如下：

```text
MIT License

Copyright (c) 2026 SteamMonitorTray contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
