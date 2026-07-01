# congressdata

参議院本会議の投票データを自動収集し、CSV / JSON ファイルとしてリポジトリ内に蓄積するツールです。

## 概要

- 参議院公式サイト（sangiin.go.jp）から本会議の記名投票データをスクレイピング
- 議員ごと・法案ごとの賛否（賛成 / 反対 / 無効）を収集
- 議員情報（政党・選挙区・任期等）は会期ごとのスナップショットとして蓄積し、取得日時・取得元を記録
- 公式サイトから議員情報が消失している場合、過去の取得データや Wayback Machine 等のアーカイブから補完
- GitHub Actions により定期実行（毎週月曜 10:00 JST）、または手動実行が可能

### 対象データ

- **対象期間**：2024年10月以降（第214回国会〜）
- **対象議会**：参議院本会議
- **投票種別**：記名投票のみ（起立採決はスキップ）

---

## ファイル構成

```
congressdata/
├── scraping.py                  # スクレイピングクラス（ScrapingConcillors）
├── main.py                      # メイン実行スクリプト（差分更新・補完ロジック）
├── requirements.txt             # 依存ライブラリ
├── config/
│   ├── archive_urls.json        # 【手動編集】会期ごとのアーカイブURL登録ファイル
│   └── csv_fields.json          # 【手動編集】votes_*.csv に含める議員マスター項目の指定
├── data/                        # 【自動生成】出力先
│   ├── votes_214.csv                      # 第214回国会の投票データ
│   ├── members_214.json                   # 第214回国会の議員情報マスター（official/missing）
│   ├── members_214_archive.json           # 第214回国会のアーカイブ補完分（archiveのみ。あれば生成）
│   ├── members_214_update_20260616.json   # 同会期で検出された議員情報の変更ログ
│   ├── votes_217.csv
│   ├── members_217.json
│   └── ...
└── .github/
    └── workflows/
        └── update.yml           # GitHub Actions 定義
```

`config/` は人間が手動で編集する設定ファイル、`data/` はプログラムが自動生成・更新するファイルという役割分担です。

---

## 出力形式

### 投票データ（`data/votes_{会期番号}.csv`）

会期ごとに1ファイル。列は「投票ページから直接わかる情報（第1層）」と「議員マスターから補足する情報（第2層）」に分かれています。

| 行 | 内容 |
|----|------|
| 1行目 | 法案ID（例：`217-0620-v001`） |
| 2行目 | 法案名 |
| 3行目 | 投票日 |
| 4行目 | 投票結果ページURL / 列見出し |
| 5行目以降 | 議員ごとの情報・投票行動 |

**第1層（投票ページ由来。常に固定の4列）**

| 列 | 内容 |
|----|------|
| 1列目 | 議員名 |
| 2列目 | 会派（その会期で最後に確認された表記） |
| 3列目 | 会派変更履歴。例：`令和7年6月20日: 自由民主党→自由民主党・無所属の会`。複数回変化した場合はカンマで連結。変化がなければ空文字 |
| 4列目 | 無効票率（いわゆる「欠席率＋棄権率」。下記の注意点参照） |

**第2層（議員マスター由来。`config/csv_fields.json` で指定した項目が、指定した順番で5列目以降に挿入される）**

`config/csv_fields.json` を編集することで、`members_*.json` のどの項目を CSV に含めるか・何列目に置くかを後から自由に変更できます。デフォルトでは選挙区・任期満了・URL・出典・出典URLの5項目を出力する設定にしています。

第2層の列の後ろに、各法案への投票行動（賛成 / 反対 / 無効 / 空白=起立採決）が続きます。

> **注意**：`config/csv_fields.json` の項目構成を変更すると、既存CSVとの列数が合わなくなるため、その会期は次回実行時に全データが再取得され、CSVが新しい列構成で上書きされます（進行中会期の場合、最新実行時点で取得できた法案のみのCSVになります。過去の法案データを保持したい場合は構成変更前にバックアップを推奨します）。

### 議員情報マスター（`data/members_{会期番号}.json` / `data/members_{会期番号}_archive.json`）

議員情報は取得元（出典）に応じて2つのファイルに分けて保存されます。

