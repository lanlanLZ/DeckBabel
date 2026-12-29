import unittest
import warnings
import zipfile

from core.archive_zip import ArchiveReader, _decode_name
from core.errors import ArchiveError
from tests.support import Sandbox


class ArchiveSecurityTests(unittest.TestCase):
    def make(self, entries, *, compression=zipfile.ZIP_DEFLATED, name="t.zip"):
        sb = Sandbox(self)
        path = sb.work / name
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(path, "w", compression=compression) as zf:
                for zi_or_name, data in entries:
                    zf.writestr(zi_or_name, data)
        return path

    def test_valid_zip_read_and_hash(self):
        sb = Sandbox(self)
        p = sb.make_zip({"dir/a.txt": b"alpha", "中文/文本.bin": b""})
        with ArchiveReader(p) as r:
            self.assertEqual(len(r.ordered), 2)
            self.assertEqual(r.read_bytes("dir/a.txt"), b"alpha")
            self.assertEqual(r.sha256("中文/文本.bin"), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
            with self.assertRaises(ArchiveError) as cm:
                r.get("missing")
            self.assertEqual(cm.exception.code, "ARCHIVE_MEMBER_MISSING")
            self.assertEqual(r.total_unpacked, 5)

    def test_stored_also_accepted(self):
        sb = Sandbox(self)
        p = sb.make_zip({"a.txt": b"stored"}, compression=zipfile.ZIP_STORED)
        with ArchiveReader(p) as r:
            self.assertEqual(r.read_bytes("a.txt"), b"stored")

    def test_unsupported_compression(self):
        p = self.make([("x.bin", b"hello world")], compression=zipfile.ZIP_BZIP2)
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p)
        self.assertEqual(cm.exception.code, "ARCHIVE_COMPRESSION_UNSUPPORTED")

    def test_not_zip_or_missing(self):
        sb = Sandbox(self)
        bad = sb.work / "bad.zip"
        bad.write_bytes(b"not a zip")
        for p in (bad, sb.work / "missing.zip"):
            with self.assertRaises(ArchiveError) as cm:
                ArchiveReader(p)
            self.assertEqual(cm.exception.code, "INVALID_ARCHIVE")

    def test_traversal_absolute_and_drive(self):
        for name in ("../evil.txt", "a/../../evil.txt", "..\\evil.txt", "/etc/passwd", "\\windows\\x", "C:/evil.txt", "C:\\evil.txt", "a//b.txt", "dir/"):
            if name == "dir/":
                continue
            with self.subTest(name=name):
                zi = zipfile.ZipInfo(name)
                p = self.make([(zi, b"evil")])
                with self.assertRaises(ArchiveError) as cm:
                    ArchiveReader(p)
                self.assertIn(cm.exception.code, {"ARCHIVE_TRAVERSAL"})

    def test_backslash_archive_names_normalized_and_counted(self):
        # zipfile normalizes literal backslashes while *writing* on Windows, so
        # patch equal-length entry names in an actual archive to exercise the
        # reader's raw-name normalization path.
        sb = Sandbox(self)
        p = sb.make_zip({"payloadXsubXnew.dat": b"bytes"}, compression=zipfile.ZIP_STORED)
        p.write_bytes(p.read_bytes().replace(b"payloadXsubXnew.dat", b"payload\\sub\\new.dat"))
        with ArchiveReader(p) as r:
            self.assertIn("payload/sub/new.dat", r.entries)
            self.assertEqual(r.raw_name_count_with_backslash, 1)
            self.assertEqual(r.entries["payload/sub/new.dat"].raw_name, "payload\\sub\\new.dat")
            self.assertEqual(r.read_bytes("payload/sub/new.dat"), b"bytes")

    def test_symlink_and_special_entries_rejected(self):
        for mode in (0o120777, 0o010644, 0o060644):
            with self.subTest(octal=oct(mode)):
                zi = zipfile.ZipInfo("payload/link")
                zi.external_attr = mode << 16
                p = self.make([(zi, b"target")])
                with self.assertRaises(ArchiveError) as cm:
                    ArchiveReader(p)
                self.assertEqual(cm.exception.code, "ARCHIVE_LINK_FORBIDDEN")

    def test_directory_mode_on_file_rejected(self):
        zi = zipfile.ZipInfo("dir/looks_like_file")
        zi.external_attr = 0o040755 << 16
        p = self.make([(zi, b"x")])
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p)
        self.assertEqual(cm.exception.code, "ARCHIVE_LINK_FORBIDDEN")

    def test_case_insensitive_duplicates_rejected(self):
        p = self.make([("Dir/File.txt", b"a"), ("dir/file.txt", b"b")])
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p)
        self.assertEqual(cm.exception.code, "ARCHIVE_DUPLICATE_NAME")

    def test_file_parent_conflict_rejected(self):
        p = self.make([("a", b"file"), ("a/b", b"child")])
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p)
        self.assertEqual(cm.exception.code, "ARCHIVE_PATH_CONFLICT")

    def test_too_many_entries_limit(self):
        sb = Sandbox(self)
        p = sb.make_zip({f"f{i}.txt": b"x" for i in range(4)})
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p, max_files=3)
        self.assertEqual(cm.exception.code, "ARCHIVE_TOO_MANY_FILES")

    def test_declared_unpacked_limit(self):
        sb = Sandbox(self)
        p = sb.make_zip({"f.txt": b"x" * 100})
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p, max_unpacked_bytes=99)
        self.assertEqual(cm.exception.code, "ARCHIVE_TOO_LARGE")

    def test_compression_ratio_limit(self):
        sb = Sandbox(self)
        p = sb.make_zip({"bomb.bin": b"\0" * (9 * 1024 * 1024)})
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p)
        self.assertEqual(cm.exception.code, "ARCHIVE_RATIO_TOO_HIGH")

    def test_split_members_aggregate_ratio_limit(self):
        # Each member is below the per-member threshold, but together they
        # expand well beyond the aggregate ratio threshold.
        sb = Sandbox(self)
        chunk = b"\0" * (4 * 1024 * 1024 + 1024)
        p = sb.make_zip({"a.bin": chunk, "b.bin": chunk}, compression=zipfile.ZIP_DEFLATED)
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p)
        self.assertEqual(cm.exception.code, "ARCHIVE_RATIO_TOO_HIGH")

    def test_forged_zero_compressed_aggregate_ratio_limit(self):
        # Two members stay under the per-member size threshold, so only the
        # aggregate check can catch them. Forge central-directory compressed
        # sizes to zero: the aggregate guard must still fail closed.
        sb = Sandbox(self)
        chunk = b"\0" * (4 * 1024 * 1024 + 1024)
        p = sb.make_zip({"a.bin": chunk, "b.bin": chunk}, compression=zipfile.ZIP_DEFLATED)
        raw = bytearray(p.read_bytes())
        pos = 0
        patched = 0
        while True:
            idx = raw.find(b"PK\x01\x02", pos)
            if idx < 0:
                break
            # ZIP central directory: compressed size at +20, uncompressed at +24.
            self.assertGreater(int.from_bytes(raw[idx + 20:idx + 24], "little"), 0)
            raw[idx + 20:idx + 24] = (0).to_bytes(4, "little")
            patched += 1
            pos = idx + 4
        self.assertEqual(patched, 2)
        p.write_bytes(bytes(raw))
        with self.assertRaises(ArchiveError) as cm:
            ArchiveReader(p)
        self.assertEqual(cm.exception.code, "ARCHIVE_RATIO_TOO_HIGH")

    def test_corrupt_member_detected(self):
        sb = Sandbox(self)
        p = sb.make_zip({"a.txt": b"check-me"}, compression=zipfile.ZIP_STORED)
        raw = bytearray(p.read_bytes())
        idx = raw.index(b"check-me")
        raw[idx] = ord("X")
        p.write_bytes(bytes(raw))
        with ArchiveReader(p) as r:
            with self.assertRaises(ArchiveError) as cm:
                r.read_bytes("a.txt")
            self.assertEqual(cm.exception.code, "ARCHIVE_READ_ERROR")

    def test_directory_entries_and_trimmed_declared_size(self):
        zi = zipfile.ZipInfo("dir/")
        zi.external_attr = (0o040755 << 16)
        p = self.make([(zi, b""), ("dir/a.txt", b"abc"), ("a.txt", b"abc")])
        # a.txt and dir/a.txt are distinct; trailing slash dir is zero-sized dir. Note ("a.txt") vs ("dir/a.txt") differ.
        with ArchiveReader(p) as r:
            self.assertTrue(r.entries["dir/"].is_dir)
            with self.assertRaises(ArchiveError) as cm:
                r.get("dir/")
            self.assertEqual(cm.exception.code, "ARCHIVE_NOT_A_FILE")

    def test_decode_name_gbk_without_utf8_flag(self):
        raw = "雪花/笔记.txt".encode("gb18030")
        zi = zipfile.ZipInfo()
        zi.orig_filename = raw.decode("cp437")
        zi.flag_bits = 0
        self.assertEqual(_decode_name(zi), "雪花/笔记.txt")
        zi.orig_filename = "中文.txt"
        zi.flag_bits = 0x800
        self.assertEqual(_decode_name(zi), "中文.txt")


if __name__ == "__main__":
    unittest.main()
