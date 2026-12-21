# 開発の手順

この資料は、Paper PDF Viewer をソースコードから動かし、試験し、配布物を作る手順を説明します。プログラムの構成は [architecture.md](architecture.md) を見てください。

**要点**

- Windows x64 の Python 3.12 で、プロジェクトの中に `.venv` を作って使います。
- 試験は `tests/check_*.py` の 16 本です。GitHub Actions でも同じものを実行します。
- 配布物は `build.ps1` 1 つで作ります。ポータブル版とインストーラー版が `release` にできます。

## 目次

1. [必要なもの](#1-必要なもの)
2. [ソースコードから動かす](#2-ソースコードから動かす)
3. [試験](#3-試験)
4. [配布物を作る](#4-配布物を作る)
5. [測定ツール](#5-測定ツール)
6. [環境変数](#6-環境変数)
7. [リリースの手順](#7-リリースの手順)
8. [ファイルの構成](#8-ファイルの構成)

## 1. 必要なもの

| もの | 版 | 用途 |
|---|---|---|
| Windows | 11／10（x64） | 動作環境 |
| Python | 3.12（x64） | 実行と試験 |
| Inno Setup | 7 | インストーラーを作るときだけ |

Python のパッケージは、用途に応じて 3 つのファイルに分けています。上のファイルは下のファイルを含みます。

| ファイル | 内容 | 用途 |
|---|---|---|
| `requirements-build.txt` | PyInstaller 6.22.3 | 配布物を作る |
| `requirements-layout.txt` | PaddlePaddle 3.3.1、NumPy 2.3.5、OpenCV 4.10 | レイアウト解析モデルを動かす |
| `requirements.txt` | PySide6-Essentials 6.12.0、PyMuPDF 2.3 | 画面と PDF の処理 |

## 2. ソースコードから動かす

1. プロジェクトのフォルダーで仮想環境を作り、パッケージを入れます。

   ```powershell
   py -3.12 -m venv .venv
   ```

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
   ```

2. レイアウト解析モデル PP-DocLayout-S を取得します。版を固定した公式モデルを `data\models\pp-doclayout-s` に保存し、SHA-256 で中身を確かめます。

   ```powershell
   .\.venv\Scripts\python.exe .\tools\setup_doclayout.py
   ```

3. 起動します。PDF のパスは省略できます。

   ```powershell
   .\.venv\Scripts\python.exe .\run_reader.py
   ```

- モデルや PaddlePaddle がなくても起動できます。その場合、モデルを使う除外を省き、規則だけで判断します。
- `data` フォルダー（設定とモデル）は Git の管理から外しています。

## 3. 試験

`tests/check_*.py` は、画面を表示しない Qt（offscreen）で動く回帰試験です。1 本ずつ実行し、終了コード 0 なら合格です。

```powershell
$env:PYTHONUTF8 = '1'; $env:PYTHONPATH = '.'; $env:QT_QPA_PLATFORM = 'offscreen'; foreach ($test in Get-ChildItem tests\check_*.py) { .\.venv\Scripts\python.exe -B $test.FullName; if ($LASTEXITCODE -ne 0) { "FAILED: $($test.Name)"; break } }
```

**表 1　試験の一覧**

| 試験 | 確かめること |
|---|---|
| `check_reader.py` | Qt と MuPDF を通した、リリース前の一通りの動作 |
| `check_arrow_navigation.py` | 矢印キーでのページ送りとスクロール |
| `check_batch_notes.py` | 注釈一覧での複数選択と、3 種類のまとめて操作 |
| `check_chrome_notes.py` | メニュー・ツールバーと、注釈が多いときの一覧 |
| `check_chrome_translation.py` | Chrome 翻訳の準備、ローカル通信、改行設定と注釈への反映 |
| `check_citations_viewport.py` | 引用への移動と、表示位置がずれないこと |
| `check_gui_fonts.py` | 部位ごとの文字サイズ |
| `check_layout_dialog.py` | 段の読み順、ハイライトの形、編集の流れ |
| `check_markdown_export.py` | Markdown への書き出し |
| `check_model_layout.py` | モデルを使う除外と、PDF の読み順の補正 |
| `check_pdf_history.py` | 元に戻す・やり直すと、ファイルを壊さない保存 |
| `check_quick_text.py` | レイアウト解析の前に選択と描画を始められること |
| `check_range_selection.py` | ハイライトの端の印と、ページをまたぐ選択 |
| `check_reference_navigation.py` | 図表への移動、見出しの判定、色の操作 |
| `check_table_fuzzy.py` | 表のコピーと、あいまい検索 |
| `check_review_regressions.py` | 下書き、手で書いた注釈、不正な翻訳の応答 |

**GitHub Actions**（`.github/workflows/windows-checks.yml`）

| ジョブ | 実行する時 | 内容 |
|---|---|---|
| `regression` | プルリクエストと `main` への push | `requirements.txt` だけを入れて、上の試験を実行 |
| `package` | プルリクエスト | `build.ps1` で配布物を作り、インストールして起動を確かめる |

## 4. 配布物を作る

```powershell
.\build.ps1
```

`build.ps1` は次の順に処理します。どこかで失敗すると止まります。

1. `paper_reader/__init__.py` の `VERSION` を読みます（形式は `0.3.0` のような 3 つの数字）。
2. `tools/setup_doclayout.py` でモデルを用意します。
3. PyInstaller で `dist\PaperPdfViewer` に実行ファイル一式を作ります。
4. `tools/collect_licenses.py` でライセンス文を集め、`README.md` を写します。
5. ポータブル版の ZIP を作り、`tools/smoke-portable.ps1` で展開して自己診断（`--smoke-test`）を実行します。
6. Inno Setup でインストーラーを作ります。

**表 2　`build.ps1` の指定**

| 指定 | 内容 |
|---|---|
| `-PythonPath <パス>` | `.venv` 以外の Python を使う |
| `-IsccPath <パス>` | Inno Setup の `ISCC.exe` の場所。既定の場所になければ指定する |
| `-PortableOnly` | ポータブル版だけを作る |

**できるファイル**（`release` フォルダー）

- `PaperPdfViewer-<版>-portable.zip`
- `PaperPdfViewer-<版>-setup.exe`

## 5. 測定ツール

`tools/` の測定ツールは、リポジトリにない実際の論文 PDF で精度や速さを測ります。そのため CI では実行しません。

**表 3　測定ツール**

| ツール | 測るもの |
|---|---|
| `dump_analysis.py` | 行の種類と読み順の判定結果。変更の前後で出力を比べ、ほかの文書の判定が変わらないことを確かめる |
| `measure_citations.py` | 本文の引用が参考文献に結び付いた数 |
| `measure_figures.py` | 図表の参照が見出しに結び付いた数 |
| `compare_figure_nearby.py` | 近くの図表だけを探す方法と、全体を探す方法の結果が一致するか |
| `scan_superscripts.py` | 上付き数字の引用として見つけたもの |
| `measure_latency.py` | 参考文献と図表の索引を作る時間 |
| `measure_click.py` | 引用をクリックしてから表示が動くまでの時間 |

多くのツールは、PDF の一覧（マニフェスト）を JSON で受け取ります。各項目には `key`（識別名）、`batch`（グループ番号）、`path`（PDF の場所）を書きます。

```json
[{"key": "smith2020", "batch": 1, "path": "D:/papers/smith2020.pdf"}]
```

```powershell
.\.venv\Scripts\python.exe .\tools\dump_analysis.py --manifest manifest.json --batch 1 2 --out before.jsonl
```

各ツールの詳しい使い方は `--help` で表示できます。

## 6. 環境変数

| 環境変数 | 内容 |
|---|---|
| `PAPER_PDF_READER_DATA_DIR` | 設定とバックアップを置くフォルダーを指定する |
| `PAPER_PDF_READER_LAYOUT_MODEL_DIR` | レイアウト解析モデルのフォルダーを指定する |
| `QT_QPA_PLATFORM=offscreen` | 画面を表示せずに動かす（試験用） |
| `PYTHONUTF8=1` | 文字コードを UTF-8 にそろえる（試験用） |

## 7. リリースの手順

1. `paper_reader/__init__.py` の `VERSION` を上げます。
2. [CHANGELOG.md](../CHANGELOG.md) に変更点を書きます。
3. 利用者向けの変更があれば [README.md](../README.md) を直します。`README.md` は配布物に入ります。
4. 同梱するソフトウェアの版を変えたら [THIRD_PARTY.md](../THIRD_PARTY.md) を直します。
5. 試験をすべて通し、`.\build.ps1` で配布物を作ります。
6. プルリクエストを作り、GitHub Actions が通ってから `main` に取り込みます。
7. `v<版>` のタグを付け、`release` の 2 つのファイルを GitHub のリリースに載せます。

## 8. ファイルの構成

| 場所 | 内容 |
|---|---|
| `paper_reader/` | アプリのソースコード（[architecture.md](architecture.md) 参照） |
| `paper_reader/icons/` | PDF.js のアイコンとアプリのアイコン |
| `run_reader.py` | 起動の入り口 |
| `tests/` | 回帰試験 |
| `tools/` | モデルの取得、ライセンスの収集、配布物の確認、測定ツール |
| `installer/` | Inno Setup の設定（`PaperPdfReader.iss`） |
| `licenses/` | 配布物に入れるライセンス文 |
| `build.ps1` | 配布物を作るスクリプト |
| `docs/` | 開発者向けの資料 |
