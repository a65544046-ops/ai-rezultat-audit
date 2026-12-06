#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Архив учебных материалов Сколково: ZIP по модулям + копия во второе место.

Usage:
  python3 tools/skolkovo_archive.py --zip          # собрать ZIP текущего модуля
  python3 tools/skolkovo_archive.py --mirror DIR   # копия дерева в DIR
  python3 tools/skolkovo_archive.py --zip --mirror DIR

Пишет только в папку проекта и в DIR (второе место задаётся явно).
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(ROOT, "Материалы-Сколково")
ARCHIVE = os.path.join(BASE, "_архив")

INCLUDE = ["LMS", "_файлы", "тексты"]
DOCS = [
    "README.md", "ЧАТ-Материалы.md", "РАЗБОР-ПРЕЗЕНТАЦИЙ.md",
    "СВОД-ИНСТРУМЕНТЫ.md", "ССЫЛКИ-И-МАТЕРИАЛЫ.md", "АУДИТ-МАТЕРИАЛОВ.md",
]

MODULE_INCLUDE = {
    "Модуль-1": ["LMS", "_файлы", "тексты"],
    "Модуль-2": ["Модуль-2", "тексты", "ОБУЧЕНИЕ", "ВЫПОЛНЕНО"],
}


def build_zip(module="Модуль-1"):
    """ZIP через zipfile: имена в UTF-8, без битой кириллицы."""
    import zipfile
    os.makedirs(ARCHIVE, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    dst = os.path.join(ARCHIVE, f"Сколково-{module}-{stamp}.zip")
    include = MODULE_INCLUDE.get(module, INCLUDE)
    count = 0
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for d in include:
            root = os.path.join(BASE, d)
            if not os.path.isdir(root):
                continue
            for dirpath, _, files in os.walk(root):
                for f in files:
                    if f == ".DS_Store":
                        continue
                    p = os.path.join(dirpath, f)
                    z.write(p, os.path.relpath(p, BASE))
                    count += 1
        for f in DOCS:
            p = os.path.join(BASE, f)
            if os.path.isfile(p):
                z.write(p, f)
                count += 1
    size = os.path.getsize(dst) / 1024 / 1024
    print(f"ZIP: {dst} ({size:.1f} МБ, файлов: {count})")
    return dst


def mirror(dst_root):
    os.makedirs(dst_root, exist_ok=True)
    dst = os.path.join(dst_root, "Материалы-Сколково")
    if shutil.which("rsync"):
        subprocess.run(
            ["rsync", "-a", "--delete", "--exclude", ".DS_Store", BASE + "/", dst + "/"],
            check=True,
        )
    else:
        if os.path.exists(dst):
            shutil.rmtree(dst)
        shutil.copytree(BASE, dst)
    n = sum(len(f) for _, _, f in os.walk(dst))
    print(f"КОПИЯ: {dst} — файлов: {n}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", action="store_true")
    ap.add_argument("--module", default="Модуль-1")
    ap.add_argument("--mirror", default="")
    a = ap.parse_args()
    if not (a.zip or a.mirror):
        ap.print_help()
        return 1
    if a.zip:
        build_zip(a.module)
    if a.mirror:
        mirror(a.mirror)
    print("готово", time.strftime("%Y-%m-%d %H:%M"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
