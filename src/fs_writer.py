"""
模块 2：Fashion Sense (FS) 内容包生成器（src/fs_writer.py）

严格对照官方 Fashion Sense Wiki 规范生成完整 [FS] 内容包：
- ContentPackFor.UniqueID = "PeacefulEnd.FashionSense"，MinimumVersion = "6.3.0"
- 服装 JSON Format = "6.3.0"
- 每件服装独立子目录（Shirts/Hairs/Hats/Accessories/Pants），含 <type>.json + <type>.png
- 四方向坐标使用官方真实字段：StartingPosition、BodyPosition/HeadPosition、*Size (Width/Length)
- 默认 DisableGrayscale = true，保护韩网彩色原图不被灰度染色覆盖
- 严禁 shutil.rmtree，撞名目录自动顺延 _2 / _3，manifest 描述末尾统一带单份本地声明
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Sequence

from src.clothing_slicer import ClothingSlice, ClothingType, get_preset

FS_UNIQUE_ID = "PeacefulEnd.FashionSense"
FS_MINIMUM_VERSION = "6.3.0"
FS_FORMAT_VERSION = "6.3.0"
SMAPI_MINIMUM_API_VERSION = "4.0.0"

LOCAL_CONVERSION_NOTICE = "[Personal Local Conversion - Do NOT Redistribute]"


@dataclass(frozen=True)
class FSTypeSpec:
    clothing_type: ClothingType
    folder_name: str
    json_filename: str
    png_filename: str
    model_suffix: str       # Shirt / Hair / Hat / Accessory / Pants
    anchor_key: str         # BodyPosition or HeadPosition
    size_key: str           # ShirtSize / HairSize / HatSize / AccessorySize / PantsSize
    base_width: int         # 标准参考宽度，用于居中偏移计算


FS_TYPE_SPECS: dict[ClothingType, FSTypeSpec] = {
    "shirts": FSTypeSpec(
        clothing_type="shirts",
        folder_name="Shirts",
        json_filename="shirt.json",
        png_filename="shirt.png",
        model_suffix="Shirt",
        anchor_key="BodyPosition",
        size_key="ShirtSize",
        base_width=8,
    ),
    "hats": FSTypeSpec(
        clothing_type="hats",
        folder_name="Hats",
        json_filename="hat.json",
        png_filename="hat.png",
        model_suffix="Hat",
        anchor_key="HeadPosition",
        size_key="HatSize",
        base_width=20,
    ),
    "hairs": FSTypeSpec(
        clothing_type="hairs",
        folder_name="Hairs",
        json_filename="hair.json",
        png_filename="hair.png",
        model_suffix="Hair",
        anchor_key="HeadPosition",
        size_key="HairSize",
        base_width=16,
    ),
    "accessories": FSTypeSpec(
        clothing_type="accessories",
        folder_name="Accessories",
        json_filename="accessory.json",
        png_filename="accessory.png",
        model_suffix="Accessory",
        anchor_key="HeadPosition",
        size_key="AccessorySize",
        base_width=16,
    ),
    "pants": FSTypeSpec(
        clothing_type="pants",
        folder_name="Pants",
        json_filename="pants.json",
        png_filename="pants.png",
        model_suffix="Pants",
        anchor_key="BodyPosition",
        size_key="PantsSize",
        base_width=16,
    ),
}


@dataclass
class FSExportResult:
    pack_dir: Path
    manifest_path: Path
    report_path: Path
    clothing_type: ClothingType
    exported_count: int
    item_dirs: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def sanitize_filename(name: str, fallback: str = "Item") -> str:
    """将任意名称清理为 Windows 安全的文件夹/文件名。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "").strip())
    cleaned = cleaned.strip(" .")
    if not cleaned:
        return fallback
    # 避开 Windows 保留设备名
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if cleaned.upper() in reserved:
        cleaned = f"_{cleaned}"
    return cleaned


def sanitize_id_token(text: str, fallback: str = "Local") -> str:
    """将名称转为 SMAPI UniqueID 安全片段（仅字母、数字、下划线；纯非 ASCII 名使用稳定 MD5）。"""
    raw = (text or "").strip()
    token = re.sub(r"[^A-Za-z0-9_]+", "", raw)
    if not token:
        # 对纯中文/韩文名生成跨进程 100% 稳定的 MD5 前 8 位，避免 Python 内置 hash() 随机盐变化
        digest = hashlib.md5((raw or fallback).encode("utf-8")).hexdigest()[:8]
        return f"{fallback}_{digest}"
    if token[0].isdigit():
        token = f"M{token}"
    return token


