"""
模块 1：合并图切块与空格/杂点过滤引擎（src/clothing_slicer.py）

功能：
1. 内置星露谷 / 韩网常用服装合并图标准预设（上衣 / 帽子 / 发型 / 饰品 / 裤子），
   同时支持自定义单格宽×高、自定义行×列、透明缝隙自动切块，以及「整图作为 1 件（高清/异形单品）」；
2. 支持起始偏移 (offset_x, offset_y) 与非透明包围盒自动去留白对齐，解决带透明白边/偏斜合并图切歪；
3. 自动清理全透明像素隐含杂色、过滤空格/杂点，并统计有效像素灰度占比（灰白图自动推荐开启染色）；
4. 支持 256 宽标准上衣表自动识别右半染色区，以及单件高清图（如 32×128 四倍高清上衣）防切碎识别与预警。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Literal

import numpy as np
from PIL import Image

ClothingType = Literal["shirts", "hats", "hairs", "accessories", "pants"]
SliceMode = Literal["preset", "cell_size", "grid", "auto_gap", "whole_item"]

# 有效像素灰度占比达到该阈值时，自动推荐开启游戏内调色盘染色
GRAYSCALE_AUTO_DYE_THRESHOLD = 0.65


@dataclass(frozen=True)
class ClothingPreset:
    clothing_type: ClothingType
    label_zh: str
    fs_folder: str
    default_cell_w: int
    default_cell_h: int
    default_directions: int  # 4=前右左后, 3=前右后(左镜像), 1=单向
    base_frame_w: int        # 原版单方向标准宽
    base_frame_h: int        # 原版单方向标准高
    description: str


CLOTHING_PRESETS: dict[ClothingType, ClothingPreset] = {
    "shirts": ClothingPreset(
        clothing_type="shirts",
        label_zh="上衣 (Shirts)",
        fs_folder="Shirts",
        default_cell_w=8,
        default_cell_h=32,
        default_directions=4,
        base_frame_w=8,
        base_frame_h=8,
        description="标准 8×32（4 方向竖排，每方向 8×8：前/右/左/后）",
    ),
    "hats": ClothingPreset(
        clothing_type="hats",
        label_zh="帽子 (Hats)",
        fs_folder="Hats",
        default_cell_w=20,
        default_cell_h=80,
        default_directions=4,
        base_frame_w=20,
        base_frame_h=20,
        description="标准 20×80（4 方向竖排，每方向 20×20：前/右/左/后）",
    ),
    "hairs": ClothingPreset(
        clothing_type="hairs",
        label_zh="发型 (Hairs)",
        fs_folder="Hairs",
        default_cell_w=16,
        default_cell_h=96,
        default_directions=3,
        base_frame_w=16,
        base_frame_h=32,
        description="标准 16×96（3 方向竖排，每方向 16×32：前/右/后，左向自动镜像）",
    ),
    "accessories": ClothingPreset(
        clothing_type="accessories",
        label_zh="饰品 (Accessories)",
        fs_folder="Accessories",
        default_cell_w=16,
        default_cell_h=16,
        default_directions=1,
        base_frame_w=16,
        base_frame_h=16,
        description="默认 16×16（也支持自定义单格宽高、自动找缝隙或整图单件）",
    ),
    "pants": ClothingPreset(
        clothing_type="pants",
        label_zh="裤子/裙子 (Pants)",
        fs_folder="Pants",
        default_cell_w=16,
        default_cell_h=32,
        default_directions=1,
        base_frame_w=16,
        base_frame_h=32,
        description="默认 16×32（也支持自定义单格宽高、自动找缝隙或整图单件）",
    ),
}

CLOTHING_TYPE_ORDER: tuple[ClothingType, ...] = (
    "shirts",
    "hats",
    "hairs",
    "accessories",
    "pants",
)

# 文件名关键词匹配表（覆盖英文、韩文、中文常见命名）
_FILENAME_KEYWORDS: dict[ClothingType, tuple[str, ...]] = {
    "shirts": (
        "shirt", "shirts", "top", "tops", "blouse", "coat", "jacket", "sweater", "cardigan",
        "hoodie", "vest", "dress", "onepiece", "상의", "셔츠", "블라우스", "원피스", "옷", "티셔츠",
        "上衣", "衬衫", "衬衣", "衣服", "外套", "毛衣", "卫衣", "连衣裙",
    ),
    "hats": (
        "hat", "hats", "cap", "caps", "bonnet", "beanie", "beret", "crown", "tiara", "headband",
        "hairpin", "ribbon", "bow", "모자", "리본", "머리띠", "화관", "베레모",
        "帽子", "帽", "头饰", "发饰", "发箍", "蝴蝶结", "王冠", "发卡",
    ),
    "hairs": (
        "hair", "hairs", "hairstyle", "hairstyles", "wig", "bangs", "헤어", "머리", "가발",
        "发型", "头发", "假发", "刘海",
    ),
    "pants": (
        "pants", "pant", "skirt", "skirts", "shorts", "trousers", "leggings", "bottom", "bottoms",
        "바지", "치마", "스커트", "하의", "裤子", "裤", "短裤", "长裤", "裙子", "半身裙", "下装",
    ),
    "accessories": (
        "accessory", "accessories", "acc", "glasses", "scarf", "wings", "wing", "cape", "cloak",
        "tail", "ears", "earring", "necklace", "bag", "backpack", "mask", "blush", "makeup",
        "악세", "액세", "안경", "목도리", "날개", "망토", "꼬리", "귀", "가방",
        "饰品", "配饰", "眼镜", "围巾", "翅膀", "披风", "尾巴", "耳朵", "包包", "腮红",
    ),
}


@dataclass
class ClothingSlice:
    """切出的一件有效服装/发型条目。"""

    index: int
    row: int
    col: int
    x: int
    y: int
    width: int
    height: int
    image: Image.Image
    opaque_pixels: int
    name: str
    can_be_dyed: bool = False
    enabled: bool = True
    scale: float | None = None  # None 表示使用 FS 默认 4.0；高清单品如 4 倍高清设为 1.0


@dataclass
class SliceResult:
    """一次切块操作的完整结果汇总。"""

    source_path: Path | None
    source_width: int
    source_height: int
    clothing_type: ClothingType
    slice_mode: SliceMode
    cell_width: int
    cell_height: int
    cols: int
    rows: int
    slices: list[ClothingSlice] = field(default_factory=list)
    skipped_empty: int = 0
    skipped_noise: int = 0
    warnings: list[str] = field(default_factory=list)
    offset_x: int = 0
    offset_y: int = 0
    edge_touching_count: int = 0
    grayscale_ratio: float = 0.0


@dataclass(frozen=True)
class ClothingRecommendation:
    """根据文件名与图片尺寸/内容特征推断的推荐配置。"""

    clothing_type: ClothingType
    slice_mode: SliceMode
    cell_width: int
    cell_height: int
    reason: str
    shirts_left_half_only: bool = False
    offset_x: int = 0
    offset_y: int = 0
    default_can_be_dyed: bool = False
    grayscale_ratio: float = 0.0
    recommended_scale: float | None = None


def get_preset(clothing_type: str) -> ClothingPreset:
    key = clothing_type.strip().lower()
    if key not in CLOTHING_PRESETS:
        raise ValueError(f"不支持的服装类型: {clothing_type!r}，可选: {', '.join(CLOTHING_TYPE_ORDER)}")
    return CLOTHING_PRESETS[key]  # type: ignore[index]


def clean_transparent_rgb(img: Image.Image) -> Image.Image:
    """
    将图像转为 RGBA，并把完全透明像素 (alpha == 0) 的 RGB 通道清零，
    消除画图软件残留的透明区隐含杂色。
    """
    rgba = img.convert("RGBA")
    arr = np.array(rgba, copy=True)
    zero_alpha = arr[:, :, 3] == 0
    if np.any(zero_alpha):
        arr[zero_alpha, 0] = 0
        arr[zero_alpha, 1] = 0
        arr[zero_alpha, 2] = 0
    return Image.fromarray(arr, mode="RGBA")


def count_opaque_pixels(img: Image.Image, alpha_threshold: int = 0) -> int:
    """统计图像中 alpha > alpha_threshold 的非透明像素数。"""
    rgba = img.convert("RGBA")
    arr = np.asarray(rgba)
    return int(np.count_nonzero(arr[:, :, 3] > alpha_threshold))


def compute_grayscale_ratio(
    image_or_path: str | Path | Image.Image,
    channel_tolerance: int = 18,
) -> float:
    """
    计算图像所有有效非透明像素中，灰度像素（RGB 最大通道与最小通道差 <= channel_tolerance）的占比 (0.0~1.0)。
    """
    if isinstance(image_or_path, (str, Path)):
        p = Path(image_or_path)
        if not p.exists():
            return 0.0
        with Image.open(p) as raw_im:
            rgba = raw_im.convert("RGBA")
    elif isinstance(image_or_path, Image.Image):
        rgba = image_or_path.convert("RGBA")
    else:
        return 0.0

    arr = np.asarray(rgba)
    mask = arr[:, :, 3] > 0
    total = int(np.count_nonzero(mask))
    if total == 0:
        return 0.0
    rgb = arr[:, :, :3][mask]
    spread = rgb.max(axis=1).astype(np.int16) - rgb.min(axis=1).astype(np.int16)
    gray_cnt = int(np.count_nonzero(spread <= channel_tolerance))
    return float(gray_cnt) / total


def compute_hd_scale(clothing_type: ClothingType, img_w: int, img_h: int) -> float | None:
    """
    根据 Fashion Sense 官方 Scale 规范（默认 4.0，2 倍高清为 2.0，4 倍高清为 1.0），
    推断整图作为单件时的合理 Scale 值；若为标准 1 倍尺寸或非整数倍高清则返回 None（保持默认 4.0）。
    """
    preset = get_preset(clothing_type)
    # 推算单方向帧宽高（与 fs_writer._build_direction_layout 保持一致）
    if clothing_type in ("shirts", "hats"):
        frame_h = img_h // 4 if (img_h >= preset.base_frame_h * 4 and img_h % 4 == 0) else img_h
    elif clothing_type == "hairs":
        if img_h % 3 == 0 and img_h >= preset.base_frame_h * 3 and (img_h == 96 or img_h % 4 != 0 or img_h in (192, 384)):
            frame_h = img_h // 3
        elif img_h % 4 == 0 and img_h >= preset.base_frame_h * 4:
            frame_h = img_h // 4
        else:
            frame_h = img_h
    else:
        if img_h >= preset.base_frame_h * 4 and img_h % 4 == 0:
            frame_h = img_h // 4
        elif img_h >= preset.base_frame_h * 3 and img_h % 3 == 0:
            frame_h = img_h // 3
        else:
            frame_h = img_h

    frame_w = img_w
    bw, bh = preset.base_frame_w, preset.base_frame_h
    if frame_w >= bw * 2 and frame_h >= bh * 2 and frame_w % bw == 0 and frame_h % bh == 0:
        kw = frame_w // bw
        kh = frame_h // bh
        if kw == kh and kw in (2, 4):
            return round(4.0 / kw, 4)
    return None


def _sanitize_name_prefix(raw: str, fallback: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", raw).strip(" ._")
    return cleaned or fallback


def _match_filename_type(name: str) -> tuple[ClothingType | None, str]:
    lower = name.lower()
    for ctype, keywords in _FILENAME_KEYWORDS.items():
        for kw in keywords:
            if kw.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", lower):
                    return ctype, kw
            else:
                if kw in lower:
                    return ctype, kw
    for ctype, keywords in _FILENAME_KEYWORDS.items():
        for kw in keywords:
            if kw.isascii() and len(kw) >= 4 and kw in lower:
                return ctype, kw
    return None, ""


def detect_shirts_right_half_dye_mask(
    image_or_path: str | Path | Image.Image,
) -> tuple[bool, str]:
    """
    检测 256px 宽的上衣表右半区 (x=128..255) 是否为原版/CP 风格的染色遮罩：
    - 若右半区非空，且非透明像素主要为灰度（RGB 通道差 <= 18 占比 >= 70%）
      或与左半区轮廓高度重合（重合率 >= 55%），则返回 (True, 中文说明)。
    """
    if isinstance(image_or_path, (str, Path)):
        p = Path(image_or_path)
        if not p.exists():
            return False, ""
        with Image.open(p) as raw_im:
            rgba = raw_im.convert("RGBA")
    elif isinstance(image_or_path, Image.Image):
        rgba = image_or_path.convert("RGBA")
    else:
        return False, ""

    w, h = rgba.size
    if w != 256 or h < 32:
        return False, ""

    arr = np.asarray(rgba)
    left_alpha = arr[:, :128, 3] > 0
    right_rgb = arr[:, 128:256, :3]
    right_alpha = arr[:, 128:256, 3] > 0

    right_opaque = int(np.count_nonzero(right_alpha))
    if right_opaque == 0:
        return False, ""

    r_pixels = right_rgb[right_alpha]
    channel_spread = r_pixels.max(axis=1).astype(np.int16) - r_pixels.min(axis=1).astype(np.int16)
    gray_ratio = float(np.count_nonzero(channel_spread <= 18)) / right_opaque

    overlap = int(np.count_nonzero(left_alpha & right_alpha))
    overlap_ratio = float(overlap) / right_opaque

    if gray_ratio >= 0.70 or overlap_ratio >= 0.55:
        reasons: list[str] = []
        if gray_ratio >= 0.70:
            reasons.append(f"灰度占比 {gray_ratio * 100:.0f}%")
        if overlap_ratio >= 0.55:
            reasons.append(f"与左半轮廓重合 {overlap_ratio * 100:.0f}%")
        return (
            True,
            f"检测到 256 宽上衣表右半区疑似染色遮罩（{'，'.join(reasons)}），已自动勾选「仅切左半 128px」",
        )
    return False, ""


def _measure_grid_cut_continuity(
    alpha: np.ndarray,
    cell_w: int,
    cell_h: int,
) -> tuple[float, float]:
    """
    评估按 (cell_w, cell_h) 网格切分时的切碎风险指标：
    返回 (edge_touching_ratio, internal_col_seam_continuity)。
    - edge_touching_ratio: 非空切块中贴边（至少触碰 2 条边且边缘非透明像素较多）的格子比例；
    - internal_col_seam_continuity: 各列分隔线 x=cell_w, 2*cell_w... 两侧同时不透明的行占所有有内容行的平均比例。
    """
    h, w = alpha.shape
    cols = w // cell_w
    rows = h // cell_h
    if cols <= 1 or rows <= 0:
        return 0.0, 0.0

    non_empty = 0
    touching = 0
    for r in range(rows):
        for c in range(cols):
            sub = alpha[r * cell_h : (r + 1) * cell_h, c * cell_w : (c + 1) * cell_w] > 0
            if not np.any(sub):
                continue
            non_empty += 1
            sides_hit = (
                int(np.any(sub[:, 0]))
                + int(np.any(sub[:, -1]))
                + int(np.any(sub[0, :]))
                + int(np.any(sub[-1, :]))
            )
            edge_px = (
                int(np.count_nonzero(sub[:, 0]))
                + int(np.count_nonzero(sub[:, -1]))
                + int(np.count_nonzero(sub[0, :]))
                + int(np.count_nonzero(sub[-1, :]))
            )
            if sides_hit >= 2 and edge_px >= max(6, (cell_w + cell_h) // 4):
                touching += 1

    edge_ratio = float(touching) / non_empty if non_empty > 0 else 0.0

    content_rows = int(np.count_nonzero((alpha > 0).any(axis=1)))
    if content_rows == 0:
        return edge_ratio, 0.0

    seam_ratios: list[float] = []
    for c in range(1, cols):
        x = c * cell_w
        both = int(np.count_nonzero((alpha[:, x - 1] > 0) & (alpha[:, x] > 0)))
        seam_ratios.append(float(both) / content_rows)
    avg_seam = sum(seam_ratios) / len(seam_ratios) if seam_ratios else 0.0
    return edge_ratio, avg_seam


def _detect_hd_whole_item(
    rgba: Image.Image,
    preferred_type: ClothingType | None = None,
) -> tuple[ClothingType, float, str] | None:
    """
    识别是否为“单件高清服装图”（例如 32×128 四倍高清上衣、16×64 两倍高清上衣、
    40×160/80×320 高清帽子、32×192/64×384 高清发型），避免被标准小网格切碎。
    """
    w, h = rgba.size
    arr = np.asarray(rgba)
    alpha = arr[:, :, 3]

    candidates: list[tuple[ClothingType, int, int, int, float]] = [
        # (类型, 标准小格宽, 标准小格高, 高清倍数, FS Scale)
        ("shirts", 8, 32, 4, 1.0),    # 32×128
        ("shirts", 8, 32, 2, 2.0),    # 16×64
        ("hats", 20, 80, 4, 1.0),     # 80×320
        ("hats", 20, 80, 2, 2.0),     # 40×160
        ("hairs", 16, 96, 4, 1.0),    # 64×384
        ("hairs", 16, 96, 2, 2.0),    # 32×192
    ]

    for ctype, std_w, std_h, mult, scale in candidates:
        if preferred_type is not None and preferred_type != ctype:
            continue
        if w != std_w * mult or h != std_h * mult:
            continue

        # 检验：若按标准小格切，格子大面积贴边且列分隔线贯穿连续图案，则为单件高清图
        edge_ratio, seam_cont = _measure_grid_cut_continuity(alpha, std_w, std_h)
        # 检查横向是否连通（整体跨越多个小列）且跨缝连续度高
        if edge_ratio >= 0.75 and seam_cont >= 0.55:
            preset = CLOTHING_PRESETS[ctype]
            return (
                ctype,
                scale,
                f"尺寸 {w}×{h} 匹配 {mult} 倍高清单件{preset.label_zh}，且按 {std_w}×{std_h} 切分时"
                f"贴边率 {edge_ratio * 100:.0f}% / 跨缝连续度 {seam_cont * 100:.0f}%，"
                f"判定为单件高清图，推荐「整图作为 1 件」(FS Scale={scale})",
            )
    return None


def recommend_clothing_config(
    source_path: str | Path | None = None,
    img_size: tuple[int, int] | None = None,
    image: Image.Image | None = None,
) -> ClothingRecommendation:
    """
    结合文件名关键词 + 原图尺寸/非透明包围盒 + 灰度占比 + 高清贴边特征，
    自动推荐最匹配的服装类型、切块模式、起始偏移 X/Y、染色开关及高清 Scale。
    """
    w = h = 0
    rgba: Image.Image | None = None
    path_obj: Path | None = Path(source_path) if source_path is not None else None

    if image is not None:
        rgba = clean_transparent_rgb(image)
        w, h = rgba.size
    elif path_obj is not None and path_obj.exists():
        with Image.open(path_obj) as raw_im:
            rgba = clean_transparent_rgb(raw_im)
            w, h = rgba.size
    elif img_size is not None:
        w, h = int(img_size[0]), int(img_size[1])

    gray_ratio = compute_grayscale_ratio(rgba) if rgba is not None else 0.0
    auto_dye = gray_ratio >= GRAYSCALE_AUTO_DYE_THRESHOLD

    bbox: tuple[int, int, int, int] | None = rgba.getbbox() if rgba is not None else None

    def _finalize(
        ctype: ClothingType,
        mode: SliceMode,
        cw: int,
        ch: int,
        reason: str,
        *,
        offset_x: int = 0,
        offset_y: int = 0,
        rec_scale: float | None = None,
    ) -> ClothingRecommendation:
        left_only = False
        notes = [reason]
        if ctype == "shirts" and mode != "whole_item" and w == 256 and rgba is not None:
            detected, dye_note = detect_shirts_right_half_dye_mask(rgba)
            if detected:
                left_only = True
                notes.append(dye_note)
        if auto_dye:
            notes.append(
                f"检测到灰白图（灰度占比 {gray_ratio * 100:.0f}%），已自动开启游戏内调色盘染色；如需保留原白灰色请取消勾选"
            )
        return ClothingRecommendation(
            clothing_type=ctype,
            slice_mode=mode,
            cell_width=cw,
            cell_height=ch,
            reason="；".join(notes),
            shirts_left_half_only=left_only,
            offset_x=offset_x,
            offset_y=offset_y,
            default_can_be_dyed=auto_dye,
            grayscale_ratio=gray_ratio,
            recommended_scale=rec_scale,
        )

    stem = path_obj.stem if path_obj is not None else ""
    kw_type, matched_kw = _match_filename_type(stem) if stem else (None, "")

    # 0. 若可读取像素内容，优先检测是否为单件高清图（如 32×128 四倍高清上衣）
    if rgba is not None:
        hd_hit = _detect_hd_whole_item(rgba, preferred_type=kw_type)
        if hd_hit is not None:
            hd_type, hd_scale, hd_reason = hd_hit
            return _finalize(
                hd_type,
                "whole_item",
                w,
                h,
                hd_reason,
                rec_scale=hd_scale,
            )

    # 1. 文件名已命中明确关键词，再结合图片尺寸与包围盒确定网格与偏移
    if kw_type is not None:
        preset = CLOTHING_PRESETS[kw_type]
        cell_w, cell_h = preset.default_cell_w, preset.default_cell_h
        mode: SliceMode = "preset"
        extra = ""
        off_x = off_y = 0

        if kw_type == "hairs" and w > 0 and h > 0:
            if w % 16 == 0 and h % 96 == 0:
                cell_w, cell_h = 16, 96
            elif bbox is not None:
                min_x, min_y, max_x, max_y = bbox
                bw, bh = max_x - min_x, max_y - min_y
                avail_w, avail_h = w - min_x, h - min_y
                # 检测带透明留白/偏移的标准 16×96 发型表（如 93×293，内容起点 (6,5)，宽 80=5×16，可用高 288=3×96）
                if (min_x > 0 or min_y > 0) and bw >= 16 and bw % 16 == 0 and avail_h >= 96 and (
                    avail_h % 96 == 0 or (bh <= ((bh + 95) // 96) * 96 and avail_h >= ((bh + 95) // 96) * 96)
                ):
                    off_x, off_y = min_x, min_y
                    cell_w, cell_h = 16, 96
                    extra = f"（检测到透明留白，自动去边对齐起始偏移 X={off_x}, Y={off_y}，有效区域 {bw}×{avail_h}）"
                elif h % 128 == 0 and w % 16 == 0:
                    cell_w, cell_h = 16, 128
                    mode = "cell_size"
                    extra = "（检测到 16×128 四方向发型表）"
                elif h % 32 == 0 and w % 16 == 0:
                    cell_w, cell_h = 16, 32
                    mode = "cell_size"
                    extra = "（检测到 16×32 单排发型表）"
            elif h % 128 == 0 and w % 16 == 0:
                cell_w, cell_h = 16, 128
                mode = "cell_size"
                extra = "（检测到 16×128 四方向发型表）"
            elif h % 32 == 0 and w % 16 == 0:
                cell_w, cell_h = 16, 32
                mode = "cell_size"
                extra = "（检测到 16×32 单排发型表）"
        elif kw_type == "shirts" and w > 0 and h > 0:
            if w % 8 == 0 and h % 32 == 0:
                cell_w, cell_h = 8, 32
            elif bbox is not None:
                min_x, min_y, max_x, max_y = bbox
                bw, bh = max_x - min_x, max_y - min_y
                if bw >= 8 and bw % 8 == 0 and bh >= 32 and bh % 32 == 0:
                    off_x, off_y = min_x, min_y
                    cell_w, cell_h = 8, 32
                    extra = f"（去透明留白后有效区 {bw}×{bh}，起始偏移 X={off_x}, Y={off_y}）"
                elif w % 16 == 0 and h % 32 == 0:
                    cell_w, cell_h = 16, 32
                    mode = "cell_size"
                    extra = "（检测到 16×32 宽版上衣表）"
            elif w % 16 == 0 and h % 32 == 0:
                cell_w, cell_h = 16, 32
                mode = "cell_size"
                extra = "（检测到 16×32 宽版上衣表）"
        elif kw_type == "hats" and w > 0 and h > 0:
            if w % 20 == 0 and h % 80 == 0:
                cell_w, cell_h = 20, 80
            elif bbox is not None:
                min_x, min_y, max_x, max_y = bbox
                bw, bh = max_x - min_x, max_y - min_y
                if bw >= 20 and bw % 20 == 0 and bh >= 80 and bh % 80 == 0:
                    off_x, off_y = min_x, min_y
                    cell_w, cell_h = 20, 80
                    extra = f"（去透明留白后有效区 {bw}×{bh}，起始偏移 X={off_x}, Y={off_y}）"
                elif w % 20 == 0 and h % 20 == 0:
                    cell_w, cell_h = 20, 20
                    mode = "cell_size"
                    extra = "（检测到 20×20 单格帽子表）"
            elif w % 20 == 0 and h % 20 == 0:
                cell_w, cell_h = 20, 20
                mode = "cell_size"
                extra = "（检测到 20×20 单格帽子表）"

        return _finalize(
            kw_type,
            mode,
            cell_w,
            cell_h,
            f"按文件名关键词「{matched_kw}」识别为{preset.label_zh}{extra}",
            offset_x=off_x,
            offset_y=off_y,
        )

    # 2. 文件名无关键词，优先按原图完整尺寸匹配标准网格
    if w > 0 and h > 0:
        if w % 20 == 0 and h % 80 == 0 and (w == 240 or w % 16 != 0 or h % 96 != 0):
            return _finalize(
                "hats",
                "preset",
                20,
                80,
                f"尺寸 {w}×{h} 符合星露谷标准帽子表（20×80 倍数，{w // 20} 列 × {h // 80} 行）",
            )
        if w % 16 == 0 and h % 96 == 0 and h >= 96:
            if w == 128 and h in (96, 192, 288, 384, 480, 576, 672, 768, 864, 960, 1056, 1152, 1248, 1344):
                return _finalize(
                    "hairs",
                    "preset",
                    16,
                    96,
                    f"尺寸 {w}×{h} 符合星露谷标准发型表（16×96 倍数，{w // 16} 列 × {h // 96} 行）",
                )
        if w % 8 == 0 and h % 32 == 0:
            return _finalize(
                "shirts",
                "preset",
                8,
                32,
                f"尺寸 {w}×{h} 符合星露谷标准上衣表（8×32 倍数，{w // 8} 列 × {h // 32} 行）",
            )

        # 2.5 原图尺寸无法匹配标准预设时，去除外围透明留白后按有效内容包围盒再识别
        if bbox is not None:
            min_x, min_y, max_x, max_y = bbox
            bw, bh = max_x - min_x, max_y - min_y
            avail_h = h - min_y
            if bw > 0 and bh > 0 and (bw < w or bh < h):
                # 帽子有效区（20×80 倍数）
                if bw % 20 == 0 and bh % 80 == 0 and (bw == 240 or bw % 16 != 0 or bh % 96 != 0):
                    return _finalize(
                        "hats",
                        "preset",
                        20,
                        80,
                        f"去除外围透明留白后有效区 {bw}×{bh}（起始偏移 X={min_x}, Y={min_y}），符合标准帽子表（20×80）",
                        offset_x=min_x,
                        offset_y=min_y,
                    )
                # 发型有效区（宽 16 倍数，高 96 倍数）
                if bw % 16 == 0 and (bh % 96 == 0 or (avail_h >= 96 and avail_h % 96 == 0 and bh >= avail_h - 16)) and (
                    bh >= 96 or avail_h >= 96
                ):
                    if bw == 128 or (bh >= 96 and bh % 32 != 0):
                        return _finalize(
                            "hairs",
                            "preset",
                            16,
                            96,
                            f"去除外围透明留白后有效区 {bw}×{bh}（起始偏移 X={min_x}, Y={min_y}），符合标准发型表（16×96）",
                            offset_x=min_x,
                            offset_y=min_y,
                        )
                # 上衣有效区（例如原图 170×143 带透明留白，有效内容 0..128 × 0..128 完美匹配 8×32 上衣表）
                if bw >= 8 and bw % 8 == 0 and bh >= 32 and bh % 32 == 0:
                    return _finalize(
                        "shirts",
                        "preset",
                        8,
                        32,
                        f"原图 {w}×{h} 含透明留白，有效区 {bw}×{bh}（起始偏移 X={min_x}, Y={min_y}）符合标准上衣表（8×32，{bw // 8} 列 × {bh // 32} 行）",
                        offset_x=min_x,
                        offset_y=min_y,
                    )

        # 16×16 网格更偏饰品
        if w % 16 == 0 and h % 16 == 0:
            return _finalize(
                "accessories",
                "preset",
                16,
                16,
                f"尺寸 {w}×{h} 为 16×16 倍数，推荐按饰品网格切块",
            )

    # 3. 兜底：不规则合并图，推荐饰品 + 透明缝隙自动切块
    return _finalize(
        "accessories",
        "auto_gap",
        16,
        16,
        f"尺寸 {w}×{h} 非标准网格，建议先尝试「自动找缝隙」、「整图作为 1 件」或手动指定单格宽高",
    )


def _find_1d_spans(has_content: np.ndarray) -> list[tuple[int, int]]:
    """找出布尔一维数组中连续 True 的区间列表 [(start, end_exclusive), ...]。"""
    spans: list[tuple[int, int]] = []
    n = int(len(has_content))
    i = 0
    while i < n:
        if has_content[i]:
            start = i
            while i < n and has_content[i]:
                i += 1
            spans.append((start, i))
        else:
            i += 1
    return spans


def _detect_auto_gap_boxes(alpha: np.ndarray, min_pixels: int) -> tuple[list[tuple[int, int, int, int]], int]:
    """
    基于透明缝隙自动查找每个独立区域外接框 [(x0, y0, x1, y1), ...]。
    返回 (有效区域框列表, 被过滤的杂点区域数)。
    """
    h, w = alpha.shape
    mask = alpha > 0
    if not np.any(mask):
        return [], 0

    row_spans = _find_1d_spans(mask.any(axis=1))
    proj_boxes: list[tuple[int, int, int, int]] = []
    skipped_noise = 0

    for y0, y1 in row_spans:
        band = mask[y0:y1, :]
        col_spans = _find_1d_spans(band.any(axis=0))
        for x0, x1 in col_spans:
            sub = mask[y0:y1, x0:x1]
            cnt = int(np.count_nonzero(sub))
            if cnt < min_pixels:
                skipped_noise += 1
                continue
            ys = np.nonzero(sub.any(axis=1))[0]
            xs = np.nonzero(sub.any(axis=0))[0]
            ty0 = y0 + int(ys[0])
            ty1 = y0 + int(ys[-1]) + 1
            tx0 = x0 + int(xs[0])
            tx1 = x0 + int(xs[-1]) + 1
            proj_boxes.append((tx0, ty0, tx1, ty1))

    if len(proj_boxes) > 1:
        return proj_boxes, skipped_noise

    visited = np.zeros((h, w), dtype=bool)
    comp_boxes: list[tuple[int, int, int, int]] = []
    comp_noise = 0

    ys_all, xs_all = np.nonzero(mask)
    for start_y, start_x in zip(ys_all.tolist(), xs_all.tolist()):
        if visited[start_y, start_x]:
            continue
        queue: deque[tuple[int, int]] = deque([(start_y, start_x)])
        visited[start_y, start_x] = True
        min_x = max_x = start_x
        min_y = max_y = start_y
        count = 0

        while queue:
            cy, cx = queue.popleft()
            count += 1
            if cx < min_x:
                min_x = cx
            if cx > max_x:
                max_x = cx
            if cy < min_y:
                min_y = cy
            if cy > max_y:
                max_y = cy

            y_lo = max(0, cy - 1)
            y_hi = min(h - 1, cy + 1)
            x_lo = max(0, cx - 1)
            x_hi = min(w - 1, cx + 1)
            for ny in range(y_lo, y_hi + 1):
                for nx in range(x_lo, x_hi + 1):
                    if mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))

        if count < min_pixels:
            comp_noise += 1
        else:
            comp_boxes.append((min_x, min_y, max_x + 1, max_y + 1))

    if len(comp_boxes) > len(proj_boxes):
        comp_boxes.sort(key=lambda b: (b[1], b[0]))
        return comp_boxes, comp_noise

    return proj_boxes, skipped_noise


def _count_edge_touching_slices(slices: list[ClothingSlice]) -> int:
    """统计切出结果中贴边（至少触碰 2 条边且边缘非透明像素较多）的切块数量。"""
    touching = 0
    for s in slices:
        a = np.asarray(s.image)[:, :, 3] > 0
        if a.shape[0] == 0 or a.shape[1] == 0:
            continue
        sides_hit = (
            int(np.any(a[:, 0]))
            + int(np.any(a[:, -1]))
            + int(np.any(a[0, :]))
            + int(np.any(a[-1, :]))
        )
        edge_px = (
            int(np.count_nonzero(a[:, 0]))
            + int(np.count_nonzero(a[:, -1]))
            + int(np.count_nonzero(a[0, :]))
            + int(np.count_nonzero(a[-1, :]))
        )
        if sides_hit >= 2 and edge_px >= max(6, (s.width + s.height) // 4):
            touching += 1
    return touching


def slice_clothing_sheet(
    image_or_path: str | Path | Image.Image,
    *,
    clothing_type: ClothingType = "shirts",
    slice_mode: SliceMode = "preset",
    cell_width: int | None = None,
    cell_height: int | None = None,
    cols: int | None = None,
    rows: int | None = None,
    min_pixels: int = 4,
    name_prefix: str | None = None,
    default_can_be_dyed: bool = False,
    shirts_left_half_only: bool = False,
    offset_x: int = 0,
    offset_y: int = 0,
    auto_hd_scale: bool = True,
) -> SliceResult:
    """
    核心切块函数：输入 PNG 路径或 PIL.Image，返回切出的所有有效 ClothingSlice 与统计信息。
    - 支持 offset_x / offset_y 起始偏移，并自动忽略右侧/底部纯透明余边；
    - 支持 clothing_type == "shirts" & 256 宽时跳过右半 128px 染色遮罩；
    - 支持 slice_mode == "whole_item" 将整图作为 1 件高清/异形单品导出并自动推算 FS Scale。
    """
    preset = get_preset(clothing_type)
    min_pixels = max(1, int(min_pixels))
    offset_x = int(offset_x)
    offset_y = int(offset_y)
    if offset_x < 0 or offset_y < 0:
        raise ValueError("起始偏移 X 和 Y 不能为负数。")

    source_path: Path | None = None
    if isinstance(image_or_path, (str, Path)):
        source_path = Path(image_or_path)
        if not source_path.exists():
            raise FileNotFoundError(f"找不到图片文件：{source_path}")
        with Image.open(source_path) as raw_im:
            cleaned_orig = clean_transparent_rgb(raw_im)
    elif isinstance(image_or_path, Image.Image):
        cleaned_orig = clean_transparent_rgb(image_or_path)
    else:
        raise TypeError("image_or_path 必须是图片路径或 PIL.Image 对象")

    orig_w, orig_h = cleaned_orig.size
    if offset_x >= orig_w or offset_y >= orig_h:
        raise ValueError(
            f"起始偏移 ({offset_x}, {offset_y}) 超出原图尺寸 ({orig_w}×{orig_h})。"
        )

    gray_ratio = compute_grayscale_ratio(cleaned_orig)
    warnings: list[str] = []

    work_right = orig_w
    if clothing_type == "shirts" and shirts_left_half_only and orig_w == 256 and slice_mode != "whole_item":
        work_right = 128
        warnings.append("已开启「仅切左半 128px」，自动跳过右半 128px 染色遮罩区。")

    if offset_x >= work_right:
        raise ValueError(f"起始偏移 X ({offset_x}) 超出当前有效切块宽度 ({work_right})。")

    cleaned = cleaned_orig.crop((offset_x, offset_y, work_right, orig_h))
    img_w, img_h = cleaned.size
    prefix_raw = name_prefix or (source_path.stem if source_path else preset.fs_folder)
    prefix = _sanitize_name_prefix(prefix_raw, preset.fs_folder)

    arr = np.asarray(cleaned)
    alpha = arr[:, :, 3]

    # 模式 0：整图作为 1 件（高清 / 异形单品）
    if slice_mode == "whole_item":
        opaque = int(np.count_nonzero(alpha > 0))
        slices: list[ClothingSlice] = []
        if opaque >= min_pixels:
            hd_scale = compute_hd_scale(clothing_type, img_w, img_h) if auto_hd_scale else None
            slices.append(
                ClothingSlice(
                    index=1,
                    row=0,
                    col=0,
                    x=offset_x,
                    y=offset_y,
                    width=img_w,
                    height=img_h,
                    image=cleaned,
                    opaque_pixels=opaque,
                    name=prefix,
                    can_be_dyed=default_can_be_dyed,
                    enabled=True,
                    scale=hd_scale,
                )
            )
            if hd_scale is not None:
                warnings.append(f"整图高清单品已自动匹配 Fashion Sense Scale={hd_scale}。")
        else:
            warnings.append("整张图片未检测到有效内容（全是透明或低于杂点像素阈值）。")
        return SliceResult(
            source_path=source_path,
            source_width=orig_w,
            source_height=orig_h,
            clothing_type=clothing_type,
            slice_mode="whole_item",
            cell_width=img_w,
            cell_height=img_h,
            cols=1 if slices else 0,
            rows=1 if slices else 0,
            slices=slices,
            skipped_empty=0 if slices else 1,
            skipped_noise=0,
            warnings=warnings,
            offset_x=offset_x,
            offset_y=offset_y,
            edge_touching_count=0,
            grayscale_ratio=gray_ratio,
        )

    # 模式 A：透明缝隙自动切块
    if slice_mode == "auto_gap":
        boxes, skipped_noise = _detect_auto_gap_boxes(alpha, min_pixels=min_pixels)
        slices = []
        for idx, (x0, y0, x1, y1) in enumerate(boxes, start=1):
            crop = cleaned.crop((x0, y0, x1, y1))
            opaque = int(np.count_nonzero(alpha[y0:y1, x0:x1] > 0))
            slices.append(
                ClothingSlice(
                    index=idx,
                    row=0,
                    col=idx - 1,
                    x=offset_x + x0,
                    y=offset_y + y0,
                    width=x1 - x0,
                    height=y1 - y0,
                    image=crop,
                    opaque_pixels=opaque,
                    name=f"{prefix}_{idx:03d}",
                    can_be_dyed=default_can_be_dyed,
                    enabled=True,
                )
            )
        avg_w = slices[0].width if slices else preset.default_cell_w
        avg_h = slices[0].height if slices else preset.default_cell_h
        if not slices:
            warnings.append("整张图片未检测到有效内容（全是透明或低于杂点像素阈值）。")
        return SliceResult(
            source_path=source_path,
            source_width=orig_w,
            source_height=orig_h,
            clothing_type=clothing_type,
            slice_mode="auto_gap",
            cell_width=avg_w,
            cell_height=avg_h,
            cols=len(slices),
            rows=1 if slices else 0,
            slices=slices,
            skipped_empty=0,
            skipped_noise=skipped_noise,
            warnings=warnings,
            offset_x=offset_x,
            offset_y=offset_y,
            edge_touching_count=0,
            grayscale_ratio=gray_ratio,
        )

    # 模式 B / C / D：网格切块（标准预设 / 自定义单格宽高 / 自定义行列）
    if slice_mode == "preset":
        cw = preset.default_cell_w
        ch = preset.default_cell_h
        # 裁掉右侧/底部纯透明留白后再计算有效网格范围（不产生假空列和多余余边警告）
        eff_w, eff_h = img_w, img_h
        work_bbox = cleaned.getbbox()
        if work_bbox is not None:
            _, _, bx1, by1 = work_bbox
            # 向上取整到单格倍数且不超过 img_w / img_h
            trimmed_w = min(img_w, ((bx1 + cw - 1) // cw) * cw)
            trimmed_h = min(img_h, ((by1 + ch - 1) // ch) * ch)
            if trimmed_w >= cw and trimmed_h >= ch and (trimmed_w < img_w or trimmed_h < img_h):
                # 仅在确实去除了纯透明余边时采用 trimmed 尺寸（不缩短本就整除的标准画布，保持空格统计直观）
                if img_w % cw != 0:
                    eff_w = trimmed_w
                if img_h % ch != 0:
                    eff_h = trimmed_h
        num_cols = eff_w // cw
        num_rows = eff_h // ch
    elif slice_mode == "cell_size":
        cw = int(cell_width or preset.default_cell_w)
        ch = int(cell_height or preset.default_cell_h)
        if cw <= 0 or ch <= 0:
            raise ValueError("单格宽和高必须大于 0。")
        eff_w, eff_h = img_w, img_h
        work_bbox = cleaned.getbbox()
        if work_bbox is not None:
            _, _, bx1, by1 = work_bbox
            trimmed_w = min(img_w, ((bx1 + cw - 1) // cw) * cw)
            trimmed_h = min(img_h, ((by1 + ch - 1) // ch) * ch)
            if trimmed_w >= cw and img_w % cw != 0:
                eff_w = trimmed_w
            if trimmed_h >= ch and img_h % ch != 0:
                eff_h = trimmed_h
        num_cols = eff_w // cw
        num_rows = eff_h // ch
    elif slice_mode == "grid":
        num_cols = int(cols or 1)
        num_rows = int(rows or 1)
        if num_cols <= 0 or num_rows <= 0:
            raise ValueError("列数和行数必须大于 0。")
        cw = img_w // num_cols
        ch = img_h // num_rows
        eff_w, eff_h = img_w, img_h
        if cw <= 0 or ch <= 0:
            raise ValueError(
                f"有效切块尺寸 ({img_w}×{img_h}) 小于所设行列 ({num_cols} 列 × {num_rows} 行)，无法切块。"
            )
    else:
        raise ValueError(f"不支持的切块模式：{slice_mode!r}")

    if num_cols == 0 or num_rows == 0:
        raise ValueError(
            f"有效区域尺寸 ({img_w}×{img_h}) 小于当前单格尺寸 ({cw}×{ch})，"
            "请切换服装类型、调整起始偏移/单格宽高，或改用「整图作为 1 件」/「自动找缝隙」。"
        )

    # 仅在网格外余边确实包含非透明有效像素时发出提示，避免纯透明留白误报
    rem_w = img_w - num_cols * cw
    rem_h = img_h - num_rows * ch
    rem_w_has_px = rem_w > 0 and bool(np.any(alpha[:, num_cols * cw :] > 0))
    rem_h_has_px = rem_h > 0 and bool(np.any(alpha[num_rows * ch :, :] > 0))
    if rem_w_has_px or rem_h_has_px:
        parts: list[str] = []
        if rem_w_has_px:
            parts.append(f"右侧余 {rem_w}px 含像素")
        if rem_h_has_px:
            parts.append(f"底部余 {rem_h}px 含像素")
        warnings.append(f"有效区 ({img_w}×{img_h}) 未完全纳入 {cw}×{ch} 网格（{' / '.join(parts)}），可调整起始偏移 X/Y。")

    slices = []
    skipped_empty = 0
    skipped_noise = 0
    valid_idx = 0

    for r in range(num_rows):
        y0 = r * ch
        y1 = y0 + ch
        for c in range(num_cols):
            x0 = c * cw
            x1 = x0 + cw
            cell_alpha = alpha[y0:y1, x0:x1]
            opaque = int(np.count_nonzero(cell_alpha > 0))
            if opaque == 0:
                skipped_empty += 1
                continue
            if opaque < min_pixels:
                skipped_noise += 1
                continue

            valid_idx += 1
            crop = cleaned.crop((x0, y0, x1, y1))
            slices.append(
                ClothingSlice(
                    index=valid_idx,
                    row=r,
                    col=c,
                    x=offset_x + x0,
                    y=offset_y + y0,
                    width=cw,
                    height=ch,
                    image=crop,
                    opaque_pixels=opaque,
                    name=f"{prefix}_{valid_idx:03d}",
                    can_be_dyed=default_can_be_dyed,
                    enabled=True,
                )
            )

    touching_cnt = _count_edge_touching_slices(slices)
    if len(slices) >= 4:
        edge_ratio, seam_cont = _measure_grid_cut_continuity(
            alpha[: num_rows * ch, : num_cols * cw], cw, ch
        )
        if edge_ratio >= 0.75 and seam_cont >= 0.50:
            warnings.append(
                f"防切碎预警：{touching_cnt}/{len(slices)} 个切块紧贴边缘且跨列缝隙连续（{seam_cont * 100:.0f}%），"
                "疑似单件高清/大图被误切碎，建议改用「整图作为 1 件（高清/异形单品）」模式！"
            )

    if not slices:
        warnings.append("切块完成，但没有保留任何有效格（可能全为空白或像素数低于杂点阈值）。")

    return SliceResult(
        source_path=source_path,
        source_width=orig_w,
        source_height=orig_h,
        clothing_type=clothing_type,
        slice_mode=slice_mode,
        cell_width=cw,
        cell_height=ch,
        cols=num_cols,
        rows=num_rows,
        slices=slices,
        skipped_empty=skipped_empty,
        skipped_noise=skipped_noise,
        warnings=warnings,
        offset_x=offset_x,
        offset_y=offset_y,
        edge_touching_count=touching_cnt,
        grayscale_ratio=gray_ratio,
    )
