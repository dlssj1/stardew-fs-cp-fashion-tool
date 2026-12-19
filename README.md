> **⚠️ 免责声明 / Disclaimer — Personal Local Conversion Only - Do NOT Redistribute**
>
> **中文**：本工具**仅供个人本地格式转换自用**。严禁将使用本工具转换后的任何第三方衣服、帽子、发型、裤子或饰品素材用于二次分发、重新打包上传、商用或侵占原作者版权。请始终尊重并遵守原作者的授权条款。
>
> **English**: **Personal Local Conversion Only - Do NOT Redistribute.** This tool is strictly for personal, local format conversion. You MUST NOT redistribute, re-package, re-upload, monetize, or claim ownership of any converted third-party clothing, hats, hairstyles, pants, or accessory assets. Always respect original creators' licenses and permissions.

# Stardew Valley 1.6 Fashion Sense & Content Patcher Clothing/Hairstyle Tool
# 《星露谷物语》1.6 合并衣服/发型 PNG 转 Fashion Sense & Content Patcher 制包工具

一款纯离线、开源的桌面工具，用于将《星露谷物语》（Stardew Valley 1.6）合并服装/发型 PNG 图切分、对齐并一键打包为 **Fashion Sense (`[FS]`)** 或 **Content Patcher 1.6 原生新增 (`[CP]`)** 内容包。

A purely offline, open-source desktop tool for slicing, aligning, and one-click packaging merged Stardew Valley 1.6 clothing/hairstyle sprite sheets into **Fashion Sense (`[FS]`)** or additive **Content Patcher 1.6 (`[CP]`)** content packs.

---

## ⚠️ 素材说明 / Asset Notice

- **本仓库不包含任何《星露谷物语》游戏原版贴图或第三方 Mod 素材**（包括但不限于任何 PNG、XNB、参考底图或压缩包），用户需自行准备本地合规 PNG 图片。
- 本工具全程**纯本地只读原图、复制输出到独立目录**，绝不会修改或删除您的原始图片，也绝不联网或调用任何外部 API。
- **This repository contains NO vanilla Stardew Valley textures or third-party Mod assets** (no PNGs, XNBs, template sheets, or archives). Users must provide their own local PNG files.
- All operations run **100% offline**, reading source images in read-only mode and exporting to a separate output folder without modifying original files.

---

## ✨ 核心功能 / Core Features

### 中文
1. **标准格子图切分 & 非标散图对齐**：
   - 内置星露谷 1.6 常用标准预设：上衣 (`8×32`)、帽子 (`20×80`)、发型 (`16×96`)、饰品 (`16×16`)、裤子/裙子 (`16×32`)。
   - 支持**自定义单格宽×高**、**自定义行×列**、**起始偏移 X/Y 自动去透明留白对齐**、**透明缝隙自动切块（非标散图）**，以及**整图作为 1 件（高清单品自动匹配 FS Scale）**。
   - 自动清理全透明区域隐含杂色、过滤空白格与微小杂点，自动识别 256px 宽上衣表右半染色遮罩及灰白可染色素材。
2. **一键打包为 1.6 Fashion Sense (`[FS]`) 与 Content Patcher (`[CP]`)**：
   - **Fashion Sense (`[FS]`)**：支持全部 5 类服装/发型与任意尺寸/高清贴图，严格按照 Fashion Sense 6.3.0 格式生成目录结构与四方向/三方向 JSON，默认保留彩色原图不被灰度覆盖，并可按需开启游戏内调色盘染色。
   - **Content Patcher (`[CP]`)**：支持星露谷 1.6 原生 `Data/Shirts`（上衣）与 `Data/Hats`（帽子）**纯新增模式**（绝不覆盖原版服装槽位），自动拦截超尺寸与不支持类型防止裁毁原图。
   - **安全防覆盖**：输出目录撞名自动顺延 `_2` / `_3`，并在 `manifest.json` 末尾附带本地转换声明与中文转换报告。
3. **流畅桌面交互**：
   - 支持 `tkinterdnd2` 原生拖拽 PNG（兼容中文与空格路径）、分页缩略图预览（像素最近邻清晰放大 + 透明棋盘底）、单件勾选与批量改名、以及异常写入 `crash.log` 防静默闪退。

