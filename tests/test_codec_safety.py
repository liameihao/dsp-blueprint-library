"""仅用小样例检查蓝图解析、文件读取上限和失败后的数据保全。"""

import base64
import gzip
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dspbp import Blueprint, BlueprintError, Building, cli, codec
from dspbp.packer import pack
from dspbp.scanner import main as scan_cli, scan_one
from dspm import paths
from dspm.bpcheck import BlueprintTextError, inspect_blueprint_text, inspect_dyson_text
from dspm.importer import backfill_category_paths, import_directory
from dspm.originals import read_original
from dspm.store import Store
from tests.original_samples import original_sample


def with_body(data):
    bp = Blueprint()
    with patch.object(bp, "build_data", return_value=data):
        return bp.serialize()


class CodecSafetyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_truncation_and_invalid_metadata_use_domain_errors(self):
        bp = Blueprint(buildings=[Building(parameters=[10, 20])])
        raw = bp.build_data()
        for text in ("BLUEPRINT:invalid", Blueprint(layout="bad").serialize(),
                     Blueprint(buildings=[Building(yaw=float("inf"))]).serialize(),
                     with_body(raw[:10]), with_body(raw[:32]), with_body(raw[:-10]), with_body(raw[:-1])):
            with self.subTest(text=text[:20]):
                with self.assertRaises(BlueprintError):
                    Blueprint.parse(text)
                with self.assertRaises(BlueprintTextError):
                    inspect_blueprint_text(text)

    def test_bad_file_does_not_interrupt_batch_import(self):
        folder = self.root / "样例"
        folder.mkdir()
        (folder / "1.txt").write_text(with_body(b"short"), encoding="utf-8")
        (folder / "2.txt").write_bytes(original_sample()[1])
        store = Store(self.root / "data" / "dspm.db")
        report = import_directory(store, self.root / "data" / "uploads", folder)
        self.assertEqual((report["invalid"], report["imported"]), (1, 1))
        self.assertEqual(report["errors"][0]["file"], "1.txt")

    def test_uncompressed_limit_enforced_for_factory_future_and_dyson_data(self):
        # 用小上限测试边界，避免在测试中实际创建大文件。
        size = len(Blueprint().build_data())
        dyson = original_sample("dyson_sphere")[1].decode()
        with patch.object(codec, "MAX_DATA_BYTES", size):
            self.assertEqual(inspect_blueprint_text(Blueprint().serialize())["buildings"], 0)
            for version in (1, 2):
                bp = Blueprint(data_version=version, raw_data_tail=b"+")
                with self.assertRaisesRegex(BlueprintTextError, "上限"):
                    inspect_blueprint_text(bp.serialize())
            with self.assertRaisesRegex(BlueprintTextError, "上限"):
                inspect_dyson_text(dyson)

    def test_record_limit_applies_when_expanding_buildings_and_parameters(self):
        text = Blueprint(buildings=[Building(parameters=[0] * 100)]).serialize()
        with patch.object(codec, "MAX_TEXT_BYTES", len(text.encode())):
            with self.assertRaisesRegex(BlueprintError, "展开上限"):
                Blueprint.parse(text)

    def test_invalid_payload_errors_and_line_wrapping(self):
        compressed = gzip.compress(b"test")
        encoded = base64.b64encode(compressed).decode()
        self.assertEqual(codec.decode_payload(encoded[:4] + "\r\n" + encoded[4:]), b"test")
        for text in ("不是数据", encoded + "!", base64.b64encode(compressed[:-4]).decode()):
            with self.assertRaises(BlueprintError):
                codec.decode_payload(text)

    def test_newer_data_version_retains_metadata(self):
        text = Blueprint(data_version=2, short_desc="兼容", long_desc="附加数据",
                         raw_data_tail=b"opaque").serialize()
        result = inspect_blueprint_text(text)
        self.assertEqual((result["data_version"], result["short_desc"], result["long_desc"]), (2, "兼容", "附加数据"))
        self.assertEqual(result["text"], text)
        with self.assertRaises(BlueprintError):
            Blueprint.parse(text)

    def test_file_limit_applies_before_import_and_scan(self):
        folder = self.root / "样例"
        folder.mkdir()
        source = folder / "1.txt"
        source.write_bytes(original_sample()[1])
        (folder / "2.mecha").write_bytes(original_sample("mecha")[1])
        with patch.object(codec, "MAX_TEXT_BYTES", 100):
            with self.assertRaisesRegex(BlueprintError, "上限"):
                Blueprint.read_file(source)
            self.assertIsNone(scan_one(str(source), str(folder)))
            report = import_directory(Store(self.root / "db"), self.root / "uploads", folder)
            self.assertEqual(report["invalid"], 2)
            self.assertFalse((self.root / "uploads").exists())

    def test_original_limit_reports_file_and_keeps_content(self):
        fp, data = original_sample()
        path = self.root / (fp + ".txt")
        path.write_bytes(data)
        with patch.object(codec, "MAX_TEXT_BYTES", len(data) - 1):
            with self.assertRaisesRegex(OSError, fp + ".*上限"):
                read_original(self.root, {"fingerprint": fp})
        self.assertEqual(path.read_bytes(), data)

    def test_invalid_shift_leaves_no_output(self):
        path = self.root / "source.txt"
        data = original_sample()[1]
        path.write_bytes(data)
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertNotEqual(cli.main(["shift", str(path), "--dx", "nan"]), 0)
            with patch.object(paths, "publish_new_file", side_effect=OSError("保存失败")):
                self.assertNotEqual(cli.main(["shift", str(path), "--dx", "1"]), 0)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_scanner_rejects_incomplete_or_inconsistent_files(self):
        path = self.root / "copy.txt"
        for data in (b"BLUEPRINT:unfinished", original_sample()[1].replace(b"BLUEPRINT:0,22", b"BLUEPRINT:0,21")):
            path.write_bytes(data)
            self.assertIsNone(scan_one(str(path), str(self.root)))

    def test_scan_cli_preserves_source_and_previous_index_on_error(self):
        data = original_sample()[1]
        source = self.root / "图.txt"
        source.write_bytes(data)
        index = self.root / "index.json"
        index.write_bytes(b"old")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(scan_cli(["scan", str(self.root), str(source)]), 1)
            self.assertEqual(scan_cli(["scan", str(self.root / "缺失"), str(index)]), 1)
            self.assertEqual(source.read_bytes(), data)
            self.assertEqual(index.read_bytes(), b"old")
            self.assertEqual(scan_cli(["scan", str(self.root), str(index)]), 0)
            self.assertIn(original_sample()[0].encode(), index.read_bytes())

    def test_backfill_only_uses_intact_source(self):
        fp, data = original_sample()
        source = self.root / "样例"
        (source / "B").mkdir(parents=True)
        (source / "B" / "correct.txt").write_bytes(data)
        store = Store(self.root / "db")
        import_directory(store, self.root / "uploads", source)
        (source / "A").mkdir()
        (source / "A" / "broken.txt").write_bytes(data.replace(b"BLUEPRINT:0,22", b"BLUEPRINT:0,21"))
        self.assertEqual(backfill_category_paths(store, source / "A")["updated"], 0)
        self.assertEqual(backfill_category_paths(store, source)["updated"], 1)
        self.assertEqual(store.find_by_fingerprint(fp)["category_path"], "B")

    def test_pack_checks_existing_files_before_replacing_manifest(self):
        fp, data = original_sample()
        source, out = self.root / "样例", self.root / "发布"
        source.mkdir()
        (source / "original.txt").write_bytes(data)
        (out / "blueprints").mkdir(parents=True)
        target = out / "blueprints" / (fp + ".txt")
        manifest = out / "manifest.json"
        target.write_bytes(b"keep")
        manifest.write_bytes(b"old")
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(OSError):
                pack(str(source), str(out), 1)
            self.assertEqual(manifest.read_bytes(), b"old")
            self.assertEqual(target.read_bytes(), b"keep")
            target.rename(out / "saved")
            self.assertEqual(pack(str(source), str(out), 1)["count"], 1)
            self.assertEqual(target.read_bytes(), data)
            self.assertNotIn(b"source_path", manifest.read_bytes())
