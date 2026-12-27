import base64
import os
import tempfile
import unittest
from pathlib import Path

from app import files


def b64(data):
    return base64.b64encode(data).decode()


class Fs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.sent = []
        self.worker = files.Files(self.sent.append)
        self.worker.home = self.root

    def call(self, **request):
        return self.worker.handle(request["op"], request)


class Paths(Fs):
    def test_only_full_clean_paths(self):
        for bad in ("relative/x", "", None, 5, "/a\0b", "/" + "a" * 5000):
            with self.assertRaises(files.FsError, msg=repr(bad)):
                files.clean_path(bad)
        self.assertEqual(files.clean_path("/a/b/../c//d"), "/a/c/d")

    def test_names_cannot_climb_or_nest(self):
        for bad in ("", ".", "..", "a/b", "a\0", None, "x" * 300):
            with self.assertRaises(files.FsError, msg=repr(bad)):
                files.clean_name(bad)
        self.assertEqual(files.clean_name("notes v2.txt"), "notes v2.txt")


class Browse(Fs):
    def test_list_puts_folders_first(self):
        (Path(self.root) / "b.txt").write_text("hello")
        (Path(self.root) / "A").mkdir()
        out = self.call(op="list", path=self.root)
        self.assertEqual([e["name"] for e in out["entries"]], ["A", "b.txt"])
        self.assertEqual(out["entries"][1]["size"], 5)
        self.assertEqual(out["entries"][1]["mode"][0], "0")

    def test_list_errors_are_short_sentences(self):
        with self.assertRaises(files.FsError) as caught:
            self.call(op="list", path=self.root + "/nope")
        self.assertEqual(str(caught.exception), "Not found.")

    def test_disk_use_sizes_and_sorts(self):
        (Path(self.root) / "big").mkdir()
        (Path(self.root) / "big" / "f").write_bytes(os.urandom(300_000))
        (Path(self.root) / "small.txt").write_text("x")
        out = self.call(op="du", path=self.root)
        self.assertEqual(out["entries"][0]["name"], "big")
        self.assertGreater(out["entries"][0]["size"], 290_000)
        self.assertFalse(out["partial"])
        self.assertGreater(out["disk"]["total"], 0)

    def test_disk_use_does_not_follow_links(self):
        (Path(self.root) / "real").mkdir()
        (Path(self.root) / "real" / "f").write_bytes(os.urandom(200_000))
        os.symlink("/", os.path.join(self.root, "loop"))
        out = self.call(op="du", path=self.root)
        sizes = {e["name"]: e["size"] for e in out["entries"]}
        self.assertLess(sizes["loop"], 10_000)

    def test_slow_measuring_reports_partial(self):
        (Path(self.root) / "d").mkdir()
        (Path(self.root) / "d" / "f").write_text("x")
        old = files.DU_SECONDS
        files.DU_SECONDS = -1
        self.addCleanup(setattr, files, "DU_SECONDS", old)
        self.assertTrue(self.call(op="du", path=self.root)["partial"])


class Changes(Fs):
    def test_mkdir_rename_delete(self):
        self.call(op="mkdir", path=self.root, name="new")
        self.assertTrue(os.path.isdir(os.path.join(self.root, "new")))
        self.call(op="rename", path=self.root + "/new", name="renamed")
        self.assertTrue(os.path.isdir(os.path.join(self.root, "renamed")))
        self.call(op="delete", path=self.root + "/renamed")
        self.assertFalse(os.path.exists(os.path.join(self.root, "renamed")))

    def test_rename_never_overwrites_and_cannot_leave_the_folder(self):
        (Path(self.root) / "a").write_text("1")
        (Path(self.root) / "b").write_text("2")
        with self.assertRaises(files.FsError):
            self.call(op="rename", path=self.root + "/a", name="b")
        with self.assertRaises(files.FsError):
            self.call(op="rename", path=self.root + "/a", name="../escape")
        self.assertEqual((Path(self.root) / "b").read_text(), "2")

    def test_only_empty_folders_are_deleted_and_home_is_protected(self):
        (Path(self.root) / "full").mkdir()
        (Path(self.root) / "full" / "f").write_text("1")
        with self.assertRaises(OSError) as caught:
            self.call(op="delete", path=self.root + "/full")
        self.assertEqual(files.explain(caught.exception), "The folder is not empty.")
        self.assertTrue((Path(self.root) / "full" / "f").exists())
        for protected in ("/", self.root):
            with self.assertRaises(files.FsError):
                self.call(op="delete", path=protected)

    def test_run_loop_turns_errors_into_answers(self):
        self.worker.jobs.put({"op": "delete", "path": self.root + "/missing", "id": "x"})
        self.worker.jobs.put({"op": "nonsense"})
        import threading
        threading.Thread(target=self.worker.run, daemon=True).start()
        import time
        for _ in range(50):
            if len(self.sent) >= 2:
                break
            time.sleep(0.05)
        self.assertEqual(self.sent[0]["files"]["error"], "Not found.")
        self.assertEqual(self.sent[1]["files"]["error"], "Unknown request.")


