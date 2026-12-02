# PP-DocLayout-S for PDF text exclusions and reading order

* **Author:** mkto3510
* **Date:** 2026-12-01

## Overview

Use the text layer of academic PDFs for translation and search. Use the local model to
identify page regions. The reading order is the PDF's own order, as SumatraPDF reads it;
only broken text is repaired (word pieces, letter-spaced headings, pieces of one printed
line, and a stream that repeatedly crosses between columns). See
`docs/reading-order-0.2.20.md`.

## Class mapping

| Existing setting | Evidence |
|---|---|
| Headers, footers, page numbers | `header`, `footer`, `number`, `header_image`, `footer_image`; rules: lines wholly in the top/bottom `edge_cut` band (4%), page numbers, top-band DOI lines, text repeated at the same edge position on nearby pages |
| Captions | `figure_title`, `table_title`, `chart_title`; rule: a paragraph that opens with a label ("Figure 3.", "Table 2") when the model did not mark its first line; the model decides the extent when it did |
| Figure labels | PDF lines inside `image` or `chart` |
| Tables, footnotes, margin notes | `table`, `footnote`, `aside_text` |
| Displayed equations | `formula` and its matching `formula_number` |
| Code and algorithms | PDF code rules and `algorithm` |
| Small or rotated text | PDF rules for lines without a model match |
| Review line numbers and first-page metadata | PDF rules; on a first page everything above the earliest of an abstract heading, the model's `abstract` region and the first run of prose is `front` (the title too) |
| Labelled blocks, side columns, biographies, cover pages, table notes | PDF rules (0.2.19): blocks opened by Keywords, ARTICLE INFO, Key Points, Citation, publisher notes; text outside the text columns; author biographies; repository and publisher covers; "Note:" under a table. A table of contents is kept. |
| PDF artifacts | Not excluded (0.2.20): MuPDF does not pass `/Artifact` marks to structured text; page numbers and headers are excluded by kind |
| Ruby | Dedicated rule and setting removed |

Text, titles, abstracts, contents, and references are retained. Seal detections are unused.

## Goldfish analysis and decisions

- Drawn order and inferred types serve different consumers. Keep the figure and reference
  index paths independent. Use the same final line order for selection and page search.
- Project model regions into the PDF's unrotated coordinates. Cache regions by page
  and reuse them across selection, search, and exclusion setting changes. Successful
  empty detection leaves the model-controlled classes unassigned. Report execution
  failure to the user while continuing with PDF-only exclusions.
- Find gaps between columns. Reorder only where extraction repeatedly crosses a
  confirmed boundary (0.2.20: one repair, `correct_stream_order`, for every consumer).
  Headers, footers and edge text stay where the PDF has them (0.2.20). Test valid
  native order, interleaving, rotation and CropBox.
- A full XY-cut sort was set aside to preserve publisher order when it is sound.
  Falling back to the old layout classifier was set aside to avoid two competing
  authorities for model-supported exclusions.
- The first implementation covers local Windows development and evaluation. Windows
  distribution and changes to link destination resolution are separate.

