# 书屋 · 桌面电子书下载器 & 安卓手机版

纸墨书房风格的电子书工具，内置**番茄小说·手机版**书源（App 网关签名与解密），支持自定义书源规则与 Legado 常用字段导入。包含两个可独立使用的版本：

- **电脑版（Windows 桌面端，`desktop/`）**：Python 3.12 + Tkinter 自绘界面，PyInstaller 打包单文件 exe。当前版本 **v1.10.0**。
- **手机版（独立安卓 APK，`android/`）**：Java WebView + Chaquopy 内嵌 Python 3.12 运行时，**不依赖电脑开着**，在手机上直接搜书、下载、离线阅读、导出电子书。当前版本 **v1.1.0**。

> 本工具仅供个人阅读与学习使用，请遵守各书源的版权与用户协议。

## 主要功能

- **番茄小说·手机版找书**：走番茄 App 手机版搜索接口（带设备签名），自动过滤有声书；支持关键词、书籍 ID、网页链接和 App 分享短链找书。
- **分类书库**：直接浏览番茄官网 36 个主分类书库（男生/女生频道、连载/完结、最热/最新/字数排序、翻页），自动还原官网字体反爬混淆的书名与简介。
- **番茄账号登录与云端书架同步**：登录自己的番茄账号后，可一键拉取个人云端书架和云端阅读进度（只读同步，不修改手机上的书架），支持单本或批量「一键下载」到本地。
- **一键下载整本**：自动拉取目录并创建下载任务，无需手动勾章节；未登录自动跳过付费章节，登录后按账号权限获取；支持暂停、续传、重试失败章节。
- **优先书源封面**：书卡、列表、预览和书架都优先使用书源原封面，仅书源无封面时才显示传统线装书风格的通用占位封面。
- **离线阅读与导出**：内置阅读器（字号调节、纸白/暖黄/夜间主题），支持导出 **EPUB / TXT**（手机版导出文件保存在手机「下载 (Download) / 书屋」目录）。

## 界面预览（手机版）

| 分类书库 | 同步云端书架 | 内置阅读器 |
| :---: | :---: | :---: |
| ![分类书库](docs/screenshots/mobile_library.png) | ![云端书架](docs/screenshots/mobile_shelf_sync.png) | ![阅读器](docs/screenshots/mobile_reader.png) |

## 下载使用

请到仓库右侧 **Releases** 页面下载编译好的安装包：

- 电脑版：`ShuWu-Desktop-*.exe`（下载后双击直接运行，无需安装 Python）
- 手机版：`ShuWu-Mobile-*.apk`（发送到安卓手机点击安装，支持 Android 7.0 及以上；首次安装按系统提示允许「未知来源」即可）

## 从源码运行 / 编译

### 电脑版（`desktop/`）

```bash
cd desktop
pip install -r requirements.txt
python main.py
```

打包 exe（Python 3.12 + PyInstaller）：

```bash
python tools/build_exe.py
# 产物在 desktop/dist/书屋.exe
```

测试：

```bash
python -m pytest -q
```

### 手机版 APK（`android/`）

需要 JDK 17、Android SDK 34、Gradle 8.7 和 Chaquopy 17.2.0（无需额外安装 NDK，也无需 pip 第三方依赖）。

1. 在 `android/local.properties` 写入你的本机 SDK 路径，例如 `sdk.dir=C:////Users////你的用户名////AppData////Local////Android////Sdk`。
2. 用 Android Studio 或命令行执行：

```bash
gradle assembleRelease
```

3. 用你自己的签名密钥库对生成的 `app-release-unsigned.apk` 执行 `zipalign` 与 `apksigner` 签名。

> 注意：仓库中不包含签名密钥库（`*.keystore`），公开发布时请勿把个人密钥库或密码提交到仓库。

## 目录结构

```
desktop/    电脑版完整源码（Python 3.12 + Tkinter）
android/    手机版完整源码（Java WebView + Chaquopy Python 后端 + 内嵌 H5 界面）
docs/       界面预览截图
```
