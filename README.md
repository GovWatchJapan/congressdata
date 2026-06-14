# congressdata

参議院本会議の投票データを自動収集し、Google スプレッドシートおよび CSV ファイルとして出力するツールです。

## 概要

- 参議院公式サイト（sangiin.go.jp）から本会議の記名投票データをスクレイピング
- 議員ごと・法案ごとの賛否（賛成 / 反対 / 投票なし）を収集
- Google スプレッドシートへの書き込みと、リポジトリへの CSV 保存を自動実行
- GitHub Actions により定期実行（毎週月曜 10:00 JST）、または手動実行が可能

### 対象データ

- **対象期間**：2024年10月以降（第214回国会〜）
- **対象議会**：参議院本会議
- **投票種別**：記名投票のみ（起立採決はスキップ）

---

## ファイル構成

```
congressdata/
├── scraping.py              # スクレイピングクラス（ScrapingConcillors）
├── spreadsheet.py           # スプレッドシート操作クラス（SpreadSheet）
├── main.py                  # メイン実行スクリプト（差分更新ロジック）
├── requirements.txt         # 依存ライブラリ
├── data/                    # CSV出力先（自動生成）
│   ├── votes_214.csv        # 第214回国会の投票データ
│   ├── votes_217.csv        # 第217回国会の投票データ
│   └── ...
└── .github/
    └── workflows/
        └── update.yml       # GitHub Actions 定義
```

---

## 出力形式

### Google スプレッドシート

会期ごとに1シートが作成されます（例：`第217回_投票結果`）。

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
| 7列目 | 欠席率（投票なし率） |
| 8列目以降 | 各法案への投票行動（賛成 / 反対 / 投票なし / 空白=起立採決） |

### CSV ファイル（`data/` ディレクトリ）

スプレッドシートと同一の構造で `data/votes_{会期番号}.csv` として保存されます。
会期ごとに1ファイルが蓄積されます。

---

## 自動実行のロジック（`main.py`）

### 実行タイミング

- **定期実行**：毎週月曜 10:00 JST（GitHub Actions スケジュール）
- **手動実行**：GitHub Actions の `workflow_dispatch` から随時実行可能

### 差分更新ロジック

| 条件 | 処理 |
|------|------|
| 終了済み会期 ＋ シートあり | スキップ（CSVがなければシートから生成） |
| 終了済み会期 ＋ シートなし | 全データ取得 → スプレッドシート書き込み → CSV保存 |
| 進行中会期 ＋ シートあり | 新規法案のみ差分追加 → CSV更新 |
| 進行中会期 ＋ シートなし | 全データ取得 → スプレッドシート書き込み → CSV保存 |
| 記名投票なし（起立採決のみ） | スキップ |

---

## 主要クラスと関数

### `ScrapingConcillors`（`scraping.py`）

参議院サイトからデータを収集するクラスです。

#### 主要メソッド

| メソッド | 説明 |
|----------|------|
| `input_CVL_session(session)` | 対象の会期番号を指定する（例：`217`） |
| `ret_CVL()` | 指定会期の法案・投票・議員情報を一括取得する |
| `ret_ids()` | 法案一覧を取得し `CVL_bills` に格納する |
| `ret_votes()` | 全法案の投票行動を取得し `CVL_votes` に格納する |
| `ret_votes_id(id)` | 指定法案IDの投票行動を取得する |
| `ret_concillors()` | 議員一覧ページから議員情報を取得し `CVL_concillors` に格納する |
| `build_table()` | `CVL_bills` と `CVL_votes` から二重リスト形式のテーブルを生成する |
| `table_to_csv(table, filepath)` | テーブルを CSV ファイルに出力する |
| `calc_absence_rate()` | 議員ごとの欠席率（投票なし率）を計算する |
| `search_by_district(district)` | 選挙区名で議員を検索する（部分一致） |
| `search_by_sect(sect)` | 政党/会派名で議員を検索する（部分一致） |

#### 主要プロパティ

| プロパティ | 型 | 内容 |
|------------|-----|------|
| `CVL_bills` | `dict` | 法案情報。`{法案ID: {name, date, url, vote_type}}` |
| `CVL_votes` | `dict` | 投票行動。`{議員名: {法案ID: "賛成"/"反対"/"投票なし"}}` |
| `CVL_concillors` | `dict` | 議員情報。`{議員名: {sect, district, term, url, change}}` |

#### 使用例

```python
from scraping import ScrapingConcillors

sc = ScrapingConcillors()
sc.input_CVL_session(217)  # 第217回国会を指定
sc.ret_CVL()               # データ一括取得

# 投票データ確認
print(sc.CVL_votes["山添拓"])
# → {'217-0620-v001': '反対', '217-0618-v001': '反対', ...}

# 欠席率ランキング
absence = sc.calc_absence_rate()
ranking = sorted(absence.items(), key=lambda x: x[1]['rate'], reverse=True)
for name, data in ranking[:5]:
    print(f"{name}: {data['rate']*100:.1f}%")

# 選挙区で検索
tokyo = sc.search_by_district("東京")
for name, info in tokyo.items():
    print(f"{name}（{info['sect']}）")

# 政党で検索
ldp = sc.search_by_sect("自由民主党")
print(f"自民党議員数: {len(ldp)}名")
```

---

### `SpreadSheet`（`spreadsheet.py`）

Google スプレッドシートを操作するクラスです。

#### 主要メソッド

| メソッド | 説明 |
|----------|------|
| `make_sheet(name)` | 指定名のシートを作成し選択する（既存の場合は選択のみ） |
| `select_sheet(name)` | 指定名のシートを選択する |
| `isSheet(name)` | 指定名のシートが存在するか確認する |
| `write_table(input_lists, start_row, start_col)` | 二重リストをシートに書き込む |
| `write_line(input_list, n_row, start_col)` | 1行分のリストをシートに書き込む |
| `sort_sheets()` | シートをタイトルの降順で並び替える |

---

## セットアップ

### 必要なもの

- Python 3.11 以上
- Google サービスアカウント（スプレッドシートへの書き込み権限が必要）
- GitHub リポジトリ（Actions 実行用）

### インストール

```bash
pip install -r requirements.txt
```

### Google 認証の設定

1. Google Cloud Console でサービスアカウントを作成
2. サービスアカウントに対象スプレッドシートの編集権限を付与
3. JSON キーをダウンロード

**ローカル実行の場合**：`spreadsheet.py` の `__init__` の `jsonf` デフォルト値を JSON キーのパスに変更してください。

**GitHub Actions の場合**：JSON キーの中身を1行に圧縮して GitHub Secrets に登録します。

```python
import json
with open("your-credentials.json") as f:
    creds = json.load(f)
print(json.dumps(creds))  # この出力をSecretに登録
```

GitHub リポジトリの `Settings` → `Secrets and variables` → `Actions` → `New repository secret` で登録：
- Name: `SERVICE_ACCOUNT_JSON`
- Value: 上記コマンドの出力

### ローカル実行

```bash
python main.py
```

---

## 既知の制限事項

- **起立採決**：議員個人の賛否データが公開されないためスキップされます
- **任期切れ議員のURL**：参議院サイトの議員一覧から削除された議員（任期満了等）はプロフィールURLが空になります
- **会期をまたいだ議員の政党変更**：同一会期内の変更のみ `change=True` で検出されます
- **欠席率について**：参議院公式サイトの「投票なし」を欠席としてカウントしています。欠席と棄権は公式データ上区別されていないため、両方が「欠席」に含まれます。また議長職の議員も投票できないため欠席率が高くなります。

---

## ライセンス

MIT License