- **`members_{会期番号}.json`**：公式サイトから取得できた議員（`source: "official"`）と、公式・アーカイブのどちらからも取得できなかった議員（`source: "missing"`）を保持するマスターファイルです。実行ごとに公式サイトから取得した内容で上書きされ、会期中に新たに登場した議員（繰り上げ当選等）もここに追加されていきます。
- **`members_{会期番号}_archive.json`**：`config/archive_urls.json` 経由のアーカイブURLや、過去に取得済みの自前データから補完した議員（`source: "archive"`）のみを保持します。既存ファイルがある場合はマージしたうえで上書きされるため、過去に補完した議員の情報が後の実行で消えることはありません。

```json
{
  "山添拓": {
    "sect": "日本共産党",
    "url": "https://www.sangiin.go.jp/.../profile/....htm",
    "district": "比例",
    "term": "令和10年7月25日",
    "change": "",
    "source": "official",
    "source_url": "https://www.sangiin.go.jp/japanese/joho1/kousei/giin/217/giin.htm",
    "fetched_at": "2026/6/16"
  }
}
```

| キー | 内容 |
|------|------|
| `sect` | 会派。投票ページの表記をもとに、その会期で最後に確認された値が入る |
| `change` | 会期内で会派表記が変化した履歴の文字列（CSVの3列目と同じ値）。変化がなければ空文字 |
| `source` | `official`（公式サイトから取得）/ `archive`（アーカイブから取得・補完）/ `missing`（どこからも取得できず投票データのみ判明）。CSV内にも同じ値を持つ `source` 列がある |
| `source_url` | 実際に取得したページのURL |
| `fetched_at` | 取得日（`self.today` 形式） |

CSV側に既に `source` 列（議員ごとにどの経路で情報が埋まったかを示す）があるため、CSV内に別途マーカー行を追加することはせず、ファイル名の分離のみで出典を明示しています。

### 議員情報の変更ログ（`data/members_{会期番号}_update_{YYYYMMDD}.json`）

既存マスターと比較して `district`・`term`・`url` のいずれかが変化した議員がいた場合のみ生成される差分ファイルです。変化がなければファイルは作られません。新規登場した議員（マスターに存在しなかった議員）は「変更」ではなく「追加」として扱われ、このログには含まれません。

会派（`sect`）の変化はこの仕組みとは別に、`members_*.json` の `change` フィールド（投票ページの表記推移をもとにした履歴文字列）で管理されています。

```json
{
  "_detected_at": "2026/6/16",
  "_compared_against": "members_217.json",
  "_changed_count": 1,
  "changes": {
    "○○太郎": {
      "before": {"district": "比例", "term": "令和10年7月25日", "url": "..."},
      "after":  {"district": "東京", "term": "令和10年7月25日", "url": "..."}
    }
  }
}
```

---

### CSV第2層の項目を指定する（`config/csv_fields.json`）

`votes_*.csv` に追加する議員マスター項目を、順番つきで指定します。

```json
{
  "fields": [
    "district",
    "term",
    "url",
    "source",
    "source_url"
  ]
}
```

指定できる項目名は `members_*.json` のキーと同じです（`district`・`term`・`url`・`source`・`source_url`・`fetched_at` など）。`members_*.json` 側に項目が増えても、ここに追記しない限り CSV には反映されません。配列の順番がそのまま列の並び順になります。

---

### 過去会期の議員情報を遡って取得する（バックフィル）

`main.py` 実行のたびに、投票データの差分更新処理が終わった後、`backfill_members()` が自動的に走ります。これは公式サイトの議員一覧ページ（`giin.htm`）を会期番号の大きい方から1つずつ遡ってアクセスし、`members_{会期番号}.json` がまだない会期があれば新規生成する処理です。

```
1. touhyoulist.html から取得できる最大会期番号を起点にする
2. その番号から1ずつ会期番号を減らしながら、
   https://www.sangiin.go.jp/japanese/joho1/kousei/giin/{番号}/giin.htm
   にアクセスする
3. 各会期について：
   - 既に members_{番号}.json が存在する → スキップ
   - ページが404、または議員一覧テーブルが見つからない → スキップ
   - 取得できた → members_{番号}.json を新規生成
4. 上記いずれであっても「スキップ」が7回連続したら、その時点で遡り処理を終了する
   （取得に成功するとカウントはリセットされる）
```

