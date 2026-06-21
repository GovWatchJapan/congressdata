# congressdata

参議院本会議の投票データを自動収集し、CSV / JSON ファイルとしてリポジトリ内に蓄積するツールです。

## 概要

- 参議院公式サイト（sangiin.go.jp）から本会議の記名投票データをスクレイピング
- 議員ごと・法案ごとの賛否（賛成 / 反対 / 投票なし）を収集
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
│   └── archive_urls.json        # 【手動編集】会期ごとのアーカイブURL登録ファイル
├── data/                        # 【自動生成】出力先
│   ├── votes_214.csv                      # 第214回国会の投票データ
│   ├── members_214.json                   # 第214回国会の議員情報マスター（最新状態）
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

会期ごとに1ファイル。スプレッドシートと同様の構造を持つ二重リストです。

| 行 | 内容 |
|----|------|
| 1行目 | 法案ID（例：`217-0620-v001`） |
| 2行目 | 法案名 |
| 3行目 | 投票日 |
| 4行目 | 投票結果ページURL / 議員情報ラベル |
| 5行目以降 | 議員ごとの投票行動 |

| 列 | 内容 |
|----|------|
| 1列目 | 議員名 |
| 2列目 | 政党/会派 |
| 3列目 | 選挙区 |
| 4列目 | 任期満了日 |
| 5列目 | プロフィールURL |
| 6列目 | 会派変更フラグ（True/False） |
| 7列目 | 投票なし率（いわゆる「欠席率」。下記の注意点参照） |
| 8列目 | 議員情報の出典（`official` / `archive` / `missing`） |
| 9列目 | 出典元URL |
| 10列目以降 | 各法案への投票行動（賛成 / 反対 / 投票なし / 空白=起立採決） |

### 議員情報マスター（`data/members_{会期番号}.json`）

その会期について「現在判明している最新の議員情報」を保持するファイルです。実行ごとに公式サイト（またはアーカイブ）から取得した内容で上書きされ、会期中に新たに登場した議員（繰り上げ当選等）もここに追加されていきます。

```json
{
  "山添拓": {
    "sect": "日本共産党",
    "url": "https://www.sangiin.go.jp/.../profile/....htm",
    "district": "比例",
    "term": "令和10年7月25日",
    "change": false,
    "source": "official",
    "source_url": "https://www.sangiin.go.jp/japanese/joho1/kousei/giin/217/giin.htm",
    "fetched_at": "2026/6/16"
  }
}
```

| キー | 内容 |
|------|------|
| `source` | `official`（公式サイトから取得）/ `archive`（アーカイブから取得・補完）/ `missing`（どこからも取得できず投票データのみ判明） |
| `source_url` | 実際に取得したページのURL |
| `fetched_at` | 取得日（`self.today` 形式） |

### 議員情報の変更ログ（`data/members_{会期番号}_update_{YYYYMMDD}.json`）

既存マスターと比較して `sect`・`district`・`term`・`url` のいずれかが変化した議員がいた場合のみ生成される差分ファイルです。変化がなければファイルは作られません。新規登場した議員（マスターに存在しなかった議員）は「変更」ではなく「追加」として扱われ、このログには含まれません。

```json
{
  "_detected_at": "2026/6/16",
  "_compared_against": "members_217.json",
  "_changed_count": 1,
  "changes": {
    "橋本聖子": {
      "before": {"sect": "自由民主党", "district": "比例", "term": "令和10年7月25日", "url": "..."},
      "after":  {"sect": "自由民主党・無所属の会", "district": "比例", "term": "令和10年7月25日", "url": "..."}
    }
  }
}
```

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
| 終了済み会期 ＋ CSVあり ＋ アーカイブURL適用済み（または未登録） | スキップ |
| 終了済み会期 ＋ CSVあり ＋ **未適用のアーカイブURLが新規登録された** | 投票データは再取得せず、議員情報スナップショット（`members_XXX.json`）のみアーカイブから再補完 |
| 終了済み会期 ＋ CSVなし | 全データ取得 → 議員情報補完 → CSV・JSON保存 |
| 進行中会期 | 全データ取得 → 既存CSVと法案IDを比較し新規分のみ追記 → 議員情報補完 → CSV・JSON保存 |
| 記名投票なし（起立採決のみ） | スキップ |

