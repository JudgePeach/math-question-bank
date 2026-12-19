"""Synthetic guard regressions. Fixtures are header bytes, never executable."""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import tempfile
import unittest

from native.packaging import binaries
from native.packaging import candidate as c


def pe(import_name=b"kernel32.dll", delayed=b"ntdll.dll", version=(3,1,1,0)):
    out=bytearray(0x1400)
    def put(fmt, off, *values):
        struct.pack_into("<"+fmt,out,off,*values)
    out[:2]=b"MZ"
    put("I",0x3c,0x80)
    out[0x80:0x84]=b"PE\0\0"
    put("HHIIIHH",0x84,0x8664,1,0,0,0,240,2)
    opt=0x98
    put("H",opt,0x20b)
    put("Q",opt+24,0x140000000)
    put("H",opt+68,2)
    put("I",opt+108,16)
    put("II",opt+112+8,0x1100,40)
    put("II",opt+112+16,0x1300,0x180)
    put("II",opt+112+13*8,0x1140,64)
    out[opt+240:opt+248]=b".rdata\0\0"
    put("IIII",opt+248,0x1000,0x1000,0x1000,0x400)
    put("5I",0x500,0,0,0,0x1200,0)
    put("8I",0x540,1,0x1230,0,0,0,0,0,0)
    out[0x600:0x600+len(import_name)]=import_name
    out[0x630:0x630+len(delayed)]=delayed
    for pos,k,v in [(0x700,16,0x80000020),(0x720,1,0x80000040),(0x740,1033,0x60)]:
        put("IIHHHHII",pos,0,0,0,0,0,1,k,v)
    put("4I",0x760,0x1400,92,0,0)
    put("HHH",0x800,92,52,0)
    key="VS_VERSION_INFO".encode("utf-16le")+b"\0\0"
    out[0x806:0x806+len(key)]=key
    hi=(version[0]<<16)|version[1]
    lo=(version[2]<<16)|version[3]
    put("6I",0x828,0xfeef04bd,0x10000,hi,lo,hi,lo)
    return bytes(out)


def macho(cpu, lib="/usr/lib/libSystem.B.dylib", os_version=0x0b0000):
    path=lib.encode("ascii")+b"\0"
    padding=(-len(path))%8
    command=struct.pack("<6I",0xc,24+len(path)+padding,24,0,0,0)+path+bytes(padding)
    commands=struct.pack("<6I",0x32,24,1,os_version,0,0)+command
    return struct.pack("<8I",0xfeedfacf,cpu,0,2,2,len(commands),0,0)+commands


def provenance():
    return {"git_head":"a"*40,"source_date_epoch":1,"dirty":False,"cargo_lock_sha256":"a"*64,
            "input_tree_sha256":"b"*64,"rustc":"rustc synthetic"}


class PackageTest(unittest.TestCase):
    def test_pe_gui_x64_delayed_import_and_real_version_tree(self):
        got=binaries.inspect_binary(pe(),c.WIN)
        self.assertEqual(got["imports"],["kernel32.dll","ntdll.dll"])
        self.assertEqual(got["version_resource"],{"file":"3.1.1.0","product":"3.1.1.0"})
        for bad in [pe(delayed=b"Python311.DLL"),pe()[:700],b"MZ",macho(0x0100000c)]:
            with self.assertRaises(binaries.BinaryError):
                binaries.inspect_binary(bad,c.WIN)
        with self.assertRaises(binaries.BinaryError):
            c.validate_identity(binaries.inspect_binary(pe(version=(0,1,0,0)),c.WIN),c.WIN,"3.1.1")
        with self.assertRaises(binaries.BinaryError):
            c.validate_identity(binaries.inspect_binary(pe(import_name=b"mupdfcpp64.dll"),c.WIN),c.WIN,"3.1.1")

    def test_macho_thin_arch_system_deps_and_old_deployment(self):
        target="aarch64-apple-darwin"
        a=binaries.inspect_binary(macho(0x0100000c),target)
        self.assertEqual(a["minimum_os_version"],"11.0.0")
        i=binaries.inspect_binary(macho(0x01000007,os_version=0x0c0102),"x86_64-apple-darwin")
        self.assertEqual(i["minimum_os_version"],"12.1.2")
        for bad in [macho(0x01000007),macho(0x0100000c,"/opt/homebrew/lib/libpython3.11.dylib"),
                    macho(0x0100000c,"@rpath/local.dylib"),macho(0x0100000c)[:-1],pe()]:
            with self.assertRaises(binaries.BinaryError):
                binaries.inspect_binary(bad,target)

    def test_exact_trees_deterministic_inventory_tamper_extra_and_links(self):
        version=c.official_version()
        v=tuple(map(int,version.split(".")))+(0,)
        for target,data in [(c.WIN,pe(version=v)),("aarch64-apple-darwin",macho(0x0100000c))]:
            with self.subTest(target=target), tempfile.TemporaryDirectory(prefix="原生 包装 ") as work:
                root=Path(work)
                src=root/"candidate"
                src.write_bytes(data)
                one=root/"p10-package-first";one.mkdir()
                two=root/"p10-package-second";two.mkdir()
                self.assertEqual(c.stage(one,src,target,version,provenance()),
                    c.stage(two,src,target,version,provenance()))
                self.assertEqual((one/"CANDIDATE-MANIFEST.json").read_bytes(),
                    (two/"CANDIDATE-MANIFEST.json").read_bytes())
                with open(one/"CANDIDATE-MANIFEST.json",encoding="utf8") as stream:
                    self.assertEqual(json.load(stream)["distributable"],False)
                (one/".env").write_text("synthetic",encoding="utf8")
                with self.assertRaises(binaries.BinaryError):
                    c.verify(one)
                (one/".env").unlink()
                exe=two/c.allowed_paths(target)[0]
                exe.write_bytes(data+b"x")
                with self.assertRaises(binaries.BinaryError):
                    c.verify(two)
                if os.name!="nt":
                    exe.unlink()
                    exe.symlink_to(src)
                    with self.assertRaises(binaries.BinaryError):
                        c.verify(two)

    def test_unmarked_checkout_and_duplicate_manifest_keys_cannot_publish(self):
        self.assertEqual(c.unique_json([("x",1)]),{"x":1})
        with self.assertRaises(binaries.BinaryError):
            c.unique_json([("x",1),("x",2)])
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as work, patch.object(c,"ROOT",Path(work)):
            root=Path(work)
            (root/"native/client").mkdir(parents=True)
            (root/"mathbank").mkdir()
            version=root/"mathbank/__init__.py"
            version.write_text('__version__="3.1.1"\n',encoding="utf8")
            cfg=root/"native/client/tauri.conf.json"
            cfg.write_text('{"productName":"MathBank Lab","identifier":"local.mathbank.desktop-lab","version":"3.1.1"}',encoding="utf8")
            with self.assertRaises(binaries.BinaryError):
                c.candidate_config()
            cfg.write_text('{"productName":"MathBank","identifier":"local.mathbank.desktop-p10","version":"0.1.0"}',encoding="utf8")
            with self.assertRaises(binaries.BinaryError):
                c.candidate_config()
            self.assertEqual(version.read_text(encoding="utf8"),'__version__="3.1.1"\n')


if __name__=="__main__":
    unittest.main()