初回実行時は会期番号が現在閲覧可能な範囲（2026年6月時点では216〜221回）まで遡って一括取得され、それ以前の会期は公式ページが存在しないため、すぐに7連続スキップで終了します。2回目以降の実行では、既に取得済みの会期はファイルが存在するため「スキップ」として数えられ、やはり数回ですぐに終了する軽量な処理になります。

このバックフィル処理は議員情報（`members_*.json`）のみを対象とし、投票データ（`votes_*.csv`）の取得は行いません。投票データの取得・補完は通常の差分更新ロジック（前述）に従います。

---

## 議員情報の補完ロジック

公式サイトの議員一覧ページ（`giin.htm`）は、会期終了から時間が経つと閲覧できなくなることがあります（2026年6月時点では216〜221回のみ閲覧可能）。これに対応するため、以下の順で補完を試みます。

```
1. 公式サイトから当該会期の議員一覧を取得
   → 取得できた議員: source = "official"

2. 取得できなかった議員について、過去に保存済みの
   data/members_{会期番号}.json があれば、そこから補完
   → source = "archive"

3. config/archive_urls.json に当該会期のアーカイブURLが
   登録されていれば、そのURLからも取得を試みる
   → source = "archive"

4. それでも情報がない議員は空欄のまま
   → source = "missing"
```

### 過去会期のアーカイブURLを登録する方法（手動運用）