class Transfer(Fs):
    def put(self, name, pieces, ident="u1", overwrite=False, seq0=0):
        out = None
        for i, piece in enumerate(pieces):
            out = self.call(op="put", id=ident, dir=self.root, name=name, seq=seq0 + i, last=i == len(pieces) - 1,
                            data=b64(piece), overwrite=overwrite)
        return out

    def test_upload_in_pieces_and_download_back(self):
        data = os.urandom(100_000)
        out = self.put("up.bin", [data[:40_000], data[40_000:80_000], data[80_000:]])
        self.assertTrue(out["done"])
        self.assertEqual((Path(self.root) / "up.bin").read_bytes(), data)
        self.assertEqual([p for p in os.listdir(self.root) if p.endswith(files.PART_SUFFIX)], [])
        self.worker.handle("get", {"op": "get", "path": self.root + "/up.bin", "id": "d1"})
        chunks = [m["files"] for m in self.sent]
        self.assertTrue(chunks[-1]["last"])
        self.assertEqual(b"".join(base64.b64decode(c["data"]) for c in chunks), data)

    def test_upload_will_not_replace_unless_told(self):
        (Path(self.root) / "x").write_text("old")
        with self.assertRaises(files.FsError):
            self.put("x", [b"new"])
        self.assertEqual((Path(self.root) / "x").read_text(), "old")
        self.put("x", [b"new"], ident="u2", overwrite=True)
        self.assertEqual((Path(self.root) / "x").read_text(), "new")

    def test_bad_order_bad_data_and_size_cap_clean_up(self):
        with self.assertRaises(files.FsError):
            self.call(op="put", id="o", dir=self.root, name="o", seq=3, last=False, data=b64(b"x"))
        with self.assertRaises(files.FsError):
            self.call(op="put", id="b", dir=self.root, name="b", seq=0, last=False, data="not base64!!")
        old = files.MAX_UPLOAD
        files.MAX_UPLOAD = 10
        self.addCleanup(setattr, files, "MAX_UPLOAD", old)
        with self.assertRaises(files.FsError):
            self.put("big", [b"x" * 20])
        self.assertEqual(os.listdir(self.root), [])
        self.assertEqual(self.worker.uploads, {})

    def test_upload_into_folder_name_with_slash_is_refused(self):
        with self.assertRaises(files.FsError):
            self.call(op="put", id="s", dir=self.root, name="../x", seq=0, last=True, data=b64(b"x"))

    def test_download_limits(self):
        (Path(self.root) / "d").mkdir()
        with self.assertRaises(OSError):
            self.worker.handle("get", {"op": "get", "path": self.root + "/d", "id": "1"})
        old = files.MAX_DOWNLOAD
        files.MAX_DOWNLOAD = 5
        self.addCleanup(setattr, files, "MAX_DOWNLOAD", old)
        (Path(self.root) / "f").write_bytes(b"123456")
        with self.assertRaises(files.FsError):
            self.worker.handle("get", {"op": "get", "path": self.root + "/f", "id": "1"})

    def test_empty_file_downloads_as_one_last_piece(self):
        (Path(self.root) / "e").write_bytes(b"")
        self.worker.handle("get", {"op": "get", "path": self.root + "/e", "id": "e"})
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0]["files"]["last"])


if __name__ == "__main__":
    unittest.main()


class PipeDownload(unittest.TestCase):
    def test_a_named_pipe_is_refused_instead_of_hanging(self):
        import os, tempfile, threading
        folder = tempfile.mkdtemp()
        pipe = os.path.join(folder, "p")
        os.mkfifo(pipe)
        out = []
        worker = files.Files(out.append)
        result = {}

        def go():
            try:
                worker.handle("get", {"path": pipe, "id": "x"})
            except Exception as error:
                result["error"] = error
        thread = threading.Thread(target=go, daemon=True)
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive(), "download of a pipe hung")
        self.assertIsInstance(result.get("error"), files.FsError)
