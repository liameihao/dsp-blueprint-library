"""命令行文件保护、工厂蓝图往返和批量导入。"""

import datetime
import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dspbp import Blueprint, BlueprintError, Building, md5f
from dspbp.cli import main as blueprint_cli
from dspbp.scanner import scan_one
from dspm.bpcheck import inspect_blueprint_text
from dspm.cli import main as library_cli
from dspm.store import Store

FIX = Path(__file__).parent / "fixtures"


class CodecTest(unittest.TestCase):
    def test_shift_uses_original_coordinates_for_implicit_anchors(self):
        b = Building(x=1, y=2, z=3, y2=9)
        b.shift(10, -2, 4)
        self.assertEqual((b.x, b.y, b.z), (11, 0, 7))
        self.assertEqual((b.x2, b.y2, b.z2), (11, 7, 7))

    def test_preserve_fixture_headers_including_timestamp_ticks(self):
        for n in (1, 2, 3):
            src = (FIX / f"blueprint{n}.txt").read_text(encoding="utf-8")
            bp = Blueprint.parse(src)
            rendered = bp.serialize()
            self.assertEqual(rendered.partition('"')[0], src.partition('"')[0])
            self.assertEqual(Blueprint.parse(rendered).build_data(), bp.build_data())

    def test_v1_metadata_survives_edit(self):
        code = Blueprint(raw_header_version="1", long_desc="描述").serialize()
        self.assertEqual(Blueprint.parse(code).long_desc, "描述")
        head, _, body = code.partition('"')
        parts = head.split(",")
        parts[11:14] = ["A%2FB", "v2", "opaque%2Cvalue"]
        parts.extend(["other", ""])
        text = ",".join(parts) + '"' + body.rpartition('"')[0]
        bp = Blueprint.parse(text + '"' + md5f(text.encode()))
        bp.long_desc = "更新,描述"
        bp.timestamp += datetime.timedelta(microseconds=1)
        updated = bp.serialize()
        fields = updated.partition('"')[0].split(",")
        self.assertEqual(fields[11:14], parts[11:14])
        self.assertEqual(fields[15:], parts[15:])
        self.assertEqual(int(fields[8]), int(parts[8]) + 10)
        self.assertEqual(inspect_blueprint_text(updated)["declared_author"], "A/B")
        self.assertEqual(Blueprint.parse(updated).long_desc, bp.long_desc)

    def test_empty_descriptions_with_bom(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "empty.txt"
            p.write_text(Blueprint().serialize(), encoding="utf-8-sig")
            self.assertEqual(Blueprint.read_file(p).short_desc, "")
            self.assertEqual(inspect_blueprint_text(p.read_text(encoding="utf-8"))["long_desc"], "")
            self.assertEqual(scan_one(str(p), td).name, "")

    def test_write_file_preserves_original_on_encoding_or_replace_error(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "original.txt"
            original = (FIX / "blueprint1.txt").read_bytes()
            path.write_bytes(original)
            with self.assertRaises(BlueprintError):
                Blueprint(icons=[1]).write_file(path)
            self.assertEqual(path.read_bytes(), original)
            edited = Blueprint.read_file(path)
            edited.short_desc = "新版"
            with patch.object(Path, "replace", side_effect=PermissionError("目标正被占用")):
                with self.assertRaises(PermissionError):
                    edited.write_file(path)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])
            edited.write_file(path)
            self.assertEqual(Blueprint.read_file(path).short_desc, "新版")


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "collection.txt"
        self.src.mkdir()
        self.data = self.root / "data"
        self.stdout = io.StringIO()
        outputs = ExitStack()
        self.addCleanup(outputs.close)
        outputs.enter_context(redirect_stdout(self.stdout))
        outputs.enter_context(redirect_stderr(io.StringIO()))

    def test_roundtrip_detects_header_only_change(self):
        path = FIX / "blueprint3.txt"
        args = ["roundtrip", str(path)]
        self.assertEqual(blueprint_cli(args), 0)
        bp = Blueprint.read_file(path)
        bp.long_desc = "模拟头部变化"
        with patch.object(Blueprint, "serialize", return_value=bp.serialize()):
            self.assertEqual(blueprint_cli(args), 1)

    def test_roundtrip_checks_source_bytes_even_when_build_data_loses_fields(self):
        # 模拟重建数据时丢弃建筑。比较两次 build_data() 会误报通过。
        with patch.object(Blueprint, "build_data", return_value=Blueprint().build_data()):
            self.assertEqual(blueprint_cli(["roundtrip", str(FIX / "blueprint1.txt")]), 1)

    def test_roundtrip_and_shift_keep_unparsed_data_tail(self):
        src = self.src / "extra.txt"
        bp = Blueprint.read_file(FIX / "blueprint1.txt")
        original = bp.build_data() + b"\x00EXT\xff"
        with patch.object(bp, "build_data", return_value=original):
            src.write_text(bp.serialize(), encoding="utf-8")
        self.assertEqual(Blueprint.read_file(src).build_data(), original)
        self.assertEqual(blueprint_cli(["roundtrip", str(src)]), 0)
        self.assertEqual(blueprint_cli(["shift", str(src), "--dx", "2"]), 0)
        shifted = Blueprint.read_file(self.src / "extra_shifted.txt")
        self.assertEqual(shifted.raw_data_tail, b"\x00EXT\xff")
        self.assertAlmostEqual(shifted.buildings[0].x, bp.buildings[0].x + 2, places=5)

    def test_shift_keeps_source_and_existing_targets(self):
        original = (FIX / "blueprint1.txt").read_bytes()
        for name in ("a.TXT", "b", "c.txt"):
            src = self.src / name
            src.write_bytes(original)
            out = self.src / f"{src.stem}_shifted.txt"
            args = ["shift", str(src), "--dx", "2"]
            self.assertEqual(blueprint_cli(args), 0)
            self.assertAlmostEqual(Blueprint.read_file(out).buildings[0].x,
                                   Blueprint.read_file(src).buildings[0].x + 2, places=5)
            out.write_bytes(b"existing")
            self.assertEqual(blueprint_cli(args), 1)
            self.assertEqual(blueprint_cli(args + ["--out", str(src)]), 1)
            self.assertEqual(out.read_bytes(), b"existing")
            self.assertEqual(src.read_bytes(), original)

    def test_import_keeps_categories_and_reports_partial_failure(self):
        store = Store(self.data / "dspm.db")
        uid = store.create_user("admin", "unused", "管理员", role="admin")
        for folder, name in (("入门/发电", "blueprint1.txt"), ("DysonBluePrint/单层", "blueprint_dyson.txt")):
            dst = self.src / folder / name
            dst.parent.mkdir(parents=True)
            dst.write_text((FIX / name).read_text(encoding="utf-8"), encoding="utf-8-sig")
        bad = self.src / "bad.txt"
        bad.write_text("BLUEPRINT:bad", encoding="utf-8")
        args = ["import-dir", str(self.src), "--data-dir", str(self.data)]
        self.assertEqual(library_cli(args + ["--author", "unknown"]), 2)
        self.assertFalse(store.list_blueprints()["items"])
        self.assertEqual(library_cli(args), 1)
        self.assertEqual(json.loads(self.stdout.getvalue())["invalid"], 1)
        items = store.list_blueprints()["items"]
        self.assertEqual({b["category_path"] for b in items}, {"入门/发电", "单层"})
        self.assertEqual({b["author_id"] for b in items}, {uid})
        bad.unlink()
        self.assertEqual(library_cli(args + ["--author", "admin"]), 0)
