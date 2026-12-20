# 第三方组件和发布核对

| 组件 | 来源与随包声明 |
| --- | --- |
| MFAAvalonia | [上游源码](https://github.com/MaaXYZ/MFAAvalonia)。使用官方运行文件构建的候选包在 `MFA-SOURCE.md` 记录了具体源码提交、官方发行文件和校验值。许可文本见 `licenses/LICENSE-MFA-GPL-3.0`。来自工作目录的旧版 Windows EXE/DLL 仍需单独确认对应源码。 |
| MaaFramework | [上游源码](https://github.com/MaaXYZ/MaaFramework)。项目已有 LGPL 文本见 `licenses/LICENSE-MaaFramework-LGPL-3.0`，Python 包自带的许可证和元数据保存在 `agent/vendor`。分发前核对桌面原生 DLL 对应的版本和声明。 |
| Python、NumPy 与 OpenCV | 解释器许可见 `portable/python/LICENSE.txt`。NumPy、OpenCV 和其他 Python 依赖的版本及声明随 `agent/vendor` 下各包的 `dist-info` 提供。 |
| .NET | 随附 `portable/dotnet/LICENSE.txt` 和 `portable/dotnet/ThirdPartyNotices.txt`。 |

MaaZjcs 是《杖剑传说》的非官方日常操作辅助工具，通过识别模拟器画面和模拟点击执行用户勾选的任务。[雷霆通行证服务条款](https://www.leiting.com/common/protocol.html) 第 6.3 条涉及多类第三方软件，具体适用性取决于实际功能和用途。

随包公开提供的项目图标、界面识别模板和联动图片，应按各自来源核对可分发依据。

正式收录前应准备可访问的源码仓库和发行页，并与 [Mirror 酱](https://github.com/MirrorChyan/docs) 确认 `res_id`、下载上传流程和项目展示资料。候选包用于验收。

## 世界探索、星海巡游和本机视觉脱困

改编自 [gaofeng21cn/zjcs-auto](https://github.com/gaofeng21cn/zjcs-auto/tree/f3856479714c0aa820e07ca6ef64228a4c8e7df1) 的 world_explorer.py、local_vlm_rescue.py 及相关测试。已适配 Windows、MuMu 和本项目的任务接口。

MIT License

Copyright (c) 2026 gaofeng21cn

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
