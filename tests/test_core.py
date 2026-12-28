import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from PIL import Image

from core import ExifToolService, TAG_VALUE, TagResult, collect_media, copy_without_overwrite, export_tagged_copies_batch, export_tagged_copy, remove_source_after_verified_export, rename_tagged_file


class CollectMediaTests(unittest.TestCase):
    def test_collects_supported_files_recursively_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / "nested"
            nested.mkdir()
            photo = root / "A.JPG"
            video = nested / "clip.mp4"
            ignored = root / "notes.txt"
            also_ignored = [root / "image.gif", root / "design.psd", root / "document.pdf", root / "clip.webm"]
            for path in (photo, video, ignored, *also_ignored):
                path.write_bytes(b"test")
            found = collect_media([root, photo])
            self.assertEqual(found, sorted([photo.resolve(), video.resolve()], key=lambda p: str(p).casefold()))

    def test_copy_never_overwrites_source_or_existing_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source_dir = root / "source"; target_dir = root / "target"
            source_dir.mkdir(); target_dir.mkdir()
            source = source_dir / "photo.jpg"; source.write_bytes(b"original")
            existing = target_dir / "photo_AI.jpg"; existing.write_bytes(b"existing")
            exported = copy_without_overwrite(source, target_dir)
            self.assertEqual(source.read_bytes(), b"original")
            self.assertEqual(existing.read_bytes(), b"existing")
            self.assertEqual(exported.name, "photo_AI (1).jpg")
            self.assertEqual(exported.read_bytes(), b"original")

    def test_image_copy_retains_original_suffix_without_recoding(self):
        with BytesIO() as png_io, BytesIO() as jpeg_io:
            Image.new("RGBA", (8, 8), (20, 128, 230, 80)).save(png_io, format="PNG")
            Image.new("RGB", (8, 8), (20, 128, 230)).save(jpeg_io, format="JPEG")
            png, jpeg = png_io.getvalue(), jpeg_io.getvalue()
        cases = (
            ("1.png", jpeg, "1_AI.png"),
            ("2.jpeg", png, "2_AI.jpeg"),
            ("3.PNG", png, "3_AI.PNG"),
            ("4.jpeg", jpeg, "4_AI.jpeg"),
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, data, expected in cases:
                with self.subTest(name=name):
                    source = root / name
                    source.write_bytes(data)
                    exported = copy_without_overwrite(source, root)
                    self.assertEqual(exported.name, expected)
                    self.assertEqual(exported.read_bytes(), data)
                    self.assertEqual(source.read_bytes(), data)
                    with Image.open(exported) as opened:
                        self.assertEqual(opened.format, "PNG" if data == png else "JPEG")

    def test_source_read_failure_does_not_delete_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "locked.png"
            source.write_bytes(b"original")
            existing = root / "locked_AI.png"
            existing.write_bytes(b"previous export")
            original_open = Path.open

            def open_path(path, *args, **kwargs):
                if path == source:
                    raise PermissionError("sharing violation")
                return original_open(path, *args, **kwargs)

            with patch.object(Path, "open", open_path), patch("core.time.sleep"):
                with self.assertRaises(PermissionError):
                    copy_without_overwrite(source, root)
            self.assertEqual(existing.read_bytes(), b"previous export")
            self.assertEqual(source.read_bytes(), b"original")

    def test_source_is_removed_only_after_verified_export_exists(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "原图.jpg"
            exported = root / "原图_AI.jpg"
            source.write_bytes(b"source")
            exported.write_bytes(b"tagged-copy")
            result = remove_source_after_verified_export(
                source, exported, TagResult(exported, True, "标签已验证"), source_before=source.lstat()
            )
            self.assertTrue(result.success)
            self.assertIn("直接删除", result.message)
            self.assertFalse(source.exists())
            self.assertEqual(exported.read_bytes(), b"tagged-copy")

    def test_source_is_preserved_when_export_is_missing_or_failed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "原图.jpg"
            source.write_bytes(b"source")
            missing = root / "原图_AI.jpg"
            result = remove_source_after_verified_export(
                source, missing, TagResult(missing, True, "标签已验证"), source_before=source.lstat()
            )
            self.assertFalse(result.success)
            self.assertTrue(source.exists())
            missing.write_bytes(b"unverified")
            failed = remove_source_after_verified_export(
                source, missing, TagResult(missing, False, "验证失败"), source_before=source.lstat()
            )
            self.assertFalse(failed.success)
            self.assertTrue(source.exists())

    def test_skipped_changed_or_same_file_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.jpg"
            source.write_bytes(b"source")
            before = source.lstat()
            for output in (None, source):
                remove_source_after_verified_export(
                    source, output, TagResult(source, True, "已有标签"), source_before=before
                )
                self.assertEqual(source.read_bytes(), b"source")
            exported = Path(folder) / "source_AI.jpg"
            exported.write_bytes(b"verified")
            source.write_bytes(b"new edit")
            result = remove_source_after_verified_export(
                source, exported, TagResult(exported, True, "标签已验证"), source_before=before
            )
            self.assertFalse(result.success)
            self.assertEqual(source.read_bytes(), b"new edit")

    def test_delete_failure_preserves_source_and_reports_incomplete_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "原图.jpg"
            exported = root / "原图_AI.jpg"
            source.write_bytes(b"source")
            exported.write_bytes(b"tagged-copy")
            with patch.object(Path, "unlink", side_effect=OSError("delete unavailable")):
                result = remove_source_after_verified_export(
                    source, exported, TagResult(exported, True, "标签已验证"), source_before=source.lstat()
                )
            self.assertFalse(result.success)
            self.assertIn("未完成替换", result.message)
            self.assertEqual(source.read_bytes(), b"source")
            self.assertTrue(exported.exists())

    def test_delete_retries_short_lived_file_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "被占用原图.jpg"
            exported = root / "被占用原图_AI.jpg"
            source.write_bytes(b"source")
            exported.write_bytes(b"tagged-copy")

            unlink = Path.unlink
            lock = PermissionError("file is being used by another process")
            attempts = iter((lock, lock, None))

            def delete_attempt(path):
                error = next(attempts)
                if error is not None:
                    raise error
                unlink(path)

            with patch.object(Path, "unlink", autospec=True, side_effect=delete_attempt) as delete, patch(
                "core.time.sleep"
            ) as sleep:
                result = remove_source_after_verified_export(
                    source, exported, TagResult(exported, True, "标签已验证"), source_before=source.lstat()
                )
            self.assertTrue(result.success)
            self.assertEqual(delete.call_count, 3)
            self.assertEqual(sleep.call_count, 2)


    def test_delete_retry_stops_if_verified_copy_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.png"
            exported = Path(folder) / "source_AI.png"
            source.write_bytes(b"original")
            exported.write_bytes(b"tagged")
            with patch.object(Path, "unlink", side_effect=PermissionError()) as delete, patch(
                "core.time.sleep", side_effect=lambda _: exported.write_bytes(b"changed")
            ):
                result = remove_source_after_verified_export(
                    source, exported, TagResult(exported, True, "标签已验证"), source_before=source.lstat()
                )
            self.assertFalse(result.success)
            self.assertEqual(delete.call_count, 1)
            self.assertEqual(source.read_bytes(), b"original")


class ServiceTests(unittest.TestCase):
    def test_mismatched_image_keeps_suffix_and_deletes_source_after_verification(self):
        service = ExifToolService(Path("exiftool.exe"))
        jpeg = b"\xff\xd8\xff\xe0sample"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "1.png"
            source.write_bytes(jpeg)
            existing = root / "1_AI.png"
            existing.write_bytes(b"existing")
            expected = root / "1_AI (1).png"

            def fake_write(args):
                path = Path(args[-1])
                if path == expected:
                    return CompletedProcess(args, 1, "", "Not a valid PNG")
                self.assertEqual(path.suffix, ".jpg")
                self.assertEqual(path.read_bytes(), jpeg)
                path.write_bytes(jpeg + b"tag")
                return CompletedProcess(args, 0, "updated", "")

            with patch.object(service, "_read_subject", side_effect=[
                (True, [], ""), (True, [TAG_VALUE], "")
            ]), patch.object(service, "_run", side_effect=fake_write) as write:
                exported, result = export_tagged_copy(service, source, root)
            self.assertEqual(write.call_count, 2)
            self.assertTrue(result.success)
            self.assertEqual(source.read_bytes(), jpeg)
            result = remove_source_after_verified_export(
                source, exported, result, source_before=source.lstat()
            )
            self.assertTrue(result.success)
            self.assertEqual(exported, expected)
            self.assertEqual(expected.read_bytes(), jpeg + b"tag")
            self.assertEqual(existing.read_bytes(), b"existing")
            self.assertFalse(source.exists())
            self.assertFalse(list(root.glob(".tagger-*")))

    def test_batch_retains_original_suffix_when_exporting(self):
        service = ExifToolService(Path("exiftool.exe"))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "1.png"
            source.write_bytes(b"\xff\xd8\xff\xe0sample")
            expected = root / "1_AI.png"
            with patch.object(service, "read_subjects", return_value={str(source).casefold(): (True, [], "")}), patch.object(
                service, "ensure_subject_batch",
                return_value={str(expected).casefold(): TagResult(expected, True, "标签已验证")},
            ) as write:
                self.assertEqual(export_tagged_copies_batch(service, [source])[0][1], expected)
                write.assert_called_once_with([expected], keep_backup=False)

    def test_mismatched_image_verification_failure_leaves_only_source(self):
        service = ExifToolService(Path("exiftool.exe"))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "1.png"
            jpeg = b"\xff\xd8\xff\xe0sample"
            source.write_bytes(jpeg)
            with patch.object(service, "_read_subject", return_value=(True, [], "")), patch.object(
                service, "_run", side_effect=[
                    CompletedProcess([], 1, "", "Not a valid PNG"),
                    CompletedProcess([], 0, "updated", ""),
                ]
            ):
                exported, result = export_tagged_copy(service, source, root)
            self.assertIsNone(exported)
            self.assertFalse(result.success)
            self.assertEqual(source.read_bytes(), jpeg)
            self.assertEqual(list(root.iterdir()), [source])

    def test_undo_can_write_to_mismatched_suffix(self):
        service = ExifToolService(Path("exiftool.exe"))
        with tempfile.TemporaryDirectory() as folder:
            exported = Path(folder) / "1_AI.png"
            jpeg = b"\xff\xd8\xff\xe0sample"
            exported.write_bytes(jpeg + b"tag")

            def fake_write(args):
                path = Path(args[-1])
                if path == exported:
                    return CompletedProcess(args, 1, "", "Not a valid PNG")
                self.assertEqual(path.suffix, ".jpg")
                path.write_bytes(jpeg)
                return CompletedProcess(args, 0, "updated", "")

            with patch.object(service, "_run", side_effect=fake_write), patch.object(
                service, "_read_tag_fields", return_value=(True, ["other-keyword"], [], "")
            ), patch.object(
                service, "read_subjects",
                return_value={str(exported).casefold(): (True, [TAG_VALUE], "")},
            ):
                result = service.remove_target_subjects_batch([exported])[str(exported).casefold()]
            self.assertTrue(result.success)
            self.assertEqual(result.path, exported)
            self.assertEqual(exported.read_bytes(), jpeg)

    def test_individual_tagging_retries_transient_lock(self):
        service = ExifToolService(Path("exiftool.exe"))
        locked = TagResult(Path("demo.jpg"), False, "file is being used by another process")
        success = TagResult(Path("demo.jpg"), True, "标签已验证")
        with patch.object(service, "_ensure_subject_once", side_effect=[locked, locked, success]) as attempt, patch(
            "core.time.sleep"
        ) as sleep:
            result = service.ensure_subject(Path("demo.jpg"), keep_backup=False)
        self.assertTrue(result.success)
        self.assertEqual(attempt.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_removes_only_target_subject_and_verifies(self):
        service = ExifToolService(Path("exiftool.exe"))
        completed = type("Result", (), {"returncode": 0, "stdout": "updated", "stderr": ""})()
        with patch.object(service, "_run", return_value=completed) as run, patch.object(
            service, "_read_tag_fields", return_value=(True, ["other-keyword"], [], "")
        ):
            result = service.remove_target_subject(Path("demo.jpg"))
        self.assertTrue(result.success)
        arguments = run.call_args.args[0]
        self.assertIn(f"-XMP-dc:Subject-={TAG_VALUE}", arguments)
        self.assertNotIn(f"-XMP-dc:Subject+={TAG_VALUE}", arguments)
        self.assertIn("其他关键词已保留", result.message)

    def test_mp4_writes_windows_category_with_required_trailing_semicolon(self):
        service = ExifToolService(Path("exiftool.exe"))
        completed = type("Result", (), {"returncode": 0, "stdout": "updated", "stderr": ""})()
        with patch.object(service, "_run", return_value=completed) as run, patch.object(
            service,
            "_read_tag_fields",
            side_effect=[
                (True, [], ["existing"], ""),
                (True, [TAG_VALUE], ["existing", TAG_VALUE], ""),
            ],
        ):
            result = service.ensure_subject(Path("demo.mp4"), keep_backup=False)
        self.assertTrue(result.success)
        arguments = run.call_args.args[0]
        self.assertIn(
            f"-Microsoft:Category=existing;{TAG_VALUE};", arguments
        )
        self.assertIn(f"-XMP-dc:Subject+={TAG_VALUE}", arguments)
        self.assertIn(f"-Keys:Keywords+={TAG_VALUE}", arguments)

    def test_mp4_xmp_only_is_not_considered_fully_tagged(self):
        service = ExifToolService(Path("exiftool.exe"))
        with patch.object(
            service,
            "_read_tag_fields",
            return_value=(True, [TAG_VALUE], [], ""),
        ):
            readable, values, detail = service._read_subject(Path("legacy.mp4"))
        self.assertTrue(readable)
        self.assertEqual(values, [])
        self.assertEqual(detail, "")

    def test_batch_removes_target_subject_with_one_write_and_one_verification(self):
        service = ExifToolService(Path("exiftool.exe"))
        paths = [Path("中文甲_AI.jpg"), Path("中文乙_AI.png")]
        completed = type("Result", (), {"returncode": 0, "stdout": "updated", "stderr": ""})()
        verified = {
            str(path).casefold(): (True, ["other-keyword"], "") for path in paths
        }
        with patch.object(service, "_run", return_value=completed) as run, patch.object(
            service, "read_subjects", return_value=verified
        ) as read:
            results = service.remove_target_subjects_batch(paths)
        self.assertEqual(run.call_count, 1)
        read.assert_called_once_with(paths)
        self.assertTrue(all(result.success for result in results.values()))
        arguments = run.call_args.args[0]
        self.assertIn(f"-XMP-dc:Subject-={TAG_VALUE}", arguments)
        self.assertNotIn(f"-XMP-dc:Subject+={TAG_VALUE}", arguments)

    @patch("core.subprocess.run")
    def test_batch_finds_files_that_already_have_target_subject(self, run):
        run.return_value = type(
            "Result", (), {
                "returncode": 0,
                "stdout": f'[{{"Subject":["{TAG_VALUE}"]}},{{}}]',
                "stderr": "",
            }
        )()
        first, second = Path("first.jpg"), Path("second.jpg")
        tagged = ExifToolService(Path("exiftool.exe")).paths_with_target_subject([first, second])
        self.assertEqual(tagged, {str(first).casefold()})

    def test_export_skips_source_that_already_has_target_tag(self):
        service = ExifToolService(Path("exiftool.exe"))
        with patch.object(service, "_read_subject", return_value=(True, [TAG_VALUE], "")):
            with patch("core.copy_without_overwrite") as copy:
                exported, result = export_tagged_copy(service, Path("tagged.jpg"), Path("out"))
        self.assertIsNone(exported)
        self.assertTrue(result.success)
        self.assertIn("跳过重复处理", result.message)
        copy.assert_not_called()

    def test_tagged_file_is_renamed_without_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "图片.jpg"
            source.write_bytes(b"source")
            (root / "图片_AI.jpg").write_bytes(b"existing")
            renamed = rename_tagged_file(source)
            self.assertEqual(renamed.name, "图片_AI (1).jpg")
            self.assertEqual(renamed.read_bytes(), b"source")

    @patch("core.subprocess.run")
    def test_streams_utf8_arguments_without_temp_argfile(self, run):
        run.return_value = type("Result", (), {"returncode": 0, "stdout": "[]", "stderr": ""})()

        chinese_path = Path(r"C:\Users\示例用户\Desktop\导出目录\商品图.jpg")
        ExifToolService(Path("exiftool.exe"))._read_subject(chinese_path)

        command = run.call_args.args[0]
        options = run.call_args.kwargs
        self.assertEqual(command[-2:], ["-@", "-"])
        self.assertIn(str(chinese_path), options["input"])
        self.assertEqual(options["encoding"], "utf-8")
        self.assertNotIn(".args", " ".join(command))

    @patch("core.subprocess.run")
    def test_appends_and_verifies_fixed_subject(self, run):
        run.side_effect = [
            type("Result", (), {"returncode": 0, "stdout": "1 image files updated", "stderr": ""})(),
            type("Result", (), {"returncode": 0, "stdout": f'[{ {"Subject": [TAG_VALUE]} }]'.replace("'", '"'), "stderr": ""})(),
        ]
        result = ExifToolService(Path("exiftool.exe")).ensure_subject(Path("demo.jpg"), keep_backup=False)
        self.assertTrue(result.success)
        write_args = run.call_args_list[0].args[0]
        self.assertIn("-@", write_args)

    @patch("core.subprocess.run")
    def test_does_not_write_duplicate_subject(self, run):
        run.return_value = type("Result", (), {"returncode": 0, "stdout": f'[{ {"Subject": [TAG_VALUE]} }]'.replace("'", '"'), "stderr": ""})()
        result = ExifToolService(Path("exiftool.exe")).ensure_subject(Path("demo.jpg"), keep_backup=True)
        self.assertTrue(result.success)
        self.assertEqual(run.call_count, 2)


if __name__ == "__main__":
    unittest.main()