def append_local_notice(description: str) -> str:
    """确保 manifest.json 的 Description 末尾有且仅有一份本地转换声明。"""
    base = (description or "").replace(LOCAL_CONVERSION_NOTICE, "").strip()
    if not base:
        return LOCAL_CONVERSION_NOTICE
    return f"{base} {LOCAL_CONVERSION_NOTICE}"


def resolve_unique_pack_dir(output_root: str | Path, base_folder_name: str) -> Path:
    """
    解析唯一的输出内容包目录：若目标目录已存在，则自动顺延 _2、_3、...
    绝不删除或覆盖已有目录。
    """
    root = Path(output_root)
    safe_base = sanitize_filename(base_folder_name, fallback="Pack")
    candidate = root / safe_base
    if not candidate.exists():
        return candidate

    counter = 2
    while True:
        alt = root / f"{safe_base}_{counter}"
        if not alt.exists():
            return alt
        counter += 1


def _compute_anchor_position(
    spec: FSTypeSpec,
    frame_w: int,
    frame_h: int,
    scale: float | None = None,
) -> dict[str, int]:
    """
    根据官方 wiki 规则计算 BodyPosition / HeadPosition 偏移。
    若指定了高清 Scale（如 4 倍高清 Scale=1.0，2 倍高清 Scale=2.0），按 4.0/Scale 换算参考基准尺寸，
    确保 32×32 四倍高清上衣在 Scale=1.0 时 BodyPosition 为 (0, 0) 精准贴合角色身体。
    """
    eff_scale = float(scale) if (scale is not None and scale > 0) else 4.0
    hd_factor = 4.0 / eff_scale

    if spec.clothing_type == "hats":
        ref_w = int(round(20 * hd_factor))
        ax = (frame_w - ref_w) // 2
        ay = 0
    elif spec.clothing_type == "pants":
        ref_w = int(round(16 * hd_factor))
        ref_h = int(round(32 * hd_factor))
        ax = max(0, (frame_w - ref_w) // 2)
        ay = 0 if frame_h >= int(round(24 * hd_factor)) else -(ref_h - 1 - frame_h)
    else:
        ref_w = int(round(spec.base_width * hd_factor))
        ax = max(0, (frame_w - ref_w) // 2)
        ay = 0
    return {"X": int(ax), "Y": int(ay)}


def _build_direction_layout(
    clothing_type: ClothingType,
    img_w: int,
    img_h: int,
) -> tuple[int, int, list[tuple[str, int, int, bool]]]:
    """
    根据服装类型与单件图片宽高，计算每帧尺寸 (frame_w, frame_h)
    以及各方向配置 [(direction_prefix, start_x, start_y, flipped), ...]。
    """
    if clothing_type == "shirts":
        if img_h >= 16 and img_h % 4 == 0:
            fh = img_h // 4
            return img_w, fh, [
                ("Front", 0, 0, False),
                ("Right", 0, fh, False),
                ("Left", 0, fh * 2, False),
                ("Back", 0, fh * 3, False),
            ]
        return img_w, img_h, [
            ("Front", 0, 0, False),
            ("Right", 0, 0, False),
            ("Left", 0, 0, True),
            ("Back", 0, 0, False),
        ]

    if clothing_type == "hats":
        if img_h >= 40 and img_h % 4 == 0:
            fh = img_h // 4
            return img_w, fh, [
                ("Front", 0, 0, False),
                ("Right", 0, fh, False),
                ("Left", 0, fh * 2, False),
                ("Back", 0, fh * 3, False),
            ]
        return img_w, img_h, [
            ("Front", 0, 0, False),
            ("Right", 0, 0, False),
            ("Left", 0, 0, True),
            ("Back", 0, 0, False),
        ]

    if clothing_type == "hairs":
        # 标准 3 方向竖排发型（如 16×96 / 2 倍高清 32×192 / 4 倍高清 64×384，左向自动镜像右向）
        if img_h in (96, 192, 384) or (img_h >= 48 and img_h % 3 == 0 and img_h != 128 and img_h % 4 != 0):
            fh = img_h // 3
            return img_w, fh, [
                ("Front", 0, 0, False),
                ("Right", 0, fh, False),
                ("Left", 0, fh, True),
                ("Back", 0, fh * 2, False),
            ]
        # 4 方向竖排发型（如 16×128）
        if img_h >= 64 and img_h % 4 == 0:
            fh = img_h // 4
            return img_w, fh, [
                ("Front", 0, 0, False),
                ("Right", 0, fh, False),
                ("Left", 0, fh * 2, False),
                ("Back", 0, fh * 3, False),
            ]
        # 单排发型（如 16×32）
        return img_w, img_h, [
            ("Front", 0, 0, False),
            ("Right", 0, 0, False),
            ("Left", 0, 0, True),
            ("Back", 0, 0, False),
        ]

    # accessories / pants：优先识别 4 方向竖排，其次 3 方向竖排，最后单帧复用
    if img_h >= 64 and img_h % 4 == 0:
        fh = img_h // 4
        return img_w, fh, [
            ("Front", 0, 0, False),
            ("Right", 0, fh, False),
            ("Left", 0, fh * 2, False),
            ("Back", 0, fh * 3, False),
        ]
    if img_h >= 48 and img_h % 3 == 0:
        fh = img_h // 3
        return img_w, fh, [
            ("Front", 0, 0, False),
            ("Right", 0, fh, False),
            ("Left", 0, fh, True),
            ("Back", 0, fh * 2, False),
        ]
    return img_w, img_h, [
        ("Front", 0, 0, False),
        ("Right", 0, 0, False),
        ("Left", 0, 0, True),
        ("Back", 0, 0, False),
    ]


def build_fs_item_json(
    clothing_type: ClothingType,
    item_name: str,
    img_w: int,
    img_h: int,
    *,
    can_be_dyed: bool = False,
    scale: float | None = None,
) -> dict[str, Any]:
    """
    严格按官方 Fashion Sense Wiki 规范构造单件服装的 shirt.json / hair.json / hat.json / accessory.json / pants.json。
    支持高清 Scale（如 4 倍高清 Scale=1.0、2 倍高清 Scale=2.0；默认 4.0 时省略 Scale 字段）。
    """
    spec = FS_TYPE_SPECS[clothing_type]
    frame_w, frame_h, directions = _build_direction_layout(clothing_type, img_w, img_h)
    anchor = _compute_anchor_position(spec, frame_w, frame_h, scale=scale)
    disable_grayscale = not bool(can_be_dyed)
    custom_scale = float(scale) if (scale is not None and scale > 0 and abs(float(scale) - 4.0) > 1e-6) else None

    data: dict[str, Any] = {
        "Name": item_name,
        "Format": FS_FORMAT_VERSION,
    }
    for dir_prefix, sx, sy, flipped in directions:
        model_key = f"{dir_prefix}{spec.model_suffix}"
        model: dict[str, Any] = {
            "DisableGrayscale": disable_grayscale,
            "StartingPosition": {"X": sx, "Y": sy},
            spec.anchor_key: dict(anchor),
            spec.size_key: {"Width": frame_w, "Length": frame_h},
        }
        if custom_scale is not None:
            model["Scale"] = custom_scale
        if flipped:
            model["Flipped"] = True
        data[model_key] = model

    return data


def _ensure_unique_names(slices: Sequence[ClothingSlice]) -> list[tuple[ClothingSlice, str]]:
    """保证同包内所有服装的显示名互不重复（重名自动加 _2、_3）。"""
    seen: dict[str, int] = {}
    out: list[tuple[ClothingSlice, str]] = []
    for item in slices:
        base = (item.name or f"Item_{item.index:03d}").strip()
        key = base.lower()
        count = seen.get(key, 0) + 1
        seen[key] = count
        final_name = base if count == 1 else f"{base}_{count}"
        out.append((item, final_name))
    return out


def write_fs_pack(
    slices: Sequence[ClothingSlice],
    *,
    clothing_type: ClothingType,
    output_root: str | Path,
    mod_name: str,
    author: str = "LocalUser",
    version: str = "1.0.0",
    description: str = "",
    source_filename: str = "",
) -> FSExportResult:
    """
    将选中的 ClothingSlice 列表打包为完整的 [FS] Fashion Sense 内容包。
    """
    spec = FS_TYPE_SPECS[clothing_type]
    preset = get_preset(clothing_type)
    enabled_slices = [s for s in slices if s.enabled]
    if not enabled_slices:
        raise ValueError("没有勾选任何要导出的服装/发型条目。")

    clean_mod = (mod_name or "CustomClothing").strip()
    display_pack_name = clean_mod if clean_mod.startswith("[FS]") else f"[FS] {clean_mod}"
    clean_author = (author or "LocalUser").strip()

    pack_dir = resolve_unique_pack_dir(output_root, display_pack_name)
    type_dir = pack_dir / spec.folder_name
    type_dir.mkdir(parents=True, exist_ok=False)

    unique_id = f"{sanitize_id_token(clean_author, 'Local')}.FS.{sanitize_id_token(clean_mod, 'ClothingPack')}"
    base_desc = description.strip() or f"由合并图转换生成的 Fashion Sense {preset.label_zh} 内容包（共 {len(enabled_slices)} 件）。"
    manifest_data = {
        "Name": display_pack_name,
        "Author": clean_author,
        "Version": (version or "1.0.0").strip(),
        "Description": append_local_notice(base_desc),
        "UniqueID": unique_id,
        "MinimumApiVersion": SMAPI_MINIMUM_API_VERSION,
        "ContentPackFor": {
            "UniqueID": FS_UNIQUE_ID,
            "MinimumVersion": FS_MINIMUM_VERSION,
        },
    }
    manifest_path = pack_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8")

    named_items = _ensure_unique_names(enabled_slices)
    item_dirs: list[Path] = []
    report_lines = [
        "================ Fashion Sense 内容包转换报告 ================",
        f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"内容包名：{display_pack_name}",
        f"UniqueID：{unique_id}",
        f"服装类型：{preset.label_zh}（子目录：{spec.folder_name}/）",
        f"依赖框架：{FS_UNIQUE_ID} >= {FS_MINIMUM_VERSION}（Format {FS_FORMAT_VERSION}）",
        f"源文件名：{source_filename or '（内存图像）'}",
        f"导出件数：{len(named_items)} 件",
        f"本地声明：{LOCAL_CONVERSION_NOTICE}",
        "",
        "【逐件明细】",
    ]

    used_folder_keys: set[str] = set()
    for seq, (item, display_name) in enumerate(named_items, start=1):
        folder_base = sanitize_filename(f"{seq:03d}_{display_name}", fallback=f"Item_{seq:03d}")
        folder_name = folder_base
        dup = 2
        while folder_name.lower() in used_folder_keys:
            folder_name = f"{folder_base}_{dup}"
            dup += 1
        used_folder_keys.add(folder_name.lower())

        item_dir = type_dir / folder_name
        item_dir.mkdir(parents=True, exist_ok=False)

        png_path = item_dir / spec.png_filename
        item.image.save(png_path, format="PNG")

        item_json = build_fs_item_json(
            clothing_type=clothing_type,
            item_name=display_name,
            img_w=item.width,
            img_h=item.height,
            can_be_dyed=item.can_be_dyed,
            scale=item.scale,
        )
        json_path = item_dir / spec.json_filename
        json_path.write_text(json.dumps(item_json, ensure_ascii=False, indent=2), encoding="utf-8")

        item_dirs.append(item_dir)
        dye_label = "允许调色盘染色(DisableGrayscale=false)" if item.can_be_dyed else "保留原色(DisableGrayscale=true)"
        front_model = item_json[f"Front{spec.model_suffix}"]
        front_size = front_model[spec.size_key]
        scale_str = f" | Scale={front_model['Scale']}" if "Scale" in front_model else ""
        report_lines.append(
            f"- #{seq:03d} {display_name} | 文件夹: {spec.folder_name}/{folder_name} | "
            f"原图: {item.width}×{item.height} -> 单方向: {front_size['Width']}×{front_size['Length']}{scale_str} | {dye_label}"
        )

    report_lines.append("")
    report_lines.append("使用提示：将整个 [FS] 文件夹放入星露谷 Mods 目录，进游戏找皮埃尔买手镜（Hand Mirror）即可切换穿戴。")

    report_path = pack_dir / "转换报告.txt"
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    return FSExportResult(
        pack_dir=pack_dir,
        manifest_path=manifest_path,
        report_path=report_path,
        clothing_type=clothing_type,
        exported_count=len(named_items),
        item_dirs=item_dirs,
    )
