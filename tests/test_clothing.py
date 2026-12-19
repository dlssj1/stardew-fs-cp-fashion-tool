"""
星露谷 1.6 服装/发型合并图切块制包工具 离线全量单测（tests/test_clothing.py）

覆盖范围：
1. 切块引擎：上衣(8×32)、帽子(20×80)、发型(16×96)、自定义尺寸、行列切块、自动找缝隙、
   全透明空格跳过、杂点过滤、透明区隐含 RGB 清理、文件名+尺寸自动识别；
2. Fashion Sense 导出器：对照官方 Fashion Sense Wiki 逐项断言 manifest、目录结构、Format、
   四方向/三方向 StartingPosition、BodyPosition/HeadPosition、*Size(Width/Length)、DisableGrayscale；
3. CP 1.6 导出器：Data/Shirts 与 Data/Hats 真实 1.6 结构、256px/240px 拼表规范、
   绝不覆盖原版槽位、超尺寸严格拦截、不支持类型(发型/裤子/饰品)明确拦截；
4. 安全底线：撞名顺延 _2/_3 不删旧目录、全局零 shutil.rmtree / 零 windnd、本地声明单份无重复；
5. GUI 无头冒烟测试：创建窗口、载入切块、翻页、类型联动禁用 CP、导出并安全销毁。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw

from src.clothing_slicer import (
    clean_transparent_rgb,
    compute_grayscale_ratio,
    compute_hd_scale,
    detect_shirts_right_half_dye_mask,
    recommend_clothing_config,
    slice_clothing_sheet,
)
from src.cp_clothing_writer import (
    CP_UNIQUE_ID,
    SHIRT_SHEET_WIDTH,
    HAT_SHEET_WIDTH,
    check_cp_compatibility,
    write_cp_clothing_pack,
)
from src.fs_writer import (
    FS_FORMAT_VERSION,
    FS_MINIMUM_VERSION,
    FS_UNIQUE_ID,
    LOCAL_CONVERSION_NOTICE,
    append_local_notice,
    resolve_unique_pack_dir,
    sanitize_id_token,
    write_fs_pack,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _draw_filled_cell(
    img: Image.Image,
    x0: int,
    y0: int,
    w: int,
    h: int,
    color: tuple[int, int, int, int] = (220, 80, 120, 255),
) -> None:
    draw = ImageDraw.Draw(img)
    pad = 1 if w >= 4 and h >= 4 else 0
    draw.rectangle((x0 + pad, y0 + pad, x0 + w - 1 - pad, y0 + h - 1 - pad), fill=color)


class TestClothingSlicer(unittest.TestCase):
    def test_shirts_standard_grid_empty_noise_and_clean_rgb(self) -> None:
        # 128×64 = 16 列 × 2 行（每格 8×32）
        sheet = Image.new("RGBA", (128, 64), (0, 0, 0, 0))
        # 给整张图的透明区写入隐含杂色 RGB=(255, 0, 255, 0)，验证会被自动清理
        arr = np.array(sheet)
        arr[:, :, 0] = 255
        arr[:, :, 2] = 255
        arr[:, :, 3] = 0
        sheet = Image.fromarray(arr, mode="RGBA")

        # 放入 3 件有效上衣（(0,0)、(1,0)、(2,1)）
        _draw_filled_cell(sheet, 0, 0, 8, 32, (200, 60, 80, 255))
        _draw_filled_cell(sheet, 8, 0, 8, 32, (60, 140, 220, 255))
        _draw_filled_cell(sheet, 16, 32, 8, 32, (80, 200, 100, 255))

        # 在第 (3,0) 格放入 2 个孤立杂点像素（低于默认 min_pixels=4，应被过滤）
        sheet.putpixel((24 + 2, 2), (255, 255, 0, 255))
        sheet.putpixel((24 + 3, 2), (255, 255, 0, 255))

        res = slice_clothing_sheet(sheet, clothing_type="shirts", slice_mode="preset", min_pixels=4)
        self.assertEqual(res.cols, 16)
        self.assertEqual(res.rows, 2)
        self.assertEqual(len(res.slices), 3)
        self.assertEqual(res.skipped_noise, 1)
        self.assertEqual(res.skipped_empty, 16 * 2 - 3 - 1)

        # 验证切出图片中完全透明像素的 RGB 已被清零
        first_arr = np.asarray(res.slices[0].image)
        zero_alpha = first_arr[:, :, 3] == 0
        self.assertTrue(np.any(zero_alpha))
        self.assertTrue(np.all(first_arr[zero_alpha, :3] == 0))

    def test_hats_and_hairs_standard_presets(self) -> None:
        # 帽子：240×80 = 12 列 × 1 行（20×80）
        hat_sheet = Image.new("RGBA", (240, 80), (0, 0, 0, 0))
        _draw_filled_cell(hat_sheet, 0, 0, 20, 80, (120, 100, 200, 255))
        _draw_filled_cell(hat_sheet, 20 * 5, 0, 20, 80, (240, 180, 60, 255))
        hat_res = slice_clothing_sheet(hat_sheet, clothing_type="hats", slice_mode="preset")
        self.assertEqual((hat_res.cols, hat_res.rows), (12, 1))
        self.assertEqual(len(hat_res.slices), 2)
        self.assertEqual(hat_res.skipped_empty, 10)
        self.assertEqual((hat_res.slices[0].width, hat_res.slices[0].height), (20, 80))

        # 发型：128×96 = 8 列 × 1 行（16×96）
        hair_sheet = Image.new("RGBA", (128, 96), (0, 0, 0, 0))
        _draw_filled_cell(hair_sheet, 0, 0, 16, 96, (90, 50, 30, 255))
        _draw_filled_cell(hair_sheet, 16 * 3, 0, 16, 96, (250, 210, 100, 255))
        hair_res = slice_clothing_sheet(hair_sheet, clothing_type="hairs", slice_mode="preset")
        self.assertEqual((hair_res.cols, hair_res.rows), (8, 1))
        self.assertEqual(len(hair_res.slices), 2)
        self.assertEqual((hair_res.slices[0].width, hair_res.slices[0].height), (16, 96))

    def test_auto_gap_and_custom_grid_modes(self) -> None:
        # 自动找缝隙：放 3 个不规则大小饰品 + 1 个 2px 杂点
        sheet = Image.new("RGBA", (80, 50), (0, 0, 0, 0))
        _draw_filled_cell(sheet, 2, 3, 12, 14, (255, 0, 0, 255))
        _draw_filled_cell(sheet, 25, 4, 18, 16, (0, 255, 0, 255))
        _draw_filled_cell(sheet, 10, 28, 20, 15, (0, 0, 255, 255))
        sheet.putpixel((70, 40), (255, 255, 255, 255))
        sheet.putpixel((71, 40), (255, 255, 255, 255))

        res = slice_clothing_sheet(sheet, clothing_type="accessories", slice_mode="auto_gap", min_pixels=4)
        self.assertEqual(len(res.slices), 3)
        self.assertEqual(res.skipped_noise, 1)

        # 自定义行列模式
        grid_sheet = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        _draw_filled_cell(grid_sheet, 0, 0, 32, 32)
        _draw_filled_cell(grid_sheet, 32, 32, 32, 32)
        grid_res = slice_clothing_sheet(grid_sheet, clothing_type="pants", slice_mode="grid", cols=2, rows=2)
        self.assertEqual(len(grid_res.slices), 2)
        self.assertEqual((grid_res.cell_width, grid_res.cell_height), (32, 32))

    def test_recommend_clothing_config_keywords_and_dimensions(self) -> None:
        self.assertEqual(recommend_clothing_config("봄_셔츠_모음.png", (128, 64)).clothing_type, "shirts")
        self.assertEqual(recommend_clothing_config("cute_hats.png", (240, 80)).clothing_type, "hats")
        self.assertEqual(recommend_clothing_config("韩网发型合集.png", (128, 96)).clothing_type, "hairs")
        self.assertEqual(recommend_clothing_config("치마_pack.png", (64, 64)).clothing_type, "pants")
        # 无关键词纯尺寸识别
        self.assertEqual(recommend_clothing_config("pack01.png", (240, 80)).clothing_type, "hats")
        self.assertEqual(recommend_clothing_config("pack02.png", (128, 96)).clothing_type, "hairs")
        self.assertEqual(recommend_clothing_config("pack03.png", (128, 32)).clothing_type, "shirts")

    def test_clean_transparent_rgb_directly(self) -> None:
        im = Image.new("RGBA", (4, 4), (123, 45, 67, 0))
        im.putpixel((1, 1), (10, 20, 30, 255))
        cleaned = clean_transparent_rgb(im)
        self.assertEqual(cleaned.getpixel((0, 0)), (0, 0, 0, 0))
        self.assertEqual(cleaned.getpixel((1, 1)), (10, 20, 30, 255))

    def test_shirts_256_width_left_half_only_and_dye_mask_detection(self) -> None:
        # 256×32 标准上衣表：左半 128px 放 2 件彩色上衣，右半 128px 对应位置放灰度染色遮罩
        sheet = Image.new("RGBA", (256, 32), (0, 0, 0, 0))
        _draw_filled_cell(sheet, 0, 0, 8, 32, (230, 60, 90, 255))
        _draw_filled_cell(sheet, 8, 0, 8, 32, (50, 140, 220, 255))
        # 右半区对应位置放灰度染色遮罩
        _draw_filled_cell(sheet, 128, 0, 8, 32, (200, 200, 200, 255))
        _draw_filled_cell(sheet, 136, 0, 8, 32, (160, 160, 160, 255))

        detected, msg = detect_shirts_right_half_dye_mask(sheet)
        self.assertTrue(detected)
        self.assertIn("仅切左半", msg)

        # 不跳过右半：32 列，切出 4 件（含右半 2 件灰度遮罩）
        res_all = slice_clothing_sheet(sheet, clothing_type="shirts", slice_mode="preset", shirts_left_half_only=False)
        self.assertEqual(res_all.cols, 32)
        self.assertEqual(len(res_all.slices), 4)

        # 开启 shirts_left_half_only=True：仅切左半 16 列，切出 2 件且保留原图宽高记录 256×32
        res_left = slice_clothing_sheet(sheet, clothing_type="shirts", slice_mode="preset", shirts_left_half_only=True)
        self.assertEqual(res_left.source_width, 256)
        self.assertEqual(res_left.cols, 16)
        self.assertEqual(len(res_left.slices), 2)

        # 右半区为非重合彩色独立上衣时，不应误判为染色遮罩
        sheet_non_mask = Image.new("RGBA", (256, 32), (0, 0, 0, 0))
        _draw_filled_cell(sheet_non_mask, 0, 0, 8, 32, (230, 60, 90, 255))
        _draw_filled_cell(sheet_non_mask, 128 + 40, 0, 8, 32, (40, 220, 80, 255))
        detected_non, _ = detect_shirts_right_half_dye_mask(sheet_non_mask)
        self.assertFalse(detected_non)

        # 磁盘文件通过 recommend_clothing_config 自动开启 shirts_left_half_only
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "shirts_vanilla_256.png"
            sheet.save(p)
            rec = recommend_clothing_config(p)
            self.assertEqual(rec.clothing_type, "shirts")
            self.assertTrue(rec.shirts_left_half_only)

    def test_auto_trim_transparent_margin_and_offset_alignment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 模拟带透明留白的上衣合并图：170×143 画布，有效上衣全部在左上 (0,0,128,128)
            sheet1 = Image.new("RGBA", (170, 143), (0, 0, 0, 0))
            for r in range(4):
                for c in range(16):
                    _draw_filled_cell(sheet1, c * 8, r * 32, 8, 32, (200, 80 + r * 30, 120, 255))
            # 确保包围盒严格到 (0,0,128,128)
            sheet1.putpixel((0, 0), (200, 80, 120, 255))
            sheet1.putpixel((127, 127), (200, 170, 120, 255))
            p1 = Path(tmp) / "merged_sheet.png"
            sheet1.save(p1)

            rec1 = recommend_clothing_config(p1)
            self.assertEqual(rec1.clothing_type, "shirts")
            self.assertEqual(rec1.slice_mode, "preset")
            self.assertEqual((rec1.offset_x, rec1.offset_y), (0, 0))
            res1 = slice_clothing_sheet(
                p1,
                clothing_type=rec1.clothing_type,
                slice_mode=rec1.slice_mode,
                offset_x=rec1.offset_x,
                offset_y=rec1.offset_y,
            )
            self.assertEqual((res1.cols, res1.rows), (16, 4))
            self.assertEqual(len(res1.slices), 64)
            self.assertFalse(any("未完全纳入" in w for w in res1.warnings))

            # 模拟带起始偏移的灰度发型图：93×293 画布，5×3 个 16×96 纯灰度发型从 (6,5) 起排
            sheet2 = Image.new("RGBA", (93, 293), (0, 0, 0, 0))
            for r in range(3):
                for c in range(5):
                    x0 = 6 + c * 16
                    y0 = 5 + r * 96
                    # 画 3 个 16×32 方向块
                    for d in range(3):
                        _draw_filled_cell(sheet2, x0, y0 + d * 32, 16, 20, (210, 210, 210, 255))
            # 填满左右边界保证 bbox 宽恰好 80
            sheet2.putpixel((6, 5), (200, 200, 200, 255))
            sheet2.putpixel((85, 287), (200, 200, 200, 255))
            p2 = Path(tmp) / "테스트헤어.png"
            sheet2.save(p2)

            rec2 = recommend_clothing_config(p2)
            self.assertEqual(rec2.clothing_type, "hairs")
            self.assertEqual(rec2.slice_mode, "preset")
            self.assertEqual((rec2.offset_x, rec2.offset_y), (6, 5))
            self.assertTrue(rec2.default_can_be_dyed)
            self.assertGreaterEqual(rec2.grayscale_ratio, 0.99)

            res2 = slice_clothing_sheet(
                p2,
                clothing_type=rec2.clothing_type,
                slice_mode=rec2.slice_mode,
                offset_x=rec2.offset_x,
                offset_y=rec2.offset_y,
                default_can_be_dyed=rec2.default_can_be_dyed,
            )
            self.assertEqual((res2.cols, res2.rows), (5, 3))
            self.assertEqual(len(res2.slices), 15)
            self.assertTrue(all(s.can_be_dyed for s in res2.slices))
            self.assertFalse(any("未完全纳入" in w for w in res2.warnings))

    def test_grayscale_auto_dye_and_hd_whole_item_detection(self) -> None:
        # 1. 灰度占比计算
        gray_im = Image.new("RGBA", (16, 32), (180, 182, 178, 255))
        color_im = Image.new("RGBA", (16, 32), (240, 80, 120, 255))
        self.assertGreaterEqual(compute_grayscale_ratio(gray_im), 0.99)
        self.assertLess(compute_grayscale_ratio(color_im), 0.05)

        # 2. 32×128 四倍高清单件上衣（4 个 32×32 连续彩色帧）
        hd_shirt = Image.new("RGBA", (32, 128), (0, 0, 0, 0))
        draw = ImageDraw.Draw(hd_shirt)
        for d in range(4):
            draw.rectangle((0, d * 32 + 4, 31, d * 32 + 29), fill=(210, 140, 230, 255))

        self.assertEqual(compute_hd_scale("shirts", 32, 128), 1.0)
        self.assertEqual(compute_hd_scale("shirts", 16, 64), 2.0)

        with tempfile.TemporaryDirectory() as tmp:
            p_hd = Path(tmp) / "male.png"
            hd_shirt.save(p_hd)

            rec = recommend_clothing_config(p_hd)
            self.assertEqual(rec.clothing_type, "shirts")
            self.assertEqual(rec.slice_mode, "whole_item")
            self.assertEqual(rec.recommended_scale, 1.0)
            self.assertFalse(rec.default_can_be_dyed)

            # 整图单件切块与 FS 导出校验 Scale=1.0 & BodyPosition=(0,0)
            res_whole = slice_clothing_sheet(p_hd, clothing_type="shirts", slice_mode="whole_item")
            self.assertEqual(len(res_whole.slices), 1)
            self.assertEqual(res_whole.slices[0].scale, 1.0)

            fs_hd = write_fs_pack(
                res_whole.slices,
                clothing_type="shirts",
                output_root=Path(tmp) / "out",
                mod_name="male",
            )
            jdata = json.loads((fs_hd.item_dirs[0] / "shirt.json").read_text(encoding="utf-8"))
            for idx, key in enumerate(("FrontShirt", "RightShirt", "LeftShirt", "BackShirt")):
                m = jdata[key]
                self.assertEqual(m["Scale"], 1.0)
                self.assertEqual(m["BodyPosition"], {"X": 0, "Y": 0})
                self.assertEqual(m["ShirtSize"], {"Width": 32, "Length": 32})
                self.assertEqual(m["StartingPosition"], {"X": 0, "Y": idx * 32})
                self.assertTrue(m["DisableGrayscale"])

            # 若强行按 8×32 切分，必须触发防切碎预警
            res_shattered = slice_clothing_sheet(p_hd, clothing_type="shirts", slice_mode="preset")
            self.assertTrue(any("防切碎预警" in w for w in res_shattered.warnings))


class TestFashionSenseWriter(unittest.TestCase):
    def test_fs_shirts_hats_hairs_schema_against_wiki(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_root = Path(tmp)

            # 1. 上衣 (8×32 -> 4 方向各 8×8，默认 DisableGrayscale=True，可染色项为 False)
            shirt_sheet = Image.new("RGBA", (16, 32), (0, 0, 0, 0))
            _draw_filled_cell(shirt_sheet, 0, 0, 8, 32, (230, 100, 120, 255))
            _draw_filled_cell(shirt_sheet, 8, 0, 8, 32, (200, 200, 200, 255))
            s_res = slice_clothing_sheet(shirt_sheet, clothing_type="shirts", slice_mode="preset")
            s_res.slices[0].name = "Sakura Top"
            s_res.slices[1].name = "Dyeable Tee"
            s_res.slices[1].can_be_dyed = True

            fs_shirts = write_fs_pack(
                s_res.slices,
                clothing_type="shirts",
                output_root=out_root,
                mod_name="SpringShirts",
                author="Tester",
            )
            manifest = json.loads(fs_shirts.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["ContentPackFor"]["UniqueID"], FS_UNIQUE_ID)
            self.assertEqual(manifest["ContentPackFor"]["MinimumVersion"], FS_MINIMUM_VERSION)
            self.assertEqual(manifest["Description"].count(LOCAL_CONVERSION_NOTICE), 1)
            self.assertTrue(fs_shirts.report_path.exists())

            item0_json = json.loads((fs_shirts.item_dirs[0] / "shirt.json").read_text(encoding="utf-8"))
            self.assertTrue((fs_shirts.item_dirs[0] / "shirt.png").exists())
            self.assertEqual(item0_json["Format"], FS_FORMAT_VERSION)
            self.assertEqual(item0_json["Name"], "Sakura Top")
            for idx, key in enumerate(("FrontShirt", "RightShirt", "LeftShirt", "BackShirt")):
                model = item0_json[key]
                self.assertTrue(model["DisableGrayscale"])
                self.assertEqual(model["StartingPosition"], {"X": 0, "Y": idx * 8})
                self.assertEqual(model["BodyPosition"], {"X": 0, "Y": 0})
                self.assertEqual(model["ShirtSize"], {"Width": 8, "Length": 8})

            item1_json = json.loads((fs_shirts.item_dirs[1] / "shirt.json").read_text(encoding="utf-8"))
            self.assertFalse(item1_json["FrontShirt"]["DisableGrayscale"])

            # 2. 发型 (16×96 -> 3 方向竖排各 16×32，LeftHair 复用 Y=32 且 Flipped=True)
            hair_sheet = Image.new("RGBA", (16, 96), (0, 0, 0, 0))
            _draw_filled_cell(hair_sheet, 0, 0, 16, 96, (100, 60, 40, 255))
            h_res = slice_clothing_sheet(hair_sheet, clothing_type="hairs", slice_mode="preset")
            fs_hairs = write_fs_pack(
                h_res.slices,
                clothing_type="hairs",
                output_root=out_root,
                mod_name="CuteHairs",
            )
            hair_json = json.loads((fs_hairs.item_dirs[0] / "hair.json").read_text(encoding="utf-8"))
            self.assertTrue((fs_hairs.item_dirs[0] / "hair.png").exists())
            self.assertEqual(hair_json["FrontHair"]["StartingPosition"], {"X": 0, "Y": 0})
            self.assertEqual(hair_json["RightHair"]["StartingPosition"], {"X": 0, "Y": 32})
            self.assertEqual(hair_json["LeftHair"]["StartingPosition"], {"X": 0, "Y": 32})
            self.assertTrue(hair_json["LeftHair"]["Flipped"])
            self.assertEqual(hair_json["BackHair"]["StartingPosition"], {"X": 0, "Y": 64})
            self.assertEqual(hair_json["FrontHair"]["HeadPosition"], {"X": 0, "Y": 0})
            self.assertEqual(hair_json["FrontHair"]["HairSize"], {"Width": 16, "Length": 32})

            # 3. 帽子 (20×80 -> 4 方向各 20×20，HeadPosition={0,0}，HatSize={20,20})
            hat_sheet = Image.new("RGBA", (20, 80), (0, 0, 0, 0))
            _draw_filled_cell(hat_sheet, 0, 0, 20, 80, (240, 120, 180, 255))
            hat_res = slice_clothing_sheet(hat_sheet, clothing_type="hats", slice_mode="preset")
            fs_hats = write_fs_pack(
                hat_res.slices,
                clothing_type="hats",
                output_root=out_root,
                mod_name="RibbonHats",
            )
            hat_json = json.loads((fs_hats.item_dirs[0] / "hat.json").read_text(encoding="utf-8"))
            self.assertTrue((fs_hats.item_dirs[0] / "hat.png").exists())
            self.assertEqual(hat_json["FrontHat"]["HeadPosition"], {"X": 0, "Y": 0})
            self.assertEqual(hat_json["FrontHat"]["HatSize"], {"Width": 20, "Length": 20})
            self.assertEqual(hat_json["BackHat"]["StartingPosition"], {"X": 0, "Y": 60})

            # 4. 饰品与裤子
            acc_sheet = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
            _draw_filled_cell(acc_sheet, 0, 0, 16, 16)
            acc_res = slice_clothing_sheet(acc_sheet, clothing_type="accessories", slice_mode="preset")
            fs_acc = write_fs_pack(acc_res.slices, clothing_type="accessories", output_root=out_root, mod_name="AccPack")
            acc_json = json.loads((fs_acc.item_dirs[0] / "accessory.json").read_text(encoding="utf-8"))
            self.assertIn("HeadPosition", acc_json["FrontAccessory"])
            self.assertEqual(acc_json["FrontAccessory"]["AccessorySize"], {"Width": 16, "Length": 16})

            pants_sheet = Image.new("RGBA", (16, 32), (0, 0, 0, 0))
            _draw_filled_cell(pants_sheet, 0, 0, 16, 32)
            pants_res = slice_clothing_sheet(pants_sheet, clothing_type="pants", slice_mode="preset")
            fs_pants = write_fs_pack(pants_res.slices, clothing_type="pants", output_root=out_root, mod_name="PantsPack")
            pants_json = json.loads((fs_pants.item_dirs[0] / "pants.json").read_text(encoding="utf-8"))
            self.assertIn("BodyPosition", pants_json["FrontPants"])
            self.assertEqual(pants_json["FrontPants"]["PantsSize"], {"Width": 16, "Length": 32})


class TestCPClothingWriter(unittest.TestCase):
    def test_cp_shirts_additive_pack_and_dye_mask_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_root = Path(tmp)
            sheet = Image.new("RGBA", (16, 32), (0, 0, 0, 0))
            _draw_filled_cell(sheet, 0, 0, 8, 32, (255, 50, 80, 255))
            _draw_filled_cell(sheet, 8, 0, 8, 32, (180, 180, 180, 255))
            s_res = slice_clothing_sheet(sheet, clothing_type="shirts", slice_mode="preset")
            s_res.slices[0].name = "Red Cardigan"
            s_res.slices[0].can_be_dyed = False
            s_res.slices[1].name = "Plain Tee"
            s_res.slices[1].can_be_dyed = True

            cp_res = write_cp_clothing_pack(
                s_res.slices,
                clothing_type="shirts",
                output_root=out_root,
                mod_name="MyShirts",
                author="Tester",
            )
            manifest = json.loads(cp_res.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["ContentPackFor"]["UniqueID"], CP_UNIQUE_ID)
            self.assertEqual(manifest["Description"].count(LOCAL_CONVERSION_NOTICE), 1)

            content = json.loads(cp_res.content_path.read_text(encoding="utf-8"))
            self.assertEqual(content["Format"], "2.0.0")
            load_chg, edit_chg = content["Changes"]
            self.assertEqual(load_chg["Action"], "Load")
            self.assertEqual(load_chg["Target"], "Mods/{{ModId}}/Shirts")
            self.assertEqual(edit_chg["Action"], "EditData")
            self.assertEqual(edit_chg["Target"], "Data/Shirts")

            entries = edit_chg["Entries"]
            self.assertEqual(len(entries), 2)
            for key, entry in entries.items():
                # 严禁覆盖原版数字槽位
                self.assertTrue(key.startswith("{{ModId}}_Shirt_"))
                self.assertFalse(key.isdigit())
                self.assertEqual(entry["Texture"], "Mods/{{ModId}}/Shirts")
                for req_field in (
                    "Name", "DisplayName", "Description", "Price", "Texture",
                    "SpriteIndex", "DefaultColor", "CanBeDyed", "IsPrismatic",
                    "HasSleeves", "CanChooseDuringCharacterCustomization", "CustomFields",
                ):
                    self.assertIn(req_field, entry)

            self.assertFalse(entries["{{ModId}}_Shirt_001"]["CanBeDyed"])
            self.assertTrue(entries["{{ModId}}_Shirt_002"]["CanBeDyed"])

            # 校验拼出的 assets/shirts.png 为 256px 宽，且不可染色项右半边为全透明、可染色项右半边非空
            with Image.open(cp_res.texture_path) as out_img:
                self.assertEqual(out_img.width, SHIRT_SHEET_WIDTH)
                self.assertEqual(out_img.height, 32)
                arr = np.asarray(out_img)
                # 第 0 件右半边 (128..135) 全透明
                self.assertEqual(int(np.count_nonzero(arr[:, 128:136, 3])), 0)
                # 第 1 件右半边 (136..143) 非空
                self.assertGreater(int(np.count_nonzero(arr[:, 136:144, 3])), 0)

    def test_cp_hats_additive_pack_and_slash_sanitization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_root = Path(tmp)
            sheet = Image.new("RGBA", (40, 80), (0, 0, 0, 0))
            _draw_filled_cell(sheet, 0, 0, 20, 80, (200, 120, 220, 255))
            _draw_filled_cell(sheet, 20, 0, 20, 80, (120, 200, 220, 255))
            h_res = slice_clothing_sheet(sheet, clothing_type="hats", slice_mode="preset")
            h_res.slices[0].name = "Bow/Pink"  # 含斜杠，必须清理以防破坏 Data/Hats 字段数

            # 默认 hat_show_real_hair=True
            cp_res = write_cp_clothing_pack(
                h_res.slices,
                clothing_type="hats",
                output_root=out_root,
                mod_name="MyHats",
            )
            content = json.loads(cp_res.content_path.read_text(encoding="utf-8"))
            load_chg, edit_chg = content["Changes"]
            self.assertEqual(load_chg["Action"], "Load")
            self.assertEqual(load_chg["Target"], "Mods/{{ModId}}/Hats")

            edit_entries = edit_chg["Entries"]
            hat0_val = edit_entries["{{ModId}}_Hat_001"]
            parts = hat0_val.split("/")
            # 严格断言 Data/Hats 条目恰好 8 段，且第 8 段必须用反斜杠防止游戏截断为 "Mods"
            self.assertEqual(len(parts), 8)
            self.assertEqual(parts[0], "Bow-Pink")
            self.assertEqual(parts[2], "true")
            self.assertEqual(parts[3], "true")
            self.assertEqual(parts[6], "0")
            self.assertEqual(parts[7], r"Mods\{{ModId}}\Hats")

            # 测试关闭不压扁头发（hat_show_real_hair=False）
            cp_res_flat = write_cp_clothing_pack(
                h_res.slices,
                clothing_type="hats",
                output_root=out_root,
                mod_name="MyHatsFlat",
                hat_show_real_hair=False,
            )
            flat_content = json.loads(cp_res_flat.content_path.read_text(encoding="utf-8"))
            flat_parts = flat_content["Changes"][1]["Entries"]["{{ModId}}_Hat_001"].split("/")
            self.assertEqual(len(flat_parts), 8)
            self.assertEqual(flat_parts[2], "false")
            self.assertEqual(flat_parts[7], r"Mods\{{ModId}}\Hats")

            with Image.open(cp_res.texture_path) as out_img:
                self.assertEqual(out_img.width, HAT_SHEET_WIDTH)
                self.assertEqual(out_img.height, 80)

    def test_cp_blocks_oversized_and_unsupported_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_root = Path(tmp)

            # 超尺寸上衣 16×32 (> 8×32) 必须拦截，绝不静默裁切
            big_shirt = Image.new("RGBA", (16, 32), (200, 80, 80, 255))
            s_res = slice_clothing_sheet(
                big_shirt, clothing_type="shirts", slice_mode="cell_size", cell_width=16, cell_height=32
            )
            ok, msg = check_cp_compatibility("shirts", s_res.slices)
            self.assertFalse(ok)
            self.assertIn("FS", msg)
            with self.assertRaises(ValueError):
                write_cp_clothing_pack(s_res.slices, clothing_type="shirts", output_root=out_root, mod_name="BigShirt")

            # 超尺寸帽子 24×80 (> 20×80) 必须拦截
            big_hat = Image.new("RGBA", (24, 80), (80, 200, 80, 255))
            h_res = slice_clothing_sheet(
                big_hat, clothing_type="hats", slice_mode="cell_size", cell_width=24, cell_height=80
            )
            with self.assertRaises(ValueError):
                write_cp_clothing_pack(h_res.slices, clothing_type="hats", output_root=out_root, mod_name="BigHat")

            # 不支持类型（发型 / 裤子 / 饰品）明确拦截并引导 FS
            hair_img = Image.new("RGBA", (16, 96), (80, 80, 200, 255))
            for unsupported in ("hairs", "pants", "accessories"):
                res = slice_clothing_sheet(hair_img, clothing_type=unsupported, slice_mode="cell_size", cell_width=16, cell_height=32)  # type: ignore[arg-type]
                with self.assertRaises(ValueError) as ctx:
                    write_cp_clothing_pack(res.slices, clothing_type=unsupported, output_root=out_root, mod_name="BadCP")  # type: ignore[arg-type]
                self.assertIn("FS", str(ctx.exception))


class TestSafetyAndGuardrails(unittest.TestCase):
    def test_unique_pack_dir_increments_without_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1 = resolve_unique_pack_dir(root, "[FS] Demo")
            p1.mkdir()
            sentinel = p1 / "keep_me.txt"
            sentinel.write_text("safe", encoding="utf-8")

            p2 = resolve_unique_pack_dir(root, "[FS] Demo")
            self.assertEqual(p2.name, "[FS] Demo_2")
            p2.mkdir()

            p3 = resolve_unique_pack_dir(root, "[FS] Demo")
            self.assertEqual(p3.name, "[FS] Demo_3")
            # 原目录和哨兵文件必须毫发无损
            self.assertTrue(sentinel.exists())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "safe")

    def test_append_local_notice_single_copy(self) -> None:
        once = append_local_notice("Hello pack")
        twice = append_local_notice(once)
        self.assertEqual(once.count(LOCAL_CONVERSION_NOTICE), 1)
        self.assertEqual(twice.count(LOCAL_CONVERSION_NOTICE), 1)
        self.assertEqual(once, twice)

    def test_sanitize_id_token_cjk_deterministic_md5(self) -> None:
        ko_name = "(샘플) 헤어 스타일"
        zh_name = "春日甜心发型包"
        expected_ko = f"ClothingPack_{hashlib.md5(ko_name.encode('utf-8')).hexdigest()[:8]}"
        expected_zh = f"ClothingPack_{hashlib.md5(zh_name.encode('utf-8')).hexdigest()[:8]}"
        self.assertEqual(sanitize_id_token(ko_name, "ClothingPack"), expected_ko)
        self.assertEqual(sanitize_id_token(ko_name, "ClothingPack"), expected_ko)
        self.assertEqual(sanitize_id_token(zh_name, "ClothingPack"), expected_zh)
        self.assertNotEqual(expected_ko, expected_zh)

    def test_no_rmtree_and_no_windnd_in_src(self) -> None:
        import ast

        src_dir = PROJECT_ROOT / "src"
        for py_file in src_dir.glob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotEqual(alias.name, "windnd", f"禁止在 {py_file.name} 中导入 windnd")
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotEqual(node.module, "windnd", f"禁止在 {py_file.name} 中导入 windnd")
                    for alias in node.names:
                        self.assertNotEqual(alias.name, "rmtree", f"禁止在 {py_file.name} 中导入 rmtree")
                elif isinstance(node, ast.Attribute):
                    self.assertNotEqual(node.attr, "rmtree", f"禁止在 {py_file.name} 中调用 rmtree")
                elif isinstance(node, ast.Name):
                    self.assertNotEqual(node.id, "rmtree", f"禁止在 {py_file.name} 中引用 rmtree")


class TestGUIHeadlessSmoke(unittest.TestCase):
    def test_gui_smoke_load_paginate_and_export(self) -> None:
        import tkinter as tk
        from src.gui import ClothingPackagerApp, create_root_window

        try:
            root = create_root_window()
        except tk.TclError as exc:
            self.skipTest(f"当前无图形显示环境，跳过 Tk 冒烟：{exc}")
            return

        root.withdraw()
        try:
            app = ClothingPackagerApp(root)
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                # 造一张 48 件标准上衣的大图 (128×96 = 16×3 = 48 件)，测试分页渲染 (40 + 8)
                big_sheet = Image.new("RGBA", (128, 96), (0, 0, 0, 0))
                for r in range(3):
                    for c in range(16):
                        _draw_filled_cell(big_sheet, c * 8, r * 32, 8, 32, (40 + c * 10, 80 + r * 40, 180, 255))
                png_path = tmp_path / "shirts_test_48.png"
                big_sheet.save(png_path)

                app.load_image_file(png_path)
                root.update_idletasks()
                self.assertEqual(len(app.slices), 48)
                self.assertEqual(app._total_pages(), 2)
                app._next_page()
                self.assertEqual(app.current_page, 2)

                # 测试切到发型时自动灰掉 CP 并锁定 FS，且隐藏帽子选项、禁用上衣左半开关
                app.export_format_var.set("both")
                app.clothing_type_var.set("hairs")
                app._sync_cp_export_state()
                self.assertEqual(app.export_format_var.get(), "fs")
                self.assertEqual(str(app.rb_cp["state"]), "disabled")
                self.assertEqual(str(app.chk_shirts_left_half["state"]), "disabled")

                # 测试切到帽子时显示「CP 帽子不压扁头发」且默认勾选
                app.clothing_type_var.set("hats")
                app._sync_cp_export_state()
                self.assertTrue(app.hat_show_real_hair_var.get())
                self.assertEqual(str(app.chk_hat_show_real_hair["state"]), "normal")

                # 测试 256 宽带灰度右半染色区的上衣表自动勾选左半切块
                sheet256 = Image.new("RGBA", (256, 32), (0, 0, 0, 0))
                _draw_filled_cell(sheet256, 0, 0, 8, 32, (220, 60, 80, 255))
                _draw_filled_cell(sheet256, 128, 0, 8, 32, (190, 190, 190, 255))
                p256 = tmp_path / "shirts_256.png"
                sheet256.save(p256)
                app.load_image_file(p256)
                self.assertTrue(app.shirts_left_half_var.get())
                self.assertEqual(len(app.slices), 1)

                # 测试预览区滚轮绑定/解绑不报错
                app._bind_preview_mousewheel()
                app._unbind_preview_mousewheel()

                # 测试高清单件自动切到 whole_item + Scale=1.0
                hd_img = Image.new("RGBA", (32, 128), (0, 0, 0, 0))
                d_hd = ImageDraw.Draw(hd_img)
                for d in range(4):
                    d_hd.rectangle((0, d * 32 + 4, 31, d * 32 + 29), fill=(210, 140, 230, 255))
                p_hd = tmp_path / "hd_male.png"
                hd_img.save(p_hd)
                app.load_image_file(p_hd)
                self.assertEqual(app.slice_mode_var.get(), "whole_item")
                self.assertEqual(len(app.slices), 1)
                self.assertEqual(app.slices[0].scale, 1.0)
                self.assertEqual((app.offset_x_var.get(), app.offset_y_var.get()), ("0", "0"))

                # 切回 48 件上衣并测试 FS + CP 同时导出
                app.load_image_file(png_path)
                app.export_format_var.set("both")
                app.output_dir_var.set(str(tmp_path / "out"))
                created = app.export_packs()
                self.assertEqual(len(created), 2)
                self.assertTrue((created[0] / "manifest.json").exists())
                self.assertTrue((created[1] / "content.json").exists())
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
