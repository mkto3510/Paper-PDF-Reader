# 同梱ソフトウェアとソースコード

Paper PDF Viewer の配布物に含まれるソフトウェアと、そのライセンス、ソースコードの入手先です。配布物は、同じ版の Paper PDF Viewer のソースコードとビルドスクリプトから作ります。

- Paper PDF Viewer 本体：AGPL-3.0-or-later。[ソースコード](https://github.com/mkto3510/Paper-PDF-Reader)

**表 1　同梱ソフトウェア**

| ソフトウェア | 版 | ライセンス | ソースコード |
|---|---|---|---|
| PyMuPDF（MuPDF 1.28.7 と PyMuPDF4LLM を含む。PyMuPDF4LLM は 2.x から PyMuPDF の配布物に入っており、同じ AGPL-3.0。ONNX の Layout モデルと onnxruntime は同梱しない） | 2.3 | AGPL-3.0 | [PyMuPDF と MuPDF のリビジョン](https://github.com/pymupdf/PyMuPDF/tree/2.3) |
| PySide6 Essentials と Shiboken6 | 6.12.0 | LGPL-3.0 または GPL | [Qt for Python](https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.0) |
| Qt の共有ライブラリとプラグイン | 6.12.0 | モジュールごとに異なる | [Qt のモジュール](https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/) |
| Python | 3.12 | PSF ライセンス | `LICENSES/Python-SOURCE.txt` に記載 |
| PyInstaller のブートローダー | 6.22.3 | GPL-2.0-or-later（PyInstaller の例外付き） | [PyInstaller](https://github.com/pyinstaller/pyinstaller/tree/v6.22.3) |
| PP-DocLayout-S（レイアウト解析モデル） | [d57ac8c](https://huggingface.co/PaddlePaddle/PP-DocLayout-S/tree/d57ac8cee45e9f07c432e5335870bd04535d2014) | Apache-2.0（本文は `LICENSES/paddlepaddle/LICENSE`） | [公式モデル](https://huggingface.co/PaddlePaddle/PP-DocLayout-S) |
| PaddlePaddle | 3.3.1 | Apache-2.0 | [PaddlePaddle](https://github.com/PaddlePaddle/Paddle/tree/v3.3.1) |
| psutil | 7.2.2 | BSD-3-Clause | [psutil](https://github.com/giampaolo/psutil) |
| PyYAML | 6.0.5 | MIT | [PyYAML](https://github.com/yaml/pyyaml) |
| NumPy | 2.3.5 | BSD-3-Clause | [NumPy](https://github.com/numpy/numpy/tree/v2.3.5) |
| OpenCV | 4.10.0.84 | Apache-2.0 | [配布パッケージ](https://github.com/opencv/opencv-python/tree/84) |
| PDF.js の SVG アイコン | 6.5.438 | Apache-2.0 | [元のアイコン](https://github.com/mozilla/pdf.js/tree/v6.5.438/web/images) |
| Inno Setup（インストーラーだけ） | 7 | Inno Setup ライセンス | [Inno Setup](https://github.com/jrsoftware/issrc) |

**表 2　移植したソースコード**

| 元のソフトウェア | ライセンス | 移した先 | ソースコード |
|---|---|---|---|
| SumatraPDF のテキスト抽出と選択の規則 | GPL-3.0 | `paper_reader/sumatra.py`、`paper_reader/selection.py` | [SumatraPDF](https://github.com/sumatrapdfreader/sumatrapdf) |

**補足**

- 同梱の Qt ライブラリは、実行時に読み込みます。変更してデバッグするときは、互換性のある DLL に差し替えられます。
- 翻訳に使うモデルと翻訳サーバー（LM Studio など）は同梱していません。別にインストールして起動してください。
