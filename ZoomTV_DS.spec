# -*- mode: python ; coding: utf-8 -*-
# ZoomTV DS: het programma (venster) en de speler (apart proces, zonder venster) samen in één map.
import os
from PySide6.QtCore import QLibraryInfo
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [('zoomtv.ico', '.'), ('shaders', 'shaders')] + collect_data_files('tzdata')
qm = os.path.join(QLibraryInfo.path(QLibraryInfo.TranslationsPath), 'qtbase_nl.qm')
if os.path.exists(qm):
    datas.append((qm, 'translations'))
com = collect_submodules('comtypes', filter=lambda n: '.test' not in n and not n.startswith('comtypes.gen'))
ex = ['mpv', 'tkinter', 'comtypes.gen']

a = Analysis(['zoomtv_ds.py'], datas=datas, hiddenimports=com, excludes=ex)
b = Analysis(['dshost.py'], hiddenimports=com, excludes=ex + ['PySide6', 'shiboken6'])
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name='ZoomTV DS', console=False, upx=False, icon=['zoomtv.ico'])
host = EXE(PYZ(b.pure), b.scripts, [], exclude_binaries=True, name='ZoomTV DS speler', console=True, upx=False, icon=['zoomtv.ico'])
coll = COLLECT(exe, host, a.binaries, a.datas, b.binaries, b.datas, upx=False, name='ZoomTV DS')
