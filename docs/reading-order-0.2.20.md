# 0.2.20 の読み順とテキストの単純化

ページの文字の読み方，行のつなぎ方，クリックでの選択は SumatraPDF（`src/shared/EngineMupdf.cpp`，`src/TextSelection.cpp`）の処理をそのまま移した．閾値も SumatraPDF と同じである．自前で残したのは，崩れた文字の補正と単語ごとの断片の結合，段を行き来する順の補正だけである．行の種類の判定（レイアウトモデルと規則）は変えていない．段落分けと Artifact（本文外の印）の除外はやめた．

## 読み順の決め方

`selection.reading_order` が，表示・選択・翻訳・検索・簡易解析（`quick_text`）・文献と図表の索引のすべてで使う，ただ 1 つの読み順である．

1. MuPDF の構造化テキストを，描画の順のまま，SumatraPDF と同じ `TEXT_DEHYPHENATE` だけを立てて読む．
2. 各行の文字を SumatraPDF の規則で選ぶ（`sumatra.line_characters`）．
3. 崩れた文字を補正する．アクセントの合成，上付き文字の印，単語ごとの断片の結合（`_rejoin_word_pieces`），字間を空けた見出しの結合（`_join_spaced_headings`，`_close_spaced_letters`）．結合した見出しは，最初の 1 文字があった位置に置く．
4. PDF の順で続く，同じ印刷行の断片（別の文字オブジェクトの上付き文字やインライン数式）を，左から右に並べる．
5. 本文の行が左右の段を 3 回以上行き来していれば，その範囲だけ左の段，右の段の順に直す（`correct_stream_order`）．図の中の文字は判断に使わない．

これ以外の並べ替えはしない．

## SumatraPDF から移した規則

`paper_reader/sumatra.py` にまとめた．

| 規則 | SumatraPDF の関数 | 内容 |
|---|---|---|
| 読み取りの設定 | `NewTextPageOptions` | `FZ_STEXT_DEHYPHENATE` だけ |
| 文字の選び方 | `AppendStextTextBlock`，`AddCharUtf8`，`HasSeenGlyph` | ソフトハイフンを捨てる．次の文字までが文字の大きさの 0.1 倍未満の空白（字間の調整）を捨てる．同じ文字が面積の半分を超えて重なれば 2 つ目を捨てる（太字の重ね打ちや影）．表示できない文字は「?」．続く空白は 1 つにまとめる |
| 右から左の行の空白 | `MovedSpaceAfter` | 行頭に置かれた空白を，横に描かれた文字の後ろへ移す |
| 行のつなぎ方 | `IsSoftLineBreak`，`FirstWordWidth`，`EndsSentence` | 次の行との隙間が行の高さの 0.55 倍を超えれば改行．ブロック幅の 82% 未満の行は，次の行の最初の語（とその 0.3 倍の余白）が入る余地があるか，文末の記号で終われば改行．次の行の左端が 0.4 倍を超えてずれていれば改行．それ以外は空白でつなぐ |
| 行末のハイフン | `FZ_STEXT_LINE_FLAGS_JOINED` | 行末が `-`，U+00AD，U+2010，U+2011 なら，ハイフンを取って区切りなしでつなぐ |
| ページのつなぎ方 | `ExtractTextTemp` | ページの間は改行 |
| クリック位置の文字 | `FindClosestGlyphIn` | 文字の枠を整数に丸め，点を含む文字，なければ中心が最も近い文字．文字の中央より右なら次の文字の手前 |
| ダブルクリック | `GetWordBoundsAt` | 語の文字（`isWordChar`）の連なり．数字のコンマ区切りと小数点を含める |
| トリプルクリック | `SelectLineAt` | 改行から次の改行まで（空白でつながった行をまとめて） |

SumatraPDF と違う点は次の 4 つである．

- 字間の空白の判定で，隙間を x 方向ではなく行の向きに測る．横書きでは同じ結果になる．SumatraPDF のままでは縦書きや回転した行の空白がすべて消える．
- PyMuPDF の `rawdict` は `FZ_STEXT_LINE_FLAGS_JOINED` を出さないので，行の最後の文字から同じ条件で求める．
- ハイフンを取ってつないだ語が，文書のほかの場所でハイフン付きで印刷されているとき（`state-of-the-art` など），または次の行が大文字か数字で始まるときは，ハイフンを残す（自前の規則）．漢字・かなの行は空白なしでつなぐ．
- 読み順を並べ替えた所（段の補正など）では，PDF の次の行とつながっていないので改行にする（`_keep_joints`）．

