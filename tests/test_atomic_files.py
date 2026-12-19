"""FS-MCP create/CAS contract regressions."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import fs_mcp as fs


class AtomicFiles(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        fd=os.open(self.root,fs.DIR)
        self.addCleanup(os.close,fd)
        root=patch.object(fs,"ROOT",fd)
        root.start()
        self.addCleanup(root.stop)
    def call(self,name,**arguments):
        return fs.handle({"method":"tools/call","params":{"name":name,"arguments":arguments}})
    def test_create_and_duplicate(self):
        self.assertFalse(self.call("create_file",path="x",content="first").get("isError",False))
        result=self.call("create_file",path="x",content="second")
        self.assertTrue(result["isError"])
        self.assertTrue(result["content"][0]["text"].startswith("ALREADY_EXISTS:"))
        self.assertEqual((self.root/"x").read_text(),"first")
    def test_cas_conflict_and_success(self):
        fs.create_file("x","old")
        result=self.call("replace_file",path="x",content="new",expected_sha256="0"*64)
        self.assertTrue(result["content"][0]["text"].startswith("CONFLICT:"))
        self.assertEqual((self.root/"x").read_text(),"old")
        fs.replace_file("x","new",hashlib.sha256(b"old").hexdigest())
        self.assertEqual((self.root/"x").read_text(),"new")
    def test_empty_and_utf8_crlf(self):
        fs.create_file("x","")
        self.assertIn("Returned lines: 0-0",fs.read_file("x"))
        text="ää\r\nö\n"
        fs.replace_file("x",text,hashlib.sha256(b"").hexdigest())
        self.assertEqual(fs.read_file("x").split("\n\n",1)[1],text)
        self.assertEqual((self.root/"x").read_bytes(),text.encode())
    def test_link_denial(self):
        fs.create_file("x","old")
        (self.root/"sym").symlink_to("x")
        os.link(self.root/"x",self.root/"hard")
        for path in ("sym","hard","x"):
            self.assertTrue(self.call("replace_file",path=path,content="new",
                                      expected_sha256=hashlib.sha256(b"old").hexdigest())["isError"])
        self.assertEqual((self.root/"x").read_text(),"old")
    def test_uncertain_after_publication(self):
        real=os.fsync
        count=0
        def fail_second(fd):
            nonlocal count
            count+=1
            if count==2: raise OSError("directory sync failed")
            real(fd)
        with patch.object(fs.os,"fsync",side_effect=fail_second):
            result=self.call("create_file",path="x",content="new")
        self.assertTrue(result["content"][0]["text"].startswith("UNCERTAIN_WRITE:"))
        self.assertEqual((self.root/"x").read_text(),"new")


if __name__=="__main__":
    unittest.main()