### English
1. **Standard Sprite Sheet Slicing & Non-Standard Sheet Alignment**:
   - Built-in Stardew Valley 1.6 presets: Shirts (`8×32`), Hats (`20×80`), Hairstyles (`16×96`), Accessories (`16×16`), and Pants/Skirts (`16×32`).
   - Supports **custom cell size**, **custom rows × columns**, **automatic transparent margin trimming with X/Y start offsets**, **transparent-gap auto slicing** for irregular/scattered sheets, and **whole-image single-item mode** with automatic Fashion Sense HD `Scale` matching.
   - Automatically scrubs hidden RGB values in transparent pixels, skips empty/noise cells, detects the right-half dye mask on 256px-wide shirt sheets, and auto-detects grayscale dyeable assets.
2. **One-Click Stardew Valley 1.6 `[FS]` & `[CP]` Packaging**:
   - **Fashion Sense (`[FS]`)**: Supports all 5 categories and arbitrary/HD resolutions, generating valid Fashion Sense 6.3.0 packs with directional coordinates, `DisableGrayscale` color protection, and optional dyeability.
   - **Content Patcher (`[CP]`)**: Generates additive Stardew Valley 1.6 `Data/Shirts` and `Data/Hats` packs without overwriting vanilla slots, automatically blocking oversized or unsupported types.
   - **Safe Non-Destructive Export**: Auto-increments folder names (`_2`, `_3`) on collision and writes a conversion report alongside each pack.
3. **Desktop GUI**:
   - Native drag-and-drop via `tkinterdnd2`, paginated crisp nearest-neighbor thumbnail preview on checkerboard background, per-item selection & renaming, and crash logging to `crash.log`.

---

## 🚀 环境依赖与启动步骤 / Requirements & Quick Start

### 环境要求 / Prerequisites
- **Windows**（推荐 Windows 10 / 11，桌面 GUI 基于 `tkinter` + `tkinterdnd2`）
- **Python 3.10+**（安装时请勾选 `Add Python to PATH` 及自带的 `tcl/tk` 组件）

### 1. 一键安装依赖 / One-Click Setup (Windows)

- **Windows 推荐（小白一键配置 / Recommended）**：直接双击根目录的 **`首次运行_一键安装依赖.bat`**，脚本会自动检测 Python、创建 `.venv` 虚拟环境并安装全部依赖。
- **手动命令行安装 / Manual CLI Setup**：
  ```powershell
  python -m venv .venv
  .\.venv\Scripts\python.exe -m pip install -r requirements.txt
  ```

核心依赖 (`requirements.txt`)：
- `Pillow>=10.0.0`
- `numpy>=1.24.0`
- `tkinterdnd2>=0.3.0`

### 2. 启动工具 / Launch the Tool

- **双击启动（推荐 / Recommended）**：依赖安装完成后，直接双击根目录的 **`启动工具.bat`** 即可无黑框启动（后续每次使用直接双击它即可）。
- **调试启动（排查报错 / Debug Mode）**：双击 `调试启动_排错用.bat`，退出后会保留终端输出；如遇异常可查看根目录生成的 `crash.log`。
- **命令行启动 / CLI Launch**：
  ```powershell
  .\.venv\Scripts\python.exe -m src.gui
  ```

### 3. 运行离线自检 / Run Offline Unit Tests

双击 `自检防改坏.bat`，或运行：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试脚本全部使用内存动态生成的临时测试图，不依赖任何游戏素材文件。

---

## 📁 项目结构 / Project Structure

```text
stardew-fs-cp-fashion-tool/
├── src/
│   ├── __init__.py
│   ├── clothing_slicer.py    # 切块引擎、留白偏移对齐、自动识别与杂点过滤
│   ├── fs_writer.py          # Fashion Sense 6.3.0 内容包生成器
│   ├── cp_clothing_writer.py # 星露谷 1.6 Content Patcher 原生新增生成器
│   ├── gui.py                # 桌面工作台界面与分页预览
│   └── win_drop.py           # tkinterdnd2 拖拽解析与 crash.log 兜底
├── tests/
│   └── test_clothing.py      # 全离线自动化单元测试（无素材依赖）
├── 首次运行_一键安装依赖.bat # Windows 首次使用一键创建 .venv 并装依赖
├── 启动工具.bat              # 双击启动 GUI
├── 调试启动_排错用.bat       # 带控制台输出的调试启动脚本
├── 自检防改坏.bat            # 一键运行单元测试
├── requirements.txt          # Python 第三方依赖清单
├── .gitignore
├── LICENSE                   # MIT License
└── README.md
```

---

## 📄 开源协议 / License

本项目采用 [MIT License](LICENSE) 开源，Copyright (c) 2026 `dlsj1`。