ドラッグで中央を越えたら次の文字を含める処理と，コードの字下げを保つ処理は移していない．

## やめたこと

| 以前の処理 | 0.2.20 |
|---|---|
| 段落分け（`paragraphs.py`，`paragraph_breaks.py`）と，翻訳に渡すテキストの段落ごとの空行 | 行のつなぎ方（空白，ハイフン，改行）だけ．段落の境目は SumatraPDF と同じく改行になる |
| Artifact の印が付いた文字の除外（`artifacts.py`） | 除外しない．MuPDF は `/Artifact` の印を構造化テキストに渡さない（`pdf-op-run.c` のコメントで意図的と説明）．ページ番号やヘッダーは，行の種類（規則とモデル）で除く |
| 段組の領域（`reading_regions`）の順に並べる（簡易解析，文献の索引，縦書きのページ） | PDF の順．`reading_regions` は，行の種類やキャプションを段ごとに判定するためだけに使う |
| ヘッダー類をページの先頭へ，フッター類と欄外の縦書きを末尾へ移す | PDF の順のまま．選択と翻訳は，行の種類で除く |
| モデルのラベルを使う段の補正（`correct_layout_order`）と，ラベルを使わない段の補正（`correct_stream_order`）の 2 つ | `correct_stream_order` の 1 つ |
| 合字（ﬁ，ﬂ）を自前の表で分ける | MuPDF が分ける（`TEXT_PRESERVE_LIGATURES` を外した） |
| ダブルクリックの語を Qt（`QTextBoundaryFinder`）で決める | SumatraPDF の `GetWordBoundsAt` |

除外の判定は行ごとで，行の種類（`Line.kind`）だけを見る．段落分けをやめても，どの行を除くかは変わらない．

## MuPDF の機能の使い方

試験的（MuPDF 1.28 のヘッダーに experimental と書かれたもの）なものは使わない．

| 機能 | 判断 | 理由 |
|---|---|---|
| 合字の分解（`TEXT_PRESERVE_LIGATURES` を外す） | 使う | 自前の表と同じ結果になる |
| 行末ハイフンの印（`TEXT_DEHYPHENATE`） | 使う | SumatraPDF と同じ設定 |
| 段落の区切り（`TEXT_PARAGRAPH_BREAK`） | 使わない | SumatraPDF が使わない．手で付けた正解（7 文書）でも区切りすぎた |
| 段組の解析（`TEXT_SEGMENT`），構造タグ付け，表の格子 | 使わない | 試験的 |
| リンク先の解釈（`fz_resolve_link_dest`） | 使う | 名前付きの移動先も含めて，移動先のページと位置を，トリミングと回転を反映した座標で返す．以前は PDF の移動先を自前で読んでいた |
| 文書内リンク（`get_links`） | 使う（以前から） | PDF にリンクがあれば，自前の引用・図表の検出より先に使う |
| 検索（`fz_search_stext_page`，`fz_search_forwards` など） | 使わない | 試験的．大文字と小文字・アクセント記号・語全体の切り替えと，行のつなぎ方に合わせた検索は自前で行う |
| 選択とコピー（`fz_highlight_selection`，`fz_snap_selection`，`fz_copy_selection`） | 使わない | 崩れた文字の補正や行の種類による除外を通らず，語の区切りも SumatraPDF と異なる |
| 引用文献の索引，キャプションの判定 | 該当なし | MuPDF に同じ機能がない |

`TEXT_DEHYPHENATE` だけにしたので，以前の設定（`TEXTFLAGS_RAWDICT`）から次の 2 つも外れた．

- 読めない文字の CID（`TEXT_USE_CID_FOR_UNKNOWN_UNICODE`）：数式フォントの文字は，制御文字ではなく U+FFFD（「�」）になる．数式の行を見分ける規則（`symbols_only`）は U+FFFD も数える．
- 用紙の外の文字を切る設定（`TEXT_MEDIABOX_CLIP`）：用紙の外の文字も読む．

## 確かめたこと

- 回帰試験（`tests/check_*.py` の 13 本）はすべて通る．段落分けの試験 4 つは，行のつなぎ方の試験 1 つ（`check_line_joints`）に置き換えた．
- 手で付けた正解のある 7 文書（35 ページ）で，0.2.19 と比べて次の値は変わらない．行の種類の正解率 98.4%，読み順 99.6%，文献の引用 298/377，図表の参照 175/177．
