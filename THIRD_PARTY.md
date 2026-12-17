# 第三方组件与来源

本项目自有代码的 GPL-3.0-or-later 不会把所有第三方组件改成同一许可证。实际文本保存在 src/licenses；Windows 包保留完整许可目录，构建时另生成 Python 依赖清单。

| 组件 | 用途 | 来源与许可 |
| --- | --- | --- |
| FFmpeg / ffprobe 8.1.1 | 媒体处理 | [gyan.dev](https://www.gyan.dev/ffmpeg/builds/)，本次 full_build 启用 GPL 与 version3，按 GPL v3；源版本及构建参数见 src/licenses/FFmpeg/README.txt |
| Node.js 24.16.0 | 网页辅助 | [Node.js](https://nodejs.org/)，MIT 及随附依赖条款，完整 LICENSE 已保留 |
| playwright-core | 公开网页处理 | [Microsoft Playwright](https://github.com/microsoft/playwright)，Apache-2.0 及其 NOTICE |
| libxaac | 未加密 xHE-AAC 本地解码 | [ittiam-systems/libxaac](https://github.com/ittiam-systems/libxaac)，Apache-2.0；原构建来源及哈希见 src/licenses/libxaac |
| PySide6 / Qt | 桌面界面与网页组件 | [Qt for Python](https://doc.qt.io/qtforpython-6/licenses.html)，各组件许可见实际清单；保留可替换的动态组件 |
| yt-dlp / yt-dlp-ejs | 站点与播放器兼容 | [yt-dlp](https://github.com/yt-dlp/yt-dlp)，各自许可及依赖条款见清单 |
| faster-whisper / CTranslate2 / Whisper tiny | 本地语音识别 | [faster-whisper](https://github.com/SYSTRAN/faster-whisper)、[CTranslate2](https://github.com/OpenNMT/CTranslate2)、[Whisper](https://github.com/openai/whisper)，保留对应 MIT 许可 |
| 中文字体 | 中文显示 | src/fonts/OFL.txt 的 SIL Open Font License |
| Python、Pillow、NumPy、PyAV 等 | 运行和媒体处理 | 版本锁定于 src/requirements-lock.txt，实际许可见依赖清单 |

resources.lock.json 记录本次运行资源的实际 SHA-256 和大小；它证明文件完整性，不代替许可证，也不证明任意上游下载链接的长期可用性。

## 发布二进制时的对应源码

FFmpeg full_build 静态链接了多项第三方库；仅提供 FFmpeg 主仓库链接并不自动覆盖全部对应源码。发布者应对实际分发版本的 FFmpeg、其 GPL/LGPL 依赖及 Qt 组件提供合规的对应源码获取方式。当前记录保留了 FFmpeg 源版本、完整构建参数及上游来源，但**没有把完整第三方工具链对应源码核验冒充完成**。自动打包不会自动发布到 GitHub。

自有源码可独立公开；二进制发布前请依据实际依赖履行第三方条款。不要删除许可、把自有署名写到第三方版权字段，或将本项目视为第三方内容授权。

