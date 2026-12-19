"""
模块 3：星露谷 1.6 Content Patcher (CP) 新增上衣 / 帽子生成器（src/cp_clothing_writer.py）

严格对照星露谷 1.6 原版 Data/Shirts.json 与 Data/Hats.json 真实字段结构，
生成完全不覆盖原版槽位的独立新增 [CP] 内容包：
- 仅支持 1.6 原生安全新增的类型：
  1. 上衣 (shirts -> Data/Shirts)：单件尺寸必须 <= 8×32；拼成 256px 宽（左 128 原图 + 右 128 染色区）贴图；
  2. 帽子 (hats -> Data/Hats)：单件尺寸必须 <= 20×80；拼成 240px 宽（12 列 × 20×80）贴图；
- 发型 / 裤子 / 饰品：明确拦截并抛出中文提示，引导导出为 Fashion Sense (FS)；
- 超尺寸单件：严格拦截报错，绝不静默裁毁原图；
- 严禁 shutil.rmtree，撞名目录自动顺延 _2 / _3，manifest 描述末尾带单份本地声明。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import math
from pathlib import Path
from typing import Any, Sequence

from PIL import Image

from src.clothing_slicer import ClothingSlice, ClothingType, get_preset
from src.fs_writer import (
    LOCAL_CONVERSION_NOTICE,
    SMAPI_MINIMUM_API_VERSION,
    append_local_notice,
    resolve_unique_pack_dir,
    sanitize_id_token,
)

CP_UNIQUE_ID = "Pathoschild.ContentPatcher"
CP_MINIMUM_VERSION = "2.0.0"
CP_FORMAT_VERSION = "2.0.0"

CP_SUPPORTED_TYPES: tuple[ClothingType, ...] = ("shirts", "hats")

# 星露谷 1.6 原生上衣 / 帽子贴图单格上限与拼表列数
SHIRT_MAX_W = 8
SHIRT_MAX_H = 32
SHIRT_SHEET_COLS = 16
SHIRT_SHEET_WIDTH = 256  # 左 128px 视觉贴图 + 右 128px 染色遮罩

HAT_MAX_W = 20
HAT_MAX_H = 80
HAT_SHEET_COLS = 12
HAT_SHEET_WIDTH = 240    # 12 列 × 20px（与原版 Characters/Farmer/hats 一致）


@dataclass
class CPExportResult:
    pack_dir: Path
    manifest_path: Path
    content_path: Path
    texture_path: Path
    report_path: Path
    clothing_type: ClothingType
    exported_count: int
    entry_ids: list[str]


def _sanitize_hat_field(text: str) -> str:
    """Data/Hats 使用 '/' 分隔字段，必须把名称/描述里的 '/' 替换掉以防错位。"""
    return (text or "").replace("/", "-").replace("\r", " ").replace("\n", " ").strip()


def check_cp_compatibility(
    clothing_type: ClothingType,
    slices: Sequence[ClothingSlice] | None = None,
) -> tuple[bool, str]:
    """
    校验当前服装类型与切片尺寸是否满足星露谷 1.6 CP 原生安全新增条件。
    返回 (是否兼容, 中文说明)。
    """
    if clothing_type not in CP_SUPPORTED_TYPES:
        preset = get_preset(clothing_type)
        return (
            False,
            f"「{preset.label_zh}」不支持导出为 CP 1.6 原生新增包（星露谷 1.6 仅支持 Data/Shirts 和 Data/Hats 安全新增独立物品）。"
            "请改选「仅生成 FS（Fashion Sense）」导出，全类型支持且不占原版槽位！",
        )

    if slices is None:
        return True, "支持导出为 CP 1.6 原生新增包。"

    enabled = [s for s in slices if s.enabled]
    if not enabled:
        return False, "没有勾选任何要导出的条目。"

    max_w = SHIRT_MAX_W if clothing_type == "shirts" else HAT_MAX_W
    max_h = SHIRT_MAX_H if clothing_type == "shirts" else HAT_MAX_H
    type_name = "上衣" if clothing_type == "shirts" else "帽子"

    oversized: list[str] = []
    for s in enabled:
        if s.width > max_w or s.height > max_h:
            oversized.append(f"#{s.index:03d} {s.name} ({s.width}×{s.height})")

    if oversized:
        preview = "、".join(oversized[:5])
        more = f" 等共 {len(oversized)} 件" if len(oversized) > 5 else ""
        return (
            False,
            f"CP 1.6 原生{type_name}单件尺寸不能超过 {max_w}×{max_h}，"
            f"检测到超尺寸条目：{preview}{more}。\n"
            "为防止裁毁原图，已拦截 CP 导出，请改选「仅生成 FS（Fashion Sense）」导出（无尺寸限制）！",
        )

    return True, f"全部 {len(enabled)} 件{type_name}均符合 CP 1.6 尺寸上限（<= {max_w}×{max_h}）。"


def _build_shirts_sheet(items: Sequence[ClothingSlice]) -> Image.Image:
    """
    拼接符合星露谷 1.6 Data/Shirts 规范的 256px 宽贴图：
    - 左半边 (0..127)：16 列 × 8×32 实际视觉贴图
    - 右半边 (128..255)：16 列 × 8×32 染色区（仅当该件 can_be_dyed=True 时写入，否则全透明保原色）
    """
    rows = max(1, math.ceil(len(items) / SHIRT_SHEET_COLS))
    sheet = Image.new("RGBA", (SHIRT_SHEET_WIDTH, rows * SHIRT_MAX_H), (0, 0, 0, 0))

    for idx, item in enumerate(items):
        col = idx % SHIRT_SHEET_COLS
        row = idx // SHIRT_SHEET_COLS
        offset_x = (SHIRT_MAX_W - item.width) // 2
        base_x = col * SHIRT_MAX_W + offset_x
        base_y = row * SHIRT_MAX_H
        rgba = item.image.convert("RGBA")
        sheet.paste(rgba, (base_x, base_y), rgba)
        if item.can_be_dyed:
            dye_x = 128 + base_x
            sheet.paste(rgba, (dye_x, base_y), rgba)

    return sheet


def _build_hats_sheet(items: Sequence[ClothingSlice]) -> Image.Image:
    """
    拼接符合星露谷 1.6 Data/Hats 规范的 240px 宽贴图（12 列 × 20×80）。
    """
    rows = max(1, math.ceil(len(items) / HAT_SHEET_COLS))
    sheet = Image.new("RGBA", (HAT_SHEET_WIDTH, rows * HAT_MAX_H), (0, 0, 0, 0))

    for idx, item in enumerate(items):
        col = idx % HAT_SHEET_COLS
        row = idx // HAT_SHEET_COLS
        offset_x = (HAT_MAX_W - item.width) // 2
        base_x = col * HAT_MAX_W + offset_x
        base_y = row * HAT_MAX_H
        rgba = item.image.convert("RGBA")
        sheet.paste(rgba, (base_x, base_y), rgba)

    return sheet


def _ensure_unique_display_names(slices: Sequence[ClothingSlice]) -> list[tuple[ClothingSlice, str]]:
    seen: dict[str, int] = {}
    out: list[tuple[ClothingSlice, str]] = []
    for item in slices:
        base = (item.name or f"Item_{item.index:03d}").strip()
        key = base.lower()
        cnt = seen.get(key, 0) + 1
        seen[key] = cnt
        out.append((item, base if cnt == 1 else f"{base}_{cnt}"))
    return out


def write_cp_clothing_pack(
    slices: Sequence[ClothingSlice],
    *,
    clothing_type: ClothingType,
    output_root: str | Path,
    mod_name: str,
    author: str = "LocalUser",
    version: str = "1.0.0",
    description: str = "",
    source_filename: str = "",
    hat_show_real_hair: bool = True,
) -> CPExportResult:
    """
    生成完全不覆盖原版槽位的星露谷 1.6 [CP] 新增上衣或帽子内容包。
    """
    ok, reason = check_cp_compatibility(clothing_type, slices)
    if not ok:
        raise ValueError(reason)

    enabled_slices = [s for s in slices if s.enabled]
    named_items = _ensure_unique_display_names(enabled_slices)
    preset = get_preset(clothing_type)

    clean_mod = (mod_name or "CustomClothing").strip()
    display_pack_name = clean_mod if clean_mod.startswith("[CP]") else f"[CP] {clean_mod}"
    clean_author = (author or "LocalUser").strip()

    pack_dir = resolve_unique_pack_dir(output_root, display_pack_name)
    assets_dir = pack_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=False)

    unique_id = f"{sanitize_id_token(clean_author, 'Local')}.CP.{sanitize_id_token(clean_mod, 'ClothingPack')}"
    base_desc = description.strip() or f"星露谷 1.6 新增{preset.label_zh}内容包（共 {len(named_items)} 件，不覆盖原版槽位）。"

    manifest_data = {
        "Name": display_pack_name,
        "Author": clean_author,
        "Version": (version or "1.0.0").strip(),
        "Description": append_local_notice(base_desc),
        "UniqueID": unique_id,
        "MinimumApiVersion": SMAPI_MINIMUM_API_VERSION,
        "ContentPackFor": {
            "UniqueID": CP_UNIQUE_ID,
            "MinimumVersion": CP_MINIMUM_VERSION,
        },
    }
    manifest_path = pack_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8")

    entry_ids: list[str] = []
    entries: dict[str, Any] = {}
    report_items: list[str] = []

    if clothing_type == "shirts":
        texture_rel = "assets/shirts.png"
        texture_asset = "Mods/{{ModId}}/Shirts"
        data_target = "Data/Shirts"
        sheet = _build_shirts_sheet([it for it, _ in named_items])
        texture_path = pack_dir / texture_rel
        sheet.save(texture_path, format="PNG")

        for idx, (item, display_name) in enumerate(named_items):
            seq = idx + 1
            entry_id = f"{{{{ModId}}}}_Shirt_{seq:03d}"
            entry_ids.append(entry_id)
            entries[entry_id] = {
                "Name": display_name,
                "DisplayName": display_name,
                "Description": f"自定义上衣：{display_name}",
                "Price": 50,
                "Texture": texture_asset,
                "SpriteIndex": idx,
                "DefaultColor": None,
                "CanBeDyed": bool(item.can_be_dyed),
                "IsPrismatic": False,
                "HasSleeves": True,
                "CanChooseDuringCharacterCustomization": True,
                "CustomFields": None,
            }
            dye_str = "可染色(CanBeDyed=true)" if item.can_be_dyed else "保原色(CanBeDyed=false)"
            report_items.append(
                f"- #{seq:03d} {display_name} | ID: {entry_id} | SpriteIndex: {idx} | 原图: {item.width}×{item.height} | {dye_str}"
            )
    else:
        # clothing_type == "hats"
        texture_rel = "assets/hats.png"
        texture_asset = "Mods/{{ModId}}/Hats"
        # Data/Hats 为 '/' 分隔字符串，第 8 段 TextureName 必须用反斜杠，防止游戏截断为 "Mods"
        hat_entry_texture = r"Mods\{{ModId}}\Hats"
        show_real_hair_str = "true" if hat_show_real_hair else "false"
        data_target = "Data/Hats"
        sheet = _build_hats_sheet([it for it, _ in named_items])
        texture_path = pack_dir / texture_rel
        sheet.save(texture_path, format="PNG")

        for idx, (item, display_name) in enumerate(named_items):
            seq = idx + 1
            entry_id = f"{{{{ModId}}}}_Hat_{seq:03d}"
            entry_ids.append(entry_id)
            safe_name = _sanitize_hat_field(display_name) or f"Hat_{seq:03d}"
            safe_desc = _sanitize_hat_field(f"自定义帽子：{safe_name}")
            # 严格遵循 1.6 Data/Hats 8 字段斜杠格式（恰好 8 段）：
            # Name/Description/ShowRealHair/SkipHairstyleOffset/Tags/DisplayName/SpriteIndex/TextureName
            entries[entry_id] = (
                f"{safe_name}/{safe_desc}/{show_real_hair_str}/true//{safe_name}/{idx}/{hat_entry_texture}"
            )
            hair_label = "不压扁头发(ShowRealHair=true)" if hat_show_real_hair else "贴合压发(ShowRealHair=false)"
            report_items.append(
                f"- #{seq:03d} {safe_name} | ID: {entry_id} | SpriteIndex: {idx} | 原图: {item.width}×{item.height} | {hair_label}"
            )

    content_data = {
        "Format": CP_FORMAT_VERSION,
        "Changes": [
            {
                "Action": "Load",
                "Target": texture_asset,
                "FromFile": texture_rel,
            },
            {
                "Action": "EditData",
                "Target": data_target,
                "Entries": entries,
            },
        ],
    }
    content_path = pack_dir / "content.json"
    content_path.write_text(json.dumps(content_data, ensure_ascii=False, indent=2), encoding="utf-8")

    report_lines = [
        "================ 星露谷 1.6 CP 新增服装转换报告 ================",
        f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"内容包名：{display_pack_name}",
        f"UniqueID：{unique_id}",
        f"服装类型：{preset.label_zh}（目标表：{data_target}，新增模式不覆盖原版）",
        f"贴图文件：{texture_rel}（尺寸：{sheet.width}×{sheet.height}）",
        f"源文件名：{source_filename or '（内存图像）'}",
        f"导出件数：{len(named_items)} 件",
        f"本地声明：{LOCAL_CONVERSION_NOTICE}",
        "",
        "【逐件明细】",
        *report_items,
        "",
        "使用提示：将整个 [CP] 文件夹放入星露谷 Mods 目录，进游戏可通过新建角色或 CJB Item Spawner 取出穿戴，绝不覆盖原版服装。",
    ]
    report_path = pack_dir / "转换报告.txt"
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    return CPExportResult(
        pack_dir=pack_dir,
        manifest_path=manifest_path,
        content_path=content_path,
        texture_path=texture_path,
        report_path=report_path,
        clothing_type=clothing_type,
        exported_count=len(named_items),
        entry_ids=entry_ids,
    )