Model source and label definitions are in the official PaddlePaddle repository.
[PP-DocLayout-S inference configuration](https://huggingface.co/PaddlePaddle/PP-DocLayout-S/blob/d57ac8cee45e9f07c432e5335870bd04535d2014/inference.yml)

## Local evaluation

On Windows CPU, 12 pages across one English and one Japanese paper completed
without a model error. The median later-page time for text analysis and selection
was 63 ms on the previous code and 452 to 520 ms across two runs with the model.
The first model page took 3.1 to 3.5 s, including initialization.

On page 6 of each paper, manual line labels marked 52 of 120 lines for exclusion.
The previous rules missed nine of these lines and the model-based flow missed four.
Both kept all 68 lines marked for retention. The new misses were two caption
lines from the same Japanese table and two page numbers. This small sample
does not estimate corpus-wide performance.
[Vaswani et al. (2023), English sample](https://arxiv.org/abs/1706.03762v7) · [Miyata et al. (2024), Japanese sample](https://doi.org/10.5715/jnlp.31.590)

---

# PDF 解析の汎化 (Paper PDF Viewer)

* **Author:** mkto3510
* **Date:** 2026-11-23
* **状態:** brainstorm 完了．次は `/egm:egm-draft` で設計文書にする．検証用コーパスの一覧 (Zotero の文献名を含む) は公開リポジトリに入れず，リポジトリ外で管理する．

## Overview

Paper PDF Viewer の「図表キャプションの検出」と「本文中の引用から参考文献への移動」を，雑誌や年代が違う論文でも動くようにする．いまは，(1) 最初のクリックから移動できるまでが遅い，(2) 対応できる書式が少ない，という 2 つの不満がある．方式はルールベースのまま (機械学習は使わない，オフライン)．特定の文献に合わせず，汎化性能と速さを優先する．誤検出と見落としは 50:50 で扱う．

進め方は，Zotero の蔵書から抽出した 180 件の検証用 PDF (ローカル専用，6 バッチ × 30 件) を使い，「処理する → おかしい結果を見る → 別のサブエージェントが PDF 画像から正解を作る → 正解を出すよう直す」を繰り返して，正解データを蓄積する．

## Analysis (Goldfish 7 視点の指摘を統合．注: コードは実行しておらず，行番号は未再確認)

### 1. 遅さの原因は「走査の順序」である
- 参考文献は最終ページから逆順に走査し，ページ 0 に達するまで何も公開しない (`citations.py` の `ReferenceIndex`)．10 ページの論文も 300 ページの本も，最初のクリックまで全ページ分待つ．
- 図表は先頭から前方に走査し，全ページが終わるまで結果を返さない (`pdf.py` の `figure_step`，`figure_targets`)．2 ページ目の図への移動が，700 ページ目の走査を待つ．
- したがって，1 ページ当たりの処理を速くしても，最初の移動までの時間は縮まらない．速さの指標は「最初のクリックから使える移動までの時間」にする．
- 1 ページ分だけで図を解決する経路 (`named_figure_target`) が既にある．参考文献には対応するものがない．

### 2. 現状では出力を採点できない
- 引用はクリック駆動 (`citation_at`) で，ページ上の全引用を列挙する関数がない．キャプションと参考文献の結果は非公開の内部構造にある．
- 「段落」には第一級の対象がなく，`select()` の副産物として生じるだけである．
- 採点には，副作用のない公開関数 `captions(page)`，`mentions(page)`，`reference_entries()` が先に必要．

### 3. 再現率が測れない
- 「おかしい結果」だけを正解にする方式では，見えない見落とし (何も出ない) が拾えない．ランダム監査の量が未定のままでは，70/80/95% の線が測れない．
- 7割・8割・95% の対象 (適合率，再現率，F1，項目単位か文書単位か) が未定．開発用バッチで 95% に達しても，汎化の証拠にならない．

### 4. 書式の限界は，しきい値ではなく語彙とデータ表にある
- 図表ラベルは fig/figure/table/図/表のみ．Plate，Scheme，写真，Abbildung，Tabelle などは，行の保護には使われるが移動先にならない．
- 数字の引用は `[n]` 形式のみ．上付き数字 (Nature，Science，Annual Reviews，日本の学会誌に多い) は，文字サイズ情報を捨てているため検出できない．`(1)`，`(1,2)`，`1990a,b` も未対応．
- 数字の参照は，参考文献の領域がちょうど 1 つの場合だけ解決する．章ごとの文献表を持つ本では移動できない．
- 段組みは 2 段まで，縦書きは移動の対象外．スキャン PDF では図の近接証拠が消える．絶対値 (pt) と文字サイズ比の定数が混在している．

### 4'. 重複と不整合
- 抽出が 3 経路 (`_read_lines`，`_index_rows`，`_edge_keys`)，`classify_captions` が 2 回，本文サイズの推定が 3 通り，端の帯の判定が 2 か所にある．同じページで結果が食い違いうる．
- ホバーのたびに，全規則の分類と `get_cdrawings` が走る．

### 5. スキャン状態が結果を左右する
- `figure_step` は参考文献に入ったかを持ち越す．見出しを 1 つ見落とすと，以降の全ページのキャプションが変わる．走査経路 (一括と 1 ページ) で同じクリックの結果が変わりうる．

### 6. 検証用コーパスの構造的な問題
- 同じ出典 (Encyclopedia of Volcanoes，Treatise on Geophysics，活断層研究，Nature，Icarus，BSSA，JGR，EPSL，地学雑誌，TGRS，Science) が開発用・検証用・最終試験用にまたがる．最終試験は「未知の書式」ではなく「同じ書式への転移」を測る．
- 報告書 2 件 (BeiDou) はほぼ同一．会議論文・学位論文は 4 件ずつで，種別ごとの指標は意味を持たない．書籍が論文に分類されている 1 件がある．
- 1 文書内の項目は相関する．独立な単位は PDF であり，30 文書のバッチでは 1 文書が 3.3 ポイントを動かす．PDF 単位のブートストラップ区間を併記する．
- 2 人のラベラーは同じモデルなので，一致しても共通の誤りは見つからない．
- 1874 年，1927 年の本や 100 MB 超の本は，テキスト層がない可能性がある (OCR は ML 扱いで対象外)．別枠にして採点から外す．
- 蔵書は地球科学に偏る．「汎化」の主張には，この範囲の限定を付ける．

### 7. 評価用ハーネスの前提
- CI は公開リポジトリで `tests/check_*.py` をすべて実行する．実 PDF のハーネスは別名 (`tools/corpus_run.py` など) にする．`/data/` が `.gitignore` にあるので，コーパス置き場は別の名前にする．
- 画像から得られるのは位置の概算で，正確な座標ではない．ラベルは「原文の断片 + n 番目の出現」で持ち，取り込み時に PyMuPDF で枠を固定する．

## 対立した見解と，その整理
- **共通ページ解析を先に作るか，増分で直すか:** 設計・構造の視点は共通化を，zoom-out は時期尚早とした．→ 走査順の修正と `_index_rows` のページ単位キャッシュを先に行い，共通化 (`PageLayout`) は挙動不変のリファクタとして後で行う．しきい値の変更と混ぜない．
- **評価の規模:** zoom-out は 1 バッチ 30 件 (開発 15・保留 15・ラベラー 1 人・10% 抜き取り) を提案．他は 180 件・独立ラベルを前提にした．→ 解決していない．所有者の判断 (コスト対信頼度)．中間案: 180 件のマニフェストは作り，リンクの単位だけをラベルし，バッチ 1〜2 から始め，検証用と最終試験用のラベルは停止判定が必要になった時点で作る．
- **指標:** 適合率・再現率・F1 を別々に報告し，採否は種別ごとの min(適合率, 再現率) で判定，F1 は同点時の参考にする (50:50 の方針と整合)．

## 発明的な提案 (価値 / コストの順)
1. 2 段階の絞り込みと早期終了: まず文字だけの軽い走査で候補を集め，幾何の分類器は候補ページにだけ，現在のページから順に使う．
2. 埋め込みリンク注釈: 実行時の近道と，新しい出版社 PDF の無料の正解に使う．ただし古い論文と日本語誌には効かず，汎化の証拠にはならない．
3. 正解なしの自己整合性指標 (図番号の連続，参考文献番号の連続，対応のない言及，一意に解決できない著者年引用)．ただし再現率側の指標には，必ず適合率側の指標を組にする．
4. 文書単位の統計 (本文サイズ，余白・段組みの分布) を 1 回だけ求め，定数を本文サイズの倍数で表す．章ごとに計算する．
5. 候補の総合得点 + 1 つの動作点．しきい値の散在をやめる．
6. 文書単位の引用書式の投票 (`[n]` / 著者年 / 上付き)，キャプション書式の投票．

## Goals vs. Non-Goals

* **In-Scope Goals:**
  - 最初のクリックから使える移動までの時間の短縮 (走査順の修正)
  - 引用 → 参考文献，図表の言及 → キャプションの対応書式の拡大 (ラベル語彙，上付き数字，著者年の変種，章ごとの文献表，3 段組み)
  - 実 PDF の採点ハーネス，正解データの蓄積，バッチによる開発・検証・最終試験
  - 翻訳に渡す段落 (本文・キャプション) の列挙と正解データ (所有者の決定で範囲に追加)
- **Out-of-Scope Non-Goals:**
  - 機械学習，OCR，クラウド処理
  - 特定の論文に合わせた調整
  - 翻訳・ハイライト・保存の経路の変更

## Alternatives Weighed

- 閾値を緩めるだけの増分改修: 遅さの根本原因 (走査順) に効かず，書式の限界 (語彙の表) にも効かない．不採用の理由は技術的な効果の欠如．
- 最初から全ページの共通解析パスを作る: 重複の解消には有効だが，主な不満 (遅さ) を直すのに必要ない．先送り．
- 機械学習によるレイアウト解析: 所有者が不可と判断 (オフライン・ビルド環境の制約)．

## Key Decisions & Staging for Next Steps

### 確定済み (所有者の回答)
- ルールベース，レイアウト解析は可，機械学習は不可．
- 180 件を 6 バッチに分割 (開発 1〜3，検証 4〜5，最終 6)．
- 正解づくりは，改修する Claude とは別のサブエージェント (盲検) が行い，独立にもう 1 回ラベルし，不一致だけ所有者が確認．ランダム監査は「ほどほど」．
- 正解の単位: リンクは引用文献 1 件・図表 1 件．翻訳に渡す文書は段落単位 (所有者の決定で範囲に入れる．決定事項の表を参照)．
- 合格線: 7割で及第，8割で十分，95% 前後で打ち切り．
- 誤検出と見落としは 50:50．速さは「不満を持たない程度」．

### 追加の決定 (2026-11-23, 絞り込み)
- 速さの現状: 「クリック → ハイライト → 移動」に数秒かかる．数値目標はまだ無い．段階 0 の計測で現状値を測り，その後に決める (仮置き案: 2 回目以降の移動は 1 秒未満，初回も数秒より明確に短く．要確認)．
- 一意に決まらない対象 (論点 5): 低い確信，または複数候補のときは「候補の一覧を出す」．「何も起きない」も「最良の推測へ移動」も採らない．**新規の画面 (候補リスト) が必要になる**ため，段階 1 とは別の作業として扱い，範囲に入れる．
- 早期終了 (走査順の修正) の例外: 極端に特殊な文書 (章ごとの文献表を持つ本，付録の後ろに文献表がある論文など) は諦める．ただし，早期終了で参考文献が見つからない場合は，全ページ走査へ戻す退避だけは残す (誤って「文献なし」と判定しないため)．
- これで論点 4 は数値のみ，論点 5 は決定済み，論点 4 の定義 (最初のクリックから使える移動まで) は残る．

### 実装の順序案 (各段階で出荷可能)
**所有者の決定 (2026-11-23): 最初の作業は「走査順の修正」．採点基盤は後回しにし，計測 (段階別の時間・最初の移動までの遅延) だけを先に入れて効果を実測する．** 下の段階 1 から着手し，段階 0 は「計測」だけに縮める．段階 3 以降に必要な決定 (下の 1〜10 のうち 1，2，3，6，7，8，9，10) は，段階 1 の完了後に決める．速さの数値 (4) と，一意に決まらない対象の扱い (5) は段階 1 で必要になる．
- **段階 0 (計測と定義)**: 用語集・採点の定義，段階別の時間計測，マニフェスト (キー・パス・sha256・ページ数・テキスト層の有無)，約 10 件の実 PDF で最初の移動までの遅延を測定し，数値目標を決める．
- **段階 1 (走査順)**: `_index_rows` のページ単位キャッシュ → 参考文献の早期終了 (章ごとの文献表を持つ本は例外) → 図表の遅延解決 (現在ページ → 隣接 → ラベルを含むページ) → 段階的な公開．
- **段階 2 (書式の拡大)**: 欠けている書式ごとに 10〜15 個の合成 PDF → ラベル語彙の拡張と `LEGACY_LABEL` の移動先化 → 上付き数字 (スパンのサイズ・フラグを保持) → 列挙関数 `captions`/`mentions`/`reference_entries`．
- **段階 3 (ハーネスと正解)**: `tools/corpus_run.py`，自己整合性指標，ラベル形式 (1 ページ 1 ファイル，`complete` フラグ，文書 ID は sha256 先頭 16 桁，出所の記録)，採点器．
- **段階 4 (共通ページ解析と調整)**: `geometry.py`/`sections.py` の分離 → `PageLayout` (挙動不変) → ページごとの結果を純関数化 → 1 コミット 1 変更 + 規則ごとのフラグで調整．
- ロールバック: 段階ごとの関数フラグと旧実装を 1 リリース残し，ハーネスで 2 つの JSON を比較する．キャッシュキーに解析エポックを追加する (`update_rules` が `layout_cache` と図表の索引を消していない問題も直す)．永続キャッシュは今は作らない．

### 決定事項 (論点 1〜10，2026-11-23 に所有者が回答)
| # | 論点 | 決定 |
|---|---|---|
| 1 | 評価の規模 | マニフェストは 180 件．正解はバッチ 1，2 から作り，バッチ 3〜6 は停止判定が必要になった時点で作る． |
| 2 | 翻訳の段落 | **今回の範囲に入れる** (レビューの推奨は「外す」だった)．段落の列挙関数と，段落の定義が追加で必要になる． |
| 3 | 合格の指標 | 種別ごとの min(適合率, 再現率) で判定．適合率・再現率・F1 は別々に報告，PDF 単位のブートストラップ区間を併記． |
| 4 | 速さ | 指標は「クリックから移動まで」の中央値と p95．現状を計測してから数値を決め，それまでは悪化させない．仮置き目標は 2 回目以降が 1 秒未満． |
| 5 | 一意に決まらない対象 | 候補の一覧を出す (新しい画面が必要)． |
| 6 | スキャン PDF | **使わない** (テキスト層のない PDF はコーパスから外し，代わりの文献で置き換える)．要確認: 実際にテキスト層がない文献の特定 (1874 年・1927 年の本，100 MB 超の本など)． |
| 7 | 最終試験と打ち切り | バッチ 6 は最大 3 回．検証用と最終用が 95%，または改善が 3 回連続 1 ポイント未満で打ち切り．開発用 (1〜3) の成績は判定に使わない． |
| 8 | 保存先 | リポジトリ外の専用フォルダ (パスはこの文書に書かない)．PDF は Zotero 側の保管場所を参照． |
| 9 | 同じ出典の分散 | **現状のまま** (各バッチが全体の縮図)．ただし最終試験は「同じ書式への転移」を測ることになり，未知の書式への汎化は測れない点を結果の読み方に明記する．コーパス一覧中で，書籍が論文に分類されている 1 件は種別を直す． |
| 10 | ランダム監査 | 1 文書につきランダム 3 ページ (1 バッチ約 90 ページ) を全数ラベルする．それ以外のページは「回帰のみ」． |

### 段落の定義 (論点 2 を「入れる」にしたことによる追加決定)
- 単位: 本文とキャプションの段落 (回答の文言は「本文・キャプション」)．
- ページや段をまたぐ段落は 1 つに結合して正解にする．
- キャプション (やり直しの回答): **キャプションだけを選択したときは翻訳に渡す．本文と一緒に選択したときは除外する．** 正解の段落には「キャプション」の種類を付け，選択の状況 (キャプションのみ / 本文と混在) の 2 通りで期待される出力を持つ．現行のコードが既にこの動作かどうかは，段階 0 で確認する．
- 脚注・表のセル・数式・コード・ヘッダー/フッター (やり直しの回答): **段落だけを正解にし，それ以外は採点しない．** 分類の誤りは，段落の不一致 (翻訳に混入した，または本文が欠けた) として間接的に現れる．
- 段落の照合は，正規化した文章の類似度 (しきい値は事前に決める)．`Line.paragraph` (MuPDF のブロック番号) は `block_id` に改名する．
