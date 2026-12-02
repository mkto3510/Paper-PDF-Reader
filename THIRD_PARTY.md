# 同梱ソフトウェアとソースコード

配布版のビルドには、同じバージョンの Paper PDF Viewer のソースコードとビルドスクリプトを使います。

- [Paper PDF Viewer](https://github.com/mkto3510/Paper-PDF-Reader)
- PyMuPDF 1.28.2 と MuPDF（AGPL-3.0）。[PyMuPDF のソースコードと MuPDF のリビジョン](https://github.com/pymupdf/PyMuPDF/tree/1.28.2)
- PySide6 Essentials と Shiboken6 6.12.0（LGPL-3.0 または GPL）。[Qt for Python のソースコード](https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.0)
- Qt 6.12.0 の共有ライブラリとプラグイン。[Qt のソースコードとモジュールごとのライセンス](https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/)
- Python 3.12（PSF ライセンス）。`LICENSES/Python-SOURCE.txt` に同梱バージョンのソースコードを記載しています。
- PyInstaller 6.22.3 のブートローダー（GPL-2.0-or-later、PyInstaller の例外付き）。[PyInstaller のソースコード](https://github.com/pyinstaller/pyinstaller/tree/v6.22.3)
- SumatraPDF（GPL-3.0）のテキスト抽出と選択の規則を Python に移したもの（`paper_reader/sumatra.py`、`paper_reader/selection.py`）。[SumatraPDF のソースコード](https://github.com/sumatrapdfreader/sumatrapdf)
- PP-DocLayout-S（Apache-2.0）。[同梱する公式モデルのリビジョン](https://huggingface.co/PaddlePaddle/PP-DocLayout-S/tree/d57ac8cee45e9f07c432e5335870bd04535d2014)。ライセンス本文は `LICENSES/paddlepaddle/LICENSE` を参照してください。
- PaddlePaddle 3.3.1（Apache-2.0）。[PaddlePaddle のソースコード](https://github.com/PaddlePaddle/Paddle/tree/v3.3.1)
- NumPy 2.3.5（BSD-3-Clause）。[NumPy のソースコード](https://github.com/numpy/numpy/tree/v2.3.5)
- OpenCV 4.10.0.84（Apache-2.0）。[配布パッケージのソースコード](https://github.com/opencv/opencv-python/tree/84)
- PDF.js 6.5.438 の SVG アイコン（Apache-2.0）。[ビューアの元のアイコン](https://github.com/mozilla/pdf.js/tree/v6.5.438/web/images)
- Inno Setup 7（インストーラーのみ）。[Inno Setup のソースコード](https://github.com/jrsoftware/issrc)

同梱の Qt ライブラリは実行時に読み込まれます。変更内容をデバッグするときは、互換性のある DLL に差し替えられます。翻訳モデルと翻訳サーバーは別途インストールして起動します。