完結済み会期に対して `config/archive_urls.json` へ新しいURLを追記すると、次回実行時に投票データを再スクレイピングすることなく、議員情報（`members_XXX.json`）だけが軽量に再補完されます。判定は「登録URLが既存スナップショットのどの議員の `source_url` にも含まれていない」ことをもって「未適用」とみなしています。

---

### `main.py` の主要関数

| 関数 | 説明 |
|------|------|
| `get_target_sessions()` | 参議院サイトから会期一覧を取得し、対象期間以降の会期を返す |
| `load_archive_urls()` | `config/archive_urls.json` を読み込む |
| `load_members_json(num)` | `members_XXX.json`（マスター）を読み込む |
| `diff_members(old, new)` | 既存マスターと新データを比較し、変更があった議員を抽出する |
| `save_members_json(sc, num)` | マスターを保存し、変更があれば `members_XXX_update_YYYYMMDD.json` を生成する |
| `has_unapplied_archive_url(num, archive_urls)` | アーカイブURLが既存マスターに未適用かどうかを判定する |
| `refresh_members_only(num, archive_urls)` | 完結済み会期について、投票データは取得せず議員情報のみアーカイブから再補完する |
| `save_votes_csv(sc, num)` | 投票データを CSV として保存する（既存があれば法案列を差分マージ） |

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
| `ret_votes()` | 全法案の投票行動を取得し `CVL_votes` に格納する |
| `ret_votes_id(id)` | 指定法案IDの投票行動を取得する |
| `ret_concillors(url=None, source="official")` | 議員一覧ページから議員情報を取得する。`url` を渡せばアーカイブページからも取得可能 |
| `fill_missing_concillors_from_archive(archive_members)` | 取得できなかった議員情報を、過去のスナップショット辞書から補完する |
| `build_table()` | `CVL_bills` と `CVL_votes` から二重リスト形式のテーブルを生成する |
| `table_to_csv(table, filepath)` | テーブルを CSV ファイルに出力する |
| `export_concillors()` | `CVL_concillors` をそのまま返す（JSON保存用） |
| `calc_absence_rate()` | 議員ごとの「投票なし率」を計算する |
| `search_by_district(district)` | 選挙区名で議員を検索する（部分一致） |
| `search_by_sect(sect)` | 政党/会派名で議員を検索する（部分一致） |

#### 主要プロパティ

| プロパティ | 型 | 内容 |
|------------|-----|------|
| `CVL_bills` | `dict` | 法案情報。`{法案ID: {name, date, url, vote_type}}` |
| `CVL_votes` | `dict` | 投票行動。`{議員名: {法案ID: "賛成"/"反対"/"投票なし"}}` |
| `CVL_concillors` | `dict` | 議員情報。`{議員名: {sect, district, term, url, change, source, source_url, fetched_at}}` |

#### 使用例

```python
from scraping import ScrapingConcillors

sc = ScrapingConcillors()
sc.input_CVL_session(217)  # 第217回国会を指定
sc.ret_CVL()               # 法案・投票・議員情報（公式）を一括取得

# 投票データ確認
print(sc.CVL_votes["山添拓"])
# → {'217-0620-v001': '反対', '217-0618-v001': '反対', ...}

# 議員情報が取得できなかった議員を、過去のJSONから補完
import json
with open("data/members_213.json") as f:
    archive_members = json.load(f)
sc.fill_missing_concillors_from_archive(archive_members)

# Wayback Machine 等のアーカイブURLから直接補完
sc.ret_concillors(url="https://web.archive.org/web/.../giin.htm", source="archive")

# 「投票なし率」ランキング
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
- **「投票なし率」について**：参議院公式サイトの「投票なし」表示を集計したものです。欠席・棄権・議長職等のいずれかを区別できないため、厳密な「欠席率」ではない点に注意してください
- **議員情報の欠落**：公式サイトの議員一覧ページが消失している会期（2026年6月時点では215回以前）は、過去の自前データまたは `config/archive_urls.json` 経由のアーカイブからの補完に依存します。どちらにもデータがない議員は `source: "missing"` のまま空欄になります
- **アーカイブURLの登録は手動運用**：Wayback Machine への自動探索は応答速度・レート制限の観点から行っていません
- **変更ログの比較対象**：議員情報の変更検出は `sect`・`district`・`term`・`url` の4項目のみを対象としています。これら以外の項目（`change` フラグ等）の変化は検出されません

---

## ライセンス

MIT License