1. [Wayback Machine](https://web.archive.org/) で該当会期の `giin.htm` のアーカイブを探す
   - 例：第214回国会 → `https://web.archive.org/web/20241101211141/https://www.sangiin.go.jp/japanese/joho1/kousei/giin/214/giin.htm`
2. `config/archive_urls.json` に会期番号をキーとして追記する

```json
{
  "214": "https://web.archive.org/web/20241101211141/https://www.sangiin.go.jp/japanese/joho1/kousei/giin/214/giin.htm"
}
```

3. commit & push する
4. 次回のワークフロー実行時に自動で取得・補完される

Wayback Machine の検索・スクレイピングは応答が遅くレート制限もあるため、自動探索ではなく手動でURLを見つけて登録する運用にしています。

---

## 自動実行のロジック（`main.py`）

### 実行タイミング

- **定期実行**：毎週月曜 10:00 JST（GitHub Actions スケジュール）
- **手動実行**：GitHub Actions の `workflow_dispatch` から随時実行可能

### 差分更新ロジック

| 条件 | 処理 |
|------|------|
| 終了済み会期 ＋ CSVあり ＋ アーカイブURL適用済み（または未登録） | 既存CSVの第2層（議員情報列）に空欄があり、`members_XXX.json` 側に値があれば補完してから次の会期へ |
| 終了済み会期 ＋ CSVあり ＋ **未適用のアーカイブURLが新規登録された** | 投票データは再取得せず、議員情報スナップショット（`members_XXX.json`）のみアーカイブから再補完し、続けて上記と同様にCSVの空欄を補完 |
| 終了済み会期 ＋ CSVなし | 全データ取得 → 議員情報補完 → CSV・JSON保存 |
| 進行中会期 | 全データ取得 → 既存CSVと法案IDを比較し新規分のみ追記 → 議員情報補完 → CSV・JSON保存 |
| 記名投票なし（起立採決のみ） | スキップ |

完結済み会期に対して `config/archive_urls.json` へ新しいURLを追記すると、次回実行時に投票データを再スクレイピングすることなく、議員情報（`members_XXX.json`）だけが軽量に再補完されます。判定は「登録URLが既存スナップショットのどの議員の `source_url` にも含まれていない」ことをもって「未適用」とみなしています。

また、`main.py` は実行のたびに `backfill_members()`（後述）を投票データ処理より先に実行します。これにより、たとえば214回の `members_214.json` が今回新たに作られた場合でも、続く投票データループの中で214回のCSV補完（`fill_csv_member_fields_from_master`）にそのデータをすぐ利用できます。CSV補完は「セルが空文字で、かつ `members_XXX.json` 側に値がある場合のみ」上書きする仕組みのため、既に値が入っているセルや投票結果そのものには影響しません。

---

### `main.py` の主要関数

| 関数 | 説明 |
|------|------|
| `get_target_sessions()` | 参議院サイトから会期一覧を取得し、対象期間以降の会期を返す |
| `load_archive_urls()` | `config/archive_urls.json` を読み込む |
| `load_csv_fields()` | `config/csv_fields.json` を読み込み、CSV第2層に出力する項目名リストを返す |
| `augment_table_with_member_fields(table, sc, csv_fields)` | `build_table()` の結果（第1層）に、議員マスター由来の列（第2層）を追加する |
| `load_members_json(num)` | `members_XXX.json`（公式/missingのマスター）を読み込む |
| `load_members_archive_json(num)` | `members_XXX_archive.json`（アーカイブ補完分）を読み込む |
| `load_members_combined(num)` | 上記2ファイルをマージした辞書を返す（同名議員はarchive側を優先） |
| `diff_members(old, new)` | 既存マスターと新データを比較し、`district`・`term`・`url` の変更があった議員を抽出する |
| `save_members_json(sc, num)` | `CVL_concillors` を `source` に応じて `members_XXX.json`（official/missing）と `members_XXX_archive.json`（archive）に振り分けて保存する。マスター側の変更があれば `members_XXX_update_YYYYMMDD.json` も生成する |
| `has_unapplied_archive_url(num, archive_urls)` | アーカイブURLが既存マスターに未適用かどうかを判定する |
| `refresh_members_only(num, archive_urls)` | 完結済み会期について、投票データは取得せず議員情報のみアーカイブから再補完する |
| `save_votes_csv(sc, num, csv_fields)` | 投票データを CSV として保存する（既存があれば法案列を差分マージ。列構成が変わった場合は全件上書き） |
| `fill_csv_member_fields_from_master(num, csv_fields)` | 既存CSVの第2層（議員情報列）のうち空文字のセルだけを、`members_XXX.json` の値で補完する。投票結果や既に値があるセルには影響しない |
| `get_latest_session_number()` | `touhyoulist.html` に掲載されている会期番号のうち最大のものを返す（バックフィルの起点に使う） |
| `backfill_members(start_number=None)` | 会期番号を遡りながら議員情報マスターを生成する。スキップが7回連続したら終了する |

---

## 主要クラスと関数

### `ScrapingConcillors`（`scraping.py`）

参議院サイト（または指定したアーカイブURL）からデータを収集するクラスです。

#### 主要メソッド

| メソッド | 説明 |
|----------|------|
| `input_CVL_session(session)` | 対象の会期番号を指定する（例：`217`） |
| `ret_CVL()` | 指定会期の法案・投票・議員情報（公式サイト分）を一括取得する |
| `ret_ids()` | 法案一覧を取得し `CVL_bills` に格納する |
| `ret_votes()` | 全法案の投票行動を取得し `CVL_votes` に格納したうえで、会派表記の変化履歴を確定する |
| `ret_votes_id(id)` | 指定法案IDの投票行動を取得し、その時点の会派表記を履歴に記録する |
| `ret_concillors(url=None, source="official")` | 議員一覧ページから議員情報を取得する。`url` を渡せばアーカイブページからも取得可能。`source="archive"` で処理した議員名は `self.last_archive_names` に記録される |
| `fill_missing_concillors_from_archive(archive_members)` | 取得できなかった議員情報を、過去のスナップショット辞書から補完する。補完した議員名のリストを返す |
| `build_table()` | `CVL_bills` と `CVL_votes` から、投票ページ由来の情報（議員名・会派・会派変更履歴・無効票率）のみを含む二重リストを生成する。議員マスター由来の項目は含まない（`main.py` 側で付加する） |
| `table_to_csv(table, filepath)` | テーブルを CSV ファイルに出力する |
| `export_concillors()` | `CVL_concillors` をそのまま返す（JSON保存用） |
| `calc_absence_rate()` | 議員ごとの「無効票率」を計算する |
| `search_by_district(district)` | 選挙区名で議員を検索する（部分一致） |
| `search_by_sect(sect)` | 政党/会派名で議員を検索する（部分一致） |

#### 主要プロパティ

| プロパティ | 型 | 内容 |
|------------|-----|------|
| `CVL_bills` | `dict` | 法案情報。`{法案ID: {name, date, url, vote_type}}` |
| `CVL_votes` | `dict` | 投票行動。`{議員名: {法案ID: "賛成"/"反対"/"無効"}}` |
| `CVL_concillors` | `dict` | 議員情報。`{議員名: {sect, district, term, url, change, source, source_url, fetched_at}}`。`change` は会期内の会派表記変化の履歴文字列 |

#### 使用例

```python
from scraping import ScrapingConcillors

sc = ScrapingConcillors()
sc.input_CVL_session(217)  # 第217回国会を指定
sc.ret_CVL()               # 法案・投票・議員情報（公式）を一括取得

# 投票データ確認
print(sc.CVL_votes["山添拓"])
# → {'217-0620-v001': '反対', '217-0618-v001': '反対', ...}

# 会期内で会派表記が変化した議員を確認
for name, info in sc.CVL_concillors.items():
    if info.get('change'):
        print(f"{name}: {info['change']}")
# → 橋本聖子: 令和7年6月20日: 自由民主党→自由民主党・無所属の会

# 議員情報が取得できなかった議員を、過去のJSONから補完
import json
with open("data/members_213.json") as f:
    archive_members = json.load(f)
sc.fill_missing_concillors_from_archive(archive_members)

# Wayback Machine 等のアーカイブURLから直接補完
sc.ret_concillors(url="https://web.archive.org/web/.../giin.htm", source="archive")

# 「無効票率」ランキング
absence = sc.calc_absence_rate()
ranking = sorted(absence.items(), key=lambda x: x[1]['rate'], reverse=True)
for name, data in ranking[:5]:
    print(f"{name}: {data['rate']*100:.1f}%")

# 選挙区で検索
tokyo = sc.search_by_district("東京")
for name, info in tokyo.items():
    print(f"{name}（{info['sect']}）")
```

---

## セットアップ

### 必要なもの

- Python 3.11 以上
- GitHub リポジトリ（Actions 実行用。Settings → Actions → General → Workflow permissions を `Read and write permissions` にしておくこと）

### インストール

```bash
pip install -r requirements.txt
```

### ローカル実行

```bash
python main.py
```

---

## 既知の制限事項

- **起立採決**：議員個人の賛否データが公式に公開されないためスキップされます
- **「無効票率」について**：参議院公式サイトの賛成でも反対でもない「No vote」表示を集計したものです。欠席・棄権・議長職等のいずれかを区別できないため、厳密な「欠席率」「棄権率」ではなく、それらを併せたものである点に注意してください
- **議員情報の欠落**：公式サイトの議員一覧ページが消失している会期（2026年6月時点では215回以前）は、過去の自前データまたは `config/archive_urls.json` 経由のアーカイブからの補完に依存します。どちらにもデータがない議員は `source: "missing"` のまま空欄になります
- **アーカイブURLの登録は手動運用**：Wayback Machine への自動探索は応答速度・レート制限の観点から行っていません
- **会派の変化検出（仕組みA）**：`change` 履歴文字列は、同一会期内で投票ページに表示された会派表記が法案間で変わったタイミングを検出するものです。法案の日付（和暦）でソートして比較しているため、日付の取得・パースに失敗した法案がある場合は履歴の順序が崩れる可能性があります
- **その他項目の変化検出（仕組みB）**：`district`・`term`・`url` の変化検出は、実行タイミングが異なる2回のスクレイピング結果を比較するものです。会派(`sect`)はこの比較対象に含めていません（仕組みAで別途管理するため）
- **`csv_fields.json` 変更時の挙動**：項目構成を変更すると既存CSVと列数が合わなくなるため、その会期は新しい列構成で全件上書きされます。進行中会期で構成変更すると、その時点で取得できた法案のみのCSVになり、過去の法案列が失われる場合があります
- **バックフィルの「7連続スキップで終了」**：公式サイトに `giin.htm` が存在しない会期がたまたま7回未満しか連続しなかった場合（将来的に欠番が解消される、あるいは逆に断続的に存在する場合）、想定より手前で遡り処理が止まる可能性があります。このロジックは「直近の取得状況のチェック」を目的とした軽量処理であり、全会期の網羅的な取得を保証するものではありません
- **`members_*.json` のフル上書き**：マスターファイル（`members_XXX.json`）は、その実行時に取得・補完した `CVL_concillors` の内容（`source` が `official`/`missing` の議員）で毎回完全に上書きされます。`fill_missing_concillors_from_archive` 等で過去の情報を引き継がずに `CVL_concillors` を構築すると、以前マスターに含まれていた議員が消える可能性があります（通常の `run()` フローでは過去データを引き継ぐため問題になりません）

---

## ライセンス

MIT License