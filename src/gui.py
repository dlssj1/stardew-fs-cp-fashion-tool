"""
模块 4：星露谷 1.6 服装/发型合并图切块制包桌面工作台（src/gui.py）

特点：
- 复用 src/win_drop.py（tkinterdnd2 原生拖拽 + faulthandler + crash.log 兜底，严禁 windnd）
- 顶部拖放区 + 自动类型/网格识别提示
- 参数区支持 5 大服装类型、4 种切块方式、杂点阈值过滤与一键重新切块
- 中间缩略图预览区采用分页渲染（每页 40 件，NEAREST 清晰放大 + 棋盘透明底），
  支持单件勾选、改名、全选/全不选/反选与全局可染色开关，200+ 件大图不卡顿
- 底部导出区支持 仅 FS / 仅 CP 1.6 新增 / FS + CP 同时生成，不支持 CP 的类型自动灰掉并提示
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from src.clothing_slicer import (
    CLOTHING_PRESETS,
    CLOTHING_TYPE_ORDER,
    ClothingSlice,
    ClothingType,
    SliceMode,
    SliceResult,
    recommend_clothing_config,
    slice_clothing_sheet,
)
from src.cp_clothing_writer import (
    CP_SUPPORTED_TYPES,
    check_cp_compatibility,
    write_cp_clothing_pack,
)
from src.fs_writer import write_fs_pack
from src.win_drop import enable_faulthandler, install_global_crash_guard, parse_dnd_files

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    HAS_TKDND = True
except Exception:
    DND_FILES = None
    TkinterDnD = None
    HAS_TKDND = False

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
CRASH_LOG_PATH = PROJECT_ROOT / "crash.log"

PAGE_SIZE = 40
CARDS_PER_ROW = 5
THUMB_BOX_W = 96
THUMB_BOX_H = 96

SLICE_MODE_LABELS: dict[SliceMode, str] = {
    "preset": "标准预设",
    "cell_size": "自定义单格宽×高",
    "grid": "自定义行×列",
    "auto_gap": "自动找缝隙",
    "whole_item": "整图作为 1 件（高清/异形单品）",
}
SLICE_MODE_ORDER: tuple[SliceMode, ...] = ("preset", "cell_size", "grid", "auto_gap", "whole_item")


def _make_checkerboard(width: int, height: int, tile: int = 8) -> Image.Image:
    """生成浅灰白棋盘格底图，方便看清白色或浅色像素服装。"""
    bg = Image.new("RGBA", (width, height), (242, 242, 242, 255))
    draw = ImageDraw.Draw(bg)
    for y in range(0, height, tile):
        for x in range(0, width, tile):
            if ((x // tile) + (y // tile)) % 2 == 1:
                draw.rectangle((x, y, x + tile - 1, y + tile - 1), fill=(224, 224, 224, 255))
    return bg


def render_crisp_thumbnail(img: Image.Image, box_w: int = THUMB_BOX_W, box_h: int = THUMB_BOX_H) -> Image.Image:
    """使用 NEAREST 像素最近邻算法清晰放大/缩放切块图，并叠放到棋盘格背景居中显示。"""
    rgba = img.convert("RGBA")
    src_w, src_h = rgba.size
    if src_w <= 0 or src_h <= 0:
        return _make_checkerboard(box_w, box_h)

    scale = min(box_w / src_w, box_h / src_h)
    if scale >= 1.0:
        # 像素图优先整数倍放大，边缘最锐利
        int_scale = max(1, int(math.floor(scale)))
        new_w = src_w * int_scale
        new_h = src_h * int_scale
    else:
        new_w = max(1, int(round(src_w * scale)))
        new_h = max(1, int(round(src_h * scale)))

    resized = rgba.resize((new_w, new_h), Image.Resampling.NEAREST)
    canvas = _make_checkerboard(box_w, box_h)
    paste_x = (box_w - new_w) // 2
    paste_y = (box_h - new_h) // 2
    canvas.alpha_composite(resized, (paste_x, paste_y))
    return canvas


class ClothingPackagerApp:
    """星露谷 1.6 服装/发型 FS & CP 打包工作台主窗口控制器。"""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("星露谷 1.6 服装/发型合并图切块制包工具 (FS & CP)")
        self.root.geometry("1040x780")
        self.root.minsize(920, 680)

        self._on_drop_error = install_global_crash_guard(self.root, CRASH_LOG_PATH)

        # 状态数据
        self.current_image_path: Path | None = None
        self.slice_result: SliceResult | None = None
        self.slices: list[ClothingSlice] = []
        self.current_page: int = 1
        self.last_output_dir: Path | None = None
        self._thumb_refs: list[ImageTk.PhotoImage] = []
        self._card_vars: list[Any] = []

        # 绑定变量
        self.path_var = tk.StringVar(value="尚未载入图片（请拖入 PNG 合并图或点击右侧按钮选择）")
        self.recommend_var = tk.StringVar(value="提示：支持韩网 / 星露谷标准上衣(8×32)、帽子(20×80)、发型(16×96)及自定义切块")
        self.clothing_type_var = tk.StringVar(value="shirts")
        self.slice_mode_var = tk.StringVar(value="preset")
        self.cell_w_var = tk.StringVar(value="8")
        self.cell_h_var = tk.StringVar(value="32")
        self.cols_var = tk.StringVar(value="16")
        self.rows_var = tk.StringVar(value="1")
        self.offset_x_var = tk.StringVar(value="0")
        self.offset_y_var = tk.StringVar(value="0")
        self.min_pixels_var = tk.StringVar(value="4")
        self.shirts_left_half_var = tk.BooleanVar(value=False)
        self.hat_show_real_hair_var = tk.BooleanVar(value=True)
        self.auto_hd_scale_var = tk.BooleanVar(value=True)
        self.global_dye_var = tk.BooleanVar(value=False)

        self.page_info_var = tk.StringVar(value="第 0 / 0 页 · 共 0 件 · 已勾选 0 件")
        self.export_format_var = tk.StringVar(value="fs")
        self.cp_hint_var = tk.StringVar(value="")
        self.mod_name_var = tk.StringVar(value="MyClothingPack")
        self.author_var = tk.StringVar(value="LocalUser")
        self.output_dir_var = tk.StringVar(value=str(DEFAULT_OUTPUT_DIR))
        self.status_var = tk.StringVar(value="就绪：拖入任意 PNG 合并图即可自动识别并切块预览。")

        self._build_ui()
        self._bind_drag_and_drop()
        self._sync_mode_inputs()
        self._sync_cp_export_state()

    # ------------------------------------------------------------------
    # 界面搭建
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        style = ttk.Style(self.root)
        try:
            if "vista" in style.theme_names():
                style.theme_use("vista")
            elif "clam" in style.theme_names():
                style.theme_use("clam")
        except Exception:
            pass

        main = ttk.Frame(self.root, padding=10)
        main.pack(fill=tk.BOTH, expand=True)

        # 1. 顶部拖放区
        self._build_top_drop_area(main)
        # 2. 参数区
        self._build_param_area(main)
        # 3. 中间分页缩略图预览区
        self._build_preview_area(main)
        # 4. 底部导出区
        self._build_export_area(main)
        # 5. 状态栏
        status_bar = ttk.Label(
            self.root,
            textvariable=self.status_var,
            relief=tk.SUNKEN,
            anchor=tk.W,
            padding=(8, 4),
        )
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)

    def _build_top_drop_area(self, parent: ttk.Frame) -> None:
        top_frame = ttk.LabelFrame(parent, text="1. 载入服装/发型合并 PNG", padding=8)
        top_frame.pack(fill=tk.X, pady=(0, 6))

        self.drop_box = tk.Frame(
            top_frame,
            bg="#f0f6ff",
            highlightbackground="#4a89dc",
            highlightthickness=2,
            height=58,
        )
        self.drop_box.pack(fill=tk.X)
        self.drop_box.pack_propagate(False)

        inner = tk.Frame(self.drop_box, bg="#f0f6ff")
        inner.pack(fill=tk.BOTH, expand=True, padx=10, pady=6)

        self.drop_label = tk.Label(
            inner,
            text="把合并 PNG 大图直接拖到这里（支持中文/空格路径）",
            bg="#f0f6ff",
            fg="#1f4e8c",
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor=tk.W,
        )
        self.drop_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        ttk.Button(inner, text="选择 PNG 文件...", command=self._choose_png_file).pack(side=tk.RIGHT, padx=(8, 0))

        info_row = ttk.Frame(top_frame)
        info_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(info_row, text="当前文件：").pack(side=tk.LEFT)
        ttk.Label(info_row, textvariable=self.path_var, foreground="#333333").pack(side=tk.LEFT, fill=tk.X, expand=True)

        ttk.Label(top_frame, textvariable=self.recommend_var, foreground="#0b6e4f", wraplength=980).pack(
            fill=tk.X, pady=(3, 0), anchor=tk.W
        )

    def _build_param_area(self, parent: ttk.Frame) -> None:
        param_frame = ttk.LabelFrame(parent, text="2. 服装类型与切块参数", padding=8)
        param_frame.pack(fill=tk.X, pady=(0, 6))

        # 第一行：服装类型单选
        row1 = ttk.Frame(param_frame)
        row1.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row1, text="服装类型：").pack(side=tk.LEFT, padx=(0, 6))
        for ctype in CLOTHING_TYPE_ORDER:
            preset = CLOTHING_PRESETS[ctype]
            ttk.Radiobutton(
                row1,
                text=preset.label_zh,
                value=ctype,
                variable=self.clothing_type_var,
                command=self._on_clothing_type_changed,
            ).pack(side=tk.LEFT, padx=(0, 10))

        # 第二行：切块方式 + 尺寸/行列 + 杂点阈值 + 重新切块按钮
        row2 = ttk.Frame(param_frame)
        row2.pack(fill=tk.X)

        ttk.Label(row2, text="切块方式：").pack(side=tk.LEFT, padx=(0, 4))
        self.mode_combo = ttk.Combobox(
            row2,
            state="readonly",
            width=24,
            values=[SLICE_MODE_LABELS[m] for m in SLICE_MODE_ORDER],
        )
        self.mode_combo.current(0)
        self.mode_combo.pack(side=tk.LEFT, padx=(0, 8))
        self.mode_combo.bind("<<ComboboxSelected>>", self._on_mode_combo_changed)

        ttk.Label(row2, text="单格宽:").pack(side=tk.LEFT)
        self.entry_cell_w = ttk.Entry(row2, textvariable=self.cell_w_var, width=4)
        self.entry_cell_w.pack(side=tk.LEFT, padx=(2, 5))

        ttk.Label(row2, text="高:").pack(side=tk.LEFT)
        self.entry_cell_h = ttk.Entry(row2, textvariable=self.cell_h_var, width=4)
        self.entry_cell_h.pack(side=tk.LEFT, padx=(2, 8))

        ttk.Label(row2, text="列:").pack(side=tk.LEFT)
        self.entry_cols = ttk.Entry(row2, textvariable=self.cols_var, width=4)
        self.entry_cols.pack(side=tk.LEFT, padx=(2, 5))

        ttk.Label(row2, text="行:").pack(side=tk.LEFT)
        self.entry_rows = ttk.Entry(row2, textvariable=self.rows_var, width=4)
        self.entry_rows.pack(side=tk.LEFT, padx=(2, 8))

        ttk.Label(row2, text="起始偏移 X:").pack(side=tk.LEFT)
        self.entry_offset_x = ttk.Entry(row2, textvariable=self.offset_x_var, width=4)
        self.entry_offset_x.pack(side=tk.LEFT, padx=(2, 4))

        ttk.Label(row2, text="Y:").pack(side=tk.LEFT)
        self.entry_offset_y = ttk.Entry(row2, textvariable=self.offset_y_var, width=4)
        self.entry_offset_y.pack(side=tk.LEFT, padx=(2, 8))

        ttk.Label(row2, text="杂点阈值:").pack(side=tk.LEFT)
        self.entry_min_px = ttk.Entry(row2, textvariable=self.min_pixels_var, width=4)
        self.entry_min_px.pack(side=tk.LEFT, padx=(2, 8))

        ttk.Button(row2, text="重新切块", command=self.reslice).pack(side=tk.RIGHT)

        # 第三行：类型/模式专属便捷开关
        row3 = ttk.Frame(param_frame)
        row3.pack(fill=tk.X, pady=(6, 0))
        self.chk_shirts_left_half = ttk.Checkbutton(
            row3,
            text="256宽上衣表仅切左半128px（跳过右半染色区）",
            variable=self.shirts_left_half_var,
            command=self._on_shirts_left_half_toggled,
        )
        self.chk_shirts_left_half.pack(side=tk.LEFT, padx=(0, 12))

        self.chk_auto_hd_scale = ttk.Checkbutton(
            row3,
            text="高清单品自动匹配 FS Scale（如4倍高清写1.0）",
            variable=self.auto_hd_scale_var,
            command=self._on_auto_hd_scale_toggled,
        )
        self.chk_auto_hd_scale.pack(side=tk.LEFT, padx=(0, 12))

        self.chk_hat_show_real_hair = ttk.Checkbutton(
            row3,
            text="CP 帽子不压扁头发（发夹/蝴蝶结建议勾选，默认勾选）",
            variable=self.hat_show_real_hair_var,
        )
        self.chk_hat_show_real_hair.pack(side=tk.LEFT)

    def _build_preview_area(self, parent: ttk.Frame) -> None:
        preview_frame = ttk.LabelFrame(parent, text="3. 切块预览与筛选（分页显示，大图不卡顿）", padding=8)
        preview_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 6))

        # 顶部操作条
        toolbar = ttk.Frame(preview_frame)
        toolbar.pack(fill=tk.X, pady=(0, 6))

        ttk.Button(toolbar, text="全选", width=7, command=self._select_all).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(toolbar, text="全不选", width=7, command=self._deselect_all).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(toolbar, text="反选", width=7, command=self._invert_selection).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Checkbutton(
            toolbar,
            text="允许游戏内调色盘染色（默认关闭，保护韩网彩色原图不变灰）",
            variable=self.global_dye_var,
            command=self._on_global_dye_toggled,
        ).pack(side=tk.LEFT)

        # 分页控制放右侧
        pager = ttk.Frame(toolbar)
        pager.pack(side=tk.RIGHT)
        self.btn_prev = ttk.Button(pager, text="上一页", width=7, command=self._prev_page)
        self.btn_prev.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(pager, textvariable=self.page_info_var).pack(side=tk.LEFT, padx=4)
        self.btn_next = ttk.Button(pager, text="下一页", width=7, command=self._next_page)
        self.btn_next.pack(side=tk.LEFT, padx=(4, 0))

        # 可滚动卡片画布
        self.canvas_holder = ttk.Frame(preview_frame)
        self.canvas_holder.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(
            self.canvas_holder,
            bg="#fafafa",
            highlightthickness=1,
            highlightbackground="#d0d0d0",
        )
        vbar = ttk.Scrollbar(self.canvas_holder, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vbar.set)

        vbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.cards_container = ttk.Frame(self.canvas)
        self._canvas_window = self.canvas.create_window((0, 0), window=self.cards_container, anchor=tk.NW)

        self.cards_container.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self._canvas_window, width=e.width),
        )
        # 鼠标进入预览区域即全局接管滚轮，确保停在卡片/缩略图/输入框上也能流畅滚动；离开区域时解绑
        self.canvas.bind("<Enter>", self._bind_preview_mousewheel)
        self.canvas.bind("<Leave>", self._unbind_preview_mousewheel)
        self.cards_container.bind("<Enter>", self._bind_preview_mousewheel)
        self.cards_container.bind("<Leave>", self._unbind_preview_mousewheel)

    def _build_export_area(self, parent: ttk.Frame) -> None:
        export_frame = ttk.LabelFrame(parent, text="4. 导出内容包设置", padding=8)
        export_frame.pack(fill=tk.X)

        # 第一行：导出格式
        row1 = ttk.Frame(export_frame)
        row1.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row1, text="导出格式：").pack(side=tk.LEFT, padx=(0, 6))

        self.rb_fs = ttk.Radiobutton(
            row1,
            text="仅生成 FS（推荐，全类型支持）",
            value="fs",
            variable=self.export_format_var,
        )
        self.rb_fs.pack(side=tk.LEFT, padx=(0, 12))

        self.rb_cp = ttk.Radiobutton(
            row1,
            text="仅生成 CP 1.6 新增（仅标准上衣/帽子）",
            value="cp",
            variable=self.export_format_var,
        )
        self.rb_cp.pack(side=tk.LEFT, padx=(0, 12))

        self.rb_both = ttk.Radiobutton(
            row1,
            text="FS + CP 同时生成",
            value="both",
            variable=self.export_format_var,
        )
        self.rb_both.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(row1, textvariable=self.cp_hint_var, foreground="#b45309").pack(side=tk.LEFT)

        # 第二行：Mod 名称 / 作者 / 输出目录 / 按钮
        row2 = ttk.Frame(export_frame)
        row2.pack(fill=tk.X)

        ttk.Label(row2, text="Mod 名称:").pack(side=tk.LEFT)
        ttk.Entry(row2, textvariable=self.mod_name_var, width=20).pack(side=tk.LEFT, padx=(4, 10))

        ttk.Label(row2, text="作者:").pack(side=tk.LEFT)
        ttk.Entry(row2, textvariable=self.author_var, width=12).pack(side=tk.LEFT, padx=(4, 10))

        ttk.Label(row2, text="输出目录:").pack(side=tk.LEFT)
        ttk.Entry(row2, textvariable=self.output_dir_var, width=28).pack(side=tk.LEFT, padx=(4, 4), fill=tk.X, expand=True)
        ttk.Button(row2, text="浏览...", width=7, command=self._choose_output_dir).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(row2, text="打开输出文件夹", command=self._open_output_dir).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(row2, text="一键生成", command=self._on_export_clicked).pack(side=tk.RIGHT)

    # ------------------------------------------------------------------
    # 拖拽与交互逻辑
    # ------------------------------------------------------------------

    def _bind_drag_and_drop(self) -> None:
        if not HAS_TKDND or DND_FILES is None:
            return
        for widget in (self.root, self.drop_box, self.drop_label):
            try:
                widget.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
                widget.dnd_bind("<<Drop>>", self._handle_drop)  # type: ignore[attr-defined]
            except Exception:
                pass

    def _handle_drop(self, event: Any) -> None:
        """拖拽回调只做路径解析并立即通过 after(0, ...) 异步回主线程处理，绝不阻塞资源管理器。"""
        try:
            paths = parse_dnd_files(self.root, getattr(event, "data", ""))
            self.root.after(0, lambda p=paths: self._process_dropped_paths(p))
        except Exception as exc:
            self._on_drop_error(exc)

    def _process_dropped_paths(self, paths: list[str]) -> None:
        try:
            png_paths = [Path(p) for p in paths if Path(p).is_file() and Path(p).suffix.lower() == ".png"]
            if not png_paths:
                messagebox.showwarning("未检测到 PNG 图片", "请拖入扩展名为 .png 的服装/发型合并图文件。")
                return
            self.load_image_file(png_paths[0])
        except Exception as exc:
            self._on_drop_error(exc)

    def _choose_png_file(self) -> None:
        chosen = filedialog.askopenfilename(
            title="选择星露谷服装/发型合并 PNG",
            filetypes=[("PNG 图片", "*.png"), ("所有文件", "*.*")],
        )
        if chosen:
            self.load_image_file(Path(chosen))

    def _choose_output_dir(self) -> None:
        chosen = filedialog.askdirectory(title="选择内容包输出目录", initialdir=self.output_dir_var.get() or str(DEFAULT_OUTPUT_DIR))
        if chosen:
            self.output_dir_var.set(chosen)

    def _open_output_dir(self) -> None:
        target = self.last_output_dir if (self.last_output_dir and self.last_output_dir.exists()) else Path(self.output_dir_var.get() or DEFAULT_OUTPUT_DIR)
        target.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("无法打开文件夹", f"打开目录失败：{exc}")

    def load_image_file(self, path: Path) -> None:
        """载入 PNG 文件、自动识别服装类型与推荐网格，并立即切块刷新预览。"""
        if not path.exists():
            raise FileNotFoundError(f"文件不存在：{path}")

        self.current_image_path = path
        self.path_var.set(str(path))
        self.mod_name_var.set(path.stem)

        rec = recommend_clothing_config(path)
        self.clothing_type_var.set(rec.clothing_type)
        self.slice_mode_var.set(rec.slice_mode)
        self.mode_combo.current(SLICE_MODE_ORDER.index(rec.slice_mode))
        self.cell_w_var.set(str(rec.cell_width))
        self.cell_h_var.set(str(rec.cell_height))
        self.offset_x_var.set(str(rec.offset_x))
        self.offset_y_var.set(str(rec.offset_y))
        self.shirts_left_half_var.set(bool(rec.shirts_left_half_only))
        self.global_dye_var.set(bool(rec.default_can_be_dyed))
        self.recommend_var.set(f"自动识别：{rec.reason}")

        self._sync_mode_inputs()
        self._sync_cp_export_state()
        self.reslice(show_error_dialog=False)

    def _on_shirts_left_half_toggled(self) -> None:
        if self.current_image_path is not None and self.clothing_type_var.get() == "shirts":
            self.reslice(show_error_dialog=False)

    def _on_auto_hd_scale_toggled(self) -> None:
        if self.current_image_path is not None and self.slice_mode_var.get() == "whole_item":
            self.reslice(show_error_dialog=False)

    def _on_clothing_type_changed(self) -> None:
        ctype = self.clothing_type_var.get()
        preset = CLOTHING_PRESETS[ctype]  # type: ignore[index]
        if self.slice_mode_var.get() == "preset":
            self.cell_w_var.set(str(preset.default_cell_w))
            self.cell_h_var.set(str(preset.default_cell_h))
        self._sync_cp_export_state()
        if self.current_image_path is not None:
            self.reslice(show_error_dialog=False)

    def _on_mode_combo_changed(self, _event: Any = None) -> None:
        idx = self.mode_combo.current()
        if 0 <= idx < len(SLICE_MODE_ORDER):
            mode = SLICE_MODE_ORDER[idx]
            self.slice_mode_var.set(mode)
            if mode == "preset":
                preset = CLOTHING_PRESETS[self.clothing_type_var.get()]  # type: ignore[index]
                self.cell_w_var.set(str(preset.default_cell_w))
                self.cell_h_var.set(str(preset.default_cell_h))
            self._sync_mode_inputs()

    def _sync_mode_inputs(self) -> None:
        mode = self.slice_mode_var.get()
        cell_state = tk.NORMAL if mode == "cell_size" else tk.DISABLED
        grid_state = tk.NORMAL if mode == "grid" else tk.DISABLED
        offset_state = tk.DISABLED if mode == "auto_gap" else tk.NORMAL
        hd_state = tk.NORMAL if mode == "whole_item" else tk.DISABLED
        self.entry_cell_w.configure(state=cell_state)
        self.entry_cell_h.configure(state=cell_state)
        self.entry_cols.configure(state=grid_state)
        self.entry_rows.configure(state=grid_state)
        self.entry_offset_x.configure(state=offset_state)
        self.entry_offset_y.configure(state=offset_state)
        self.chk_auto_hd_scale.configure(state=hd_state)

    def _sync_cp_export_state(self) -> None:
        ctype: ClothingType = self.clothing_type_var.get()  # type: ignore[assignment]
        # 256 宽左半切块开关仅上衣启用
        self.chk_shirts_left_half.configure(state=tk.NORMAL if ctype == "shirts" else tk.DISABLED)
        # CP 帽子不压扁头发勾选框仅选帽子时显示
        if ctype == "hats":
            if not self.chk_hat_show_real_hair.winfo_ismapped():
                self.chk_hat_show_real_hair.pack(side=tk.LEFT)
            self.chk_hat_show_real_hair.configure(state=tk.NORMAL)
        else:
            self.chk_hat_show_real_hair.pack_forget()

        if ctype in CP_SUPPORTED_TYPES:
            self.rb_cp.configure(state=tk.NORMAL)
            self.rb_both.configure(state=tk.NORMAL)
            self.cp_hint_var.set("")
        else:
            self.rb_cp.configure(state=tk.DISABLED)
            self.rb_both.configure(state=tk.DISABLED)
            if self.export_format_var.get() in ("cp", "both"):
                self.export_format_var.set("fs")
            self.cp_hint_var.set("（发型/饰品/裤子仅支持 FS 导出，已自动锁定 FS）")

    def _parse_int(self, raw: str, label: str, min_val: int = 1) -> int:
        try:
            val = int(raw.strip())
        except ValueError as exc:
            raise ValueError(f"「{label}」必须输入整数。") from exc
        if val < min_val:
            raise ValueError(f"「{label}」不能小于 {min_val}。")
        return val

    def reslice(self, show_error_dialog: bool = True) -> None:
        """按当前参数重新切块并刷新第 1 页预览。"""
        if self.current_image_path is None:
            if show_error_dialog:
                messagebox.showinfo("请先载入图片", "请先拖入或选择一张 PNG 合并图。")
            return

        try:
            ctype: ClothingType = self.clothing_type_var.get()  # type: ignore[assignment]
            mode: SliceMode = self.slice_mode_var.get()  # type: ignore[assignment]
            min_px = self._parse_int(self.min_pixels_var.get(), "杂点像素阈值", 1)
            off_x = self._parse_int(self.offset_x_var.get(), "起始偏移 X", 0) if mode != "auto_gap" else 0
            off_y = self._parse_int(self.offset_y_var.get(), "起始偏移 Y", 0) if mode != "auto_gap" else 0

            cw = self._parse_int(self.cell_w_var.get(), "单格宽", 1) if mode == "cell_size" else None
            ch = self._parse_int(self.cell_h_var.get(), "单格高", 1) if mode == "cell_size" else None
            cols = self._parse_int(self.cols_var.get(), "列数", 1) if mode == "grid" else None
            rows = self._parse_int(self.rows_var.get(), "行数", 1) if mode == "grid" else None

            result = slice_clothing_sheet(
                self.current_image_path,
                clothing_type=ctype,
                slice_mode=mode,
                cell_width=cw,
                cell_height=ch,
                cols=cols,
                rows=rows,
                min_pixels=min_px,
                default_can_be_dyed=self.global_dye_var.get(),
                shirts_left_half_only=bool(self.shirts_left_half_var.get()) if ctype == "shirts" else False,
                offset_x=off_x,
                offset_y=off_y,
                auto_hd_scale=bool(self.auto_hd_scale_var.get()),
            )
        except Exception as exc:
            self.status_var.set(f"切块失败：{exc}")
            if show_error_dialog:
                messagebox.showerror("切块参数有误", str(exc))
            return

        self.slice_result = result
        self.slices = result.slices
        self.current_page = 1
        self.cols_var.set(str(max(1, result.cols)))
        self.rows_var.set(str(max(1, result.rows)))
        if mode != "cell_size":
            self.cell_w_var.set(str(result.cell_width))
            self.cell_h_var.set(str(result.cell_height))

        warn_tail = f" | 提示：{'；'.join(result.warnings)}" if result.warnings else ""
        self.status_var.set(
            f"切块完成：{result.source_width}×{result.source_height} -> 有效 {len(self.slices)} 件"
            f"（跳过空格 {result.skipped_empty}，过滤杂点 {result.skipped_noise}）{warn_tail}"
        )
        self._render_current_page()

    # ------------------------------------------------------------------
    # 分页缩略图渲染
    # ------------------------------------------------------------------

    def _total_pages(self) -> int:
        if not self.slices:
            return 0
        return math.ceil(len(self.slices) / PAGE_SIZE)

    def _update_page_info(self) -> None:
        total_items = len(self.slices)
        enabled_items = sum(1 for s in self.slices if s.enabled)
        total_pages = self._total_pages()
        cur = self.current_page if total_pages > 0 else 0
        self.page_info_var.set(f"第 {cur} / {total_pages} 页 · 共 {total_items} 件 · 已勾选 {enabled_items} 件")
        self.btn_prev.configure(state=tk.NORMAL if cur > 1 else tk.DISABLED)
        self.btn_next.configure(state=tk.NORMAL if 0 < cur < total_pages else tk.DISABLED)

    def _render_current_page(self) -> None:
        for child in self.cards_container.winfo_children():
            child.destroy()
        self._thumb_refs.clear()
        self._card_vars.clear()

        self._update_page_info()
        if not self.slices:
            ttk.Label(
                self.cards_container,
                text="暂无可显示的切块（请拖入 PNG 大图或调整切块参数后点击「重新切块」）",
                foreground="#666666",
                padding=24,
            ).grid(row=0, column=0, sticky="w")
            self.canvas.yview_moveto(0.0)
            return

        start = (self.current_page - 1) * PAGE_SIZE
        end = min(len(self.slices), start + PAGE_SIZE)
        page_items = self.slices[start:end]

        for col_i in range(CARDS_PER_ROW):
            self.cards_container.columnconfigure(col_i, weight=1, uniform="card")

        for idx_in_page, item in enumerate(page_items):
            r = idx_in_page // CARDS_PER_ROW
            c = idx_in_page % CARDS_PER_ROW

            card = ttk.Frame(self.cards_container, padding=6, relief=tk.RIDGE, borderwidth=1)
            card.grid(row=r, column=c, padx=5, pady=5, sticky="nsew")

            # 顶部勾选框 + 编号与尺寸
            head = ttk.Frame(card)
            head.pack(fill=tk.X)
            chk_var = tk.BooleanVar(value=item.enabled)
            self._card_vars.append(chk_var)

            def _make_toggle(sl: ClothingSlice, var: tk.BooleanVar):
                def _cb() -> None:
                    sl.enabled = bool(var.get())
                    self._update_page_info()
                return _cb

            scale_suffix = f", S={item.scale:g}" if item.scale is not None else ""
            ttk.Checkbutton(
                head,
                text=f"#{item.index:03d} ({item.width}×{item.height}{scale_suffix})",
                variable=chk_var,
                command=_make_toggle(item, chk_var),
            ).pack(side=tk.LEFT)

            # 中间 NEAREST 像素缩略图
            thumb_img = render_crisp_thumbnail(item.image)
            photo = ImageTk.PhotoImage(thumb_img, master=self.root)
            self._thumb_refs.append(photo)
            img_lbl = tk.Label(card, image=photo, bg="#eeeeee", relief=tk.SOLID, borderwidth=1)
            img_lbl.pack(pady=4)

            # 底部可编辑名称框
            name_var = tk.StringVar(value=item.name)
            self._card_vars.append(name_var)

            def _make_name_tracer(sl: ClothingSlice, var: tk.StringVar):
                def _trace(*_args: Any) -> None:
                    sl.name = var.get()
                return _trace

            name_var.trace_add("write", _make_name_tracer(item, name_var))
            ttk.Entry(card, textvariable=name_var, width=16).pack(fill=tk.X)

        self.canvas.yview_moveto(0.0)

    def _prev_page(self) -> None:
        if self.current_page > 1:
            self.current_page -= 1
            self._render_current_page()

    def _next_page(self) -> None:
        if self.current_page < self._total_pages():
            self.current_page += 1
            self._render_current_page()

    def _select_all(self) -> None:
        for s in self.slices:
            s.enabled = True
        self._render_current_page()

    def _deselect_all(self) -> None:
        for s in self.slices:
            s.enabled = False
        self._render_current_page()

    def _invert_selection(self) -> None:
        for s in self.slices:
            s.enabled = not s.enabled
        self._render_current_page()

    def _on_global_dye_toggled(self) -> None:
        allow_dye = bool(self.global_dye_var.get())
        for s in self.slices:
            s.can_be_dyed = allow_dye
        self.status_var.set(
            "已切换为：允许游戏内调色盘染色（DisableGrayscale=false / CanBeDyed=true）"
            if allow_dye
            else "已切换为：保留原色不染色（DisableGrayscale=true / CanBeDyed=false）"
        )

    def _is_widget_inside_preview(self, widget: Any) -> bool:
        cur = widget
        while cur is not None:
            if cur is self.canvas_holder or cur is self.canvas or cur is self.cards_container:
                return True
            cur = getattr(cur, "master", None)
        return False

    def _bind_preview_mousewheel(self, _event: Any = None) -> None:
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _unbind_preview_mousewheel(self, event: Any = None) -> None:
        # 若鼠标只是从画布移到内部卡片/缩略图/输入框，保持绑定不中断
        if event is not None:
            try:
                under = self.root.winfo_containing(event.x_root, event.y_root)
                if under is not None and self._is_widget_inside_preview(under):
                    return
            except Exception:
                pass
        self.canvas.unbind_all("<MouseWheel>")

    def _on_mousewheel(self, event: Any) -> None:
        if not self.canvas.winfo_exists():
            return
        delta = int(-1 * (event.delta / 120))
        if delta != 0:
            self.canvas.yview_scroll(delta, "units")

    # ------------------------------------------------------------------
    # 导出执行
    # ------------------------------------------------------------------

    def export_packs(self) -> list[Path]:
        """执行实际打包逻辑，返回生成的所有内容包目录列表（便于测试与界面复用）。"""
        enabled = [s for s in self.slices if s.enabled]
        if not enabled:
            raise ValueError("当前没有勾选任何服装/发型，请先载入图片并勾选要导出的条目。")

        ctype: ClothingType = self.clothing_type_var.get()  # type: ignore[assignment]
        fmt = self.export_format_var.get()
        mod_name = self.mod_name_var.get().strip() or "CustomClothing"
        author = self.author_var.get().strip() or "LocalUser"
        output_root = Path(self.output_dir_var.get().strip() or DEFAULT_OUTPUT_DIR)
        output_root.mkdir(parents=True, exist_ok=True)
        src_name = self.current_image_path.name if self.current_image_path else ""

        # 如果需要导出 CP，先做兼容性预检，避免 FS 导了一半才报错
        if fmt in ("cp", "both"):
            ok, reason = check_cp_compatibility(ctype, enabled)
            if not ok:
                raise ValueError(reason)

        created_dirs: list[Path] = []
        if fmt in ("fs", "both"):
            fs_res = write_fs_pack(
                enabled,
                clothing_type=ctype,
                output_root=output_root,
                mod_name=mod_name,
                author=author,
                source_filename=src_name,
            )
            created_dirs.append(fs_res.pack_dir)

        if fmt in ("cp", "both"):
            cp_res = write_cp_clothing_pack(
                enabled,
                clothing_type=ctype,
                output_root=output_root,
                mod_name=mod_name,
                author=author,
                source_filename=src_name,
                hat_show_real_hair=bool(self.hat_show_real_hair_var.get()),
            )
            created_dirs.append(cp_res.pack_dir)

        self.last_output_dir = created_dirs[0].parent if created_dirs else output_root
        return created_dirs

    def _on_export_clicked(self) -> None:
        try:
            created = self.export_packs()
        except Exception as exc:
            self.status_var.set(f"导出拦截：{exc}")
            messagebox.showwarning("无法导出", str(exc))
            return

        dirs_text = "\n".join(f"• {p}" for p in created)
        self.status_var.set(f"导出成功！已生成 {len(created)} 个内容包到 {created[0].parent}")
        messagebox.showinfo(
            "打包完成",
            f"已成功生成 {len(created)} 个内容包（附中文转换报告.txt）：\n\n{dirs_text}\n\n"
            "可直接复制到星露谷 Mods 目录使用！",
        )


def create_root_window() -> tk.Tk:
    """创建支持 tkinterdnd2 拖拽的主窗口（若环境无 tkdnd 则稳妥退回标准 Tk）。"""
    if HAS_TKDND and TkinterDnD is not None:
        try:
            return TkinterDnD.Tk()
        except Exception:
            pass
    return tk.Tk()


def main() -> None:
    enable_faulthandler(CRASH_LOG_PATH)
    root = create_root_window()
    ClothingPackagerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
