# -*- coding: utf-8 -*-
import datetime
import json
import os
import re

import requests
from bs4 import BeautifulSoup

from scraping import ScrapingConcillors, polite_requester

# ── 定数 ──────────────────────────────────────────
TARGET_START   = datetime.date(2024, 10, 1)  # ねじれ国会成立以降
HEADER_ROWS    = 4   # ヘッダー行数（法案ID / 法案名 / 日付 / URL）
BASE_INFO_COLS = 4   # 第1層（投票ページ由来）の列数：議員名・会派・会派変更履歴・投票なし率

DATA_DIR          = "data"
CONFIG_DIR        = "config"
ARCHIVE_URLS_PATH = os.path.join(CONFIG_DIR, "archive_urls.json")
CSV_FIELDS_PATH   = os.path.join(CONFIG_DIR, "csv_fields.json")

YAKUIN_ARCHIVE_URLS_PATH = os.path.join(CONFIG_DIR, "yakuin_archive_urls.json")
ROLE_OVERRIDES_PATH      = os.path.join(CONFIG_DIR, "role_overrides.json")

# ── 会期リスト取得 ────────────────────────────────
def wareki_to_date(wareki_str):
    """
    和暦文字列を datetime.date に変換する
    例: "令和7年1月24日" → date(2025, 1, 24)
    """
    wareki_map = {'令和': 2018, '平成': 1988, '昭和': 1925}
    for era, base in wareki_map.items():
        if era in wareki_str:
            m = re.search(r'(\d+)年(\d+)月(\d+)日', wareki_str)
            if m:
                return datetime.date(base + int(m.group(1)), int(m.group(2)), int(m.group(3)))
    raise ValueError(f"変換できない日付: {wareki_str}")


def get_target_sessions():
    """
    参議院サイトから会期リストを取得し、TARGET_START 以降の会期を返す
    戻り値: [{'number': int, 'is_closed': bool}, ...]
    """
    url = "https://www.sangiin.go.jp/japanese/touhyoulist/touhyoulist.html"
    page = polite_requester.get(url)
    soup = BeautifulSoup(page.content.decode("utf-8", "ignore"), "html.parser")

    sessions = []
    links = soup.find_all(href=re.compile(r'/\d+/vote_ind\.htm'))
    today = datetime.date.today()

    for link in links:
        text = link.text
        m_num = re.search(r'第(\d+)回', text)
        if not m_num:
            continue
        number = int(m_num.group(1))

        m_dates = re.search(r'（(\S+?)～(\S+?)）', text)
        if not m_dates:
            continue
        try:
            start_date = wareki_to_date(m_dates.group(1))
            end_date   = wareki_to_date(m_dates.group(2))
        except ValueError:
            continue

        if start_date < TARGET_START:
            continue

        sessions.append({
            'number':    number,
            'is_closed': end_date < today,
        })

    return sorted(sessions, key=lambda s: s['number'])


def get_latest_session_number():
    """
    参議院サイトの touhyoulist.html に掲載されている会期番号のうち、
    最大のものを返す（TARGET_START による絞り込みは行わない）。
    取得できなければ None を返す。
    """
    url = "https://www.sangiin.go.jp/japanese/touhyoulist/touhyoulist.html"
    page = polite_requester.get(url)
    soup = BeautifulSoup(page.content.decode("utf-8", "ignore"), "html.parser")

    numbers = []
    links = soup.find_all(href=re.compile(r'/\d+/vote_ind\.htm'))
    for link in links:
        m_num = re.search(r'第(\d+)回', link.text)
        if m_num:
            numbers.append(int(m_num.group(1)))

    return max(numbers) if numbers else None


# ── アーカイブURL設定の読み込み ───────────────────
def load_archive_urls():
    """
    config/archive_urls.json を読み込む。
    {"会期番号(文字列)": "アーカイブURL", ...} の形式。
    "_" で始まるキーはコメント用なので無視する。
    """
    if not os.path.exists(ARCHIVE_URLS_PATH):
        return {}
    with open(ARCHIVE_URLS_PATH, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith('_')}


# ── CSV第2層（議員マスター参照列）の設定読み込み ──
def load_csv_fields():
    """
    config/csv_fields.json を読み込み、votes_*.csv に追加する
    members マスター由来の項目名リスト（順序つき）を返す。
    ファイルがない場合は空リスト（第1層のみ）を返す。
    """
    if not os.path.exists(CSV_FIELDS_PATH):
        return []
    with open(CSV_FIELDS_PATH, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    return raw.get('fields', [])


def info_cols_count(csv_fields):
    """現在の設定における議員情報列の総数（第1層＋第2層）を返す"""
    return BASE_INFO_COLS + len(csv_fields)


# members マスターのキー ←→ CSV見出しの対応表（augment / fill 共通で使用）
MEMBER_FIELD_LABELS = {
    'district':   '選挙区',
    'term':       '任期満了',
    'url':        '情報URL',
    'source':     '情報出典',
    'source_url': '出典URL',
    'fetched_at': '取得日',
    'role':       '役職', 
}


def augment_table_with_member_fields(table, sc, csv_fields):
    """
    build_table() が返す二重リスト（第1層のみ）に、
    csv_fields で指定された members マスター由来の項目を列として追加する。

    table: sc.build_table() の戻り値（4行ヘッダー＋議員行、列はBASE_INFO_COLS列＋法案列）
    csv_fields: 追加する members のキー名リスト（順序つき）。例: ["district", "term", "url"]
    """
    if not csv_fields:
        return table

    new_table = []
    for row_idx, row in enumerate(table):
        if row_idx < HEADER_ROWS - 1:
            # 1〜3行目（法案ID/法案名/日付）：第2層部分は空文字
            insert = [""] * len(csv_fields)
        elif row_idx == HEADER_ROWS - 1:
            # 4行目：見出し行
            insert = [MEMBER_FIELD_LABELS.get(k, k) for k in csv_fields]
        else:
            # 5行目以降：議員ごとのmembers情報
            name = row[0]
            info = sc.CVL_concillors.get(name, {})
            insert = [info.get(k, '') for k in csv_fields]

        # 第1層（BASE_INFO_COLS列）の直後に第2層を挿入し、その後ろに法案列を続ける
        new_row = row[:BASE_INFO_COLS] + insert + row[BASE_INFO_COLS:]
        new_table.append(new_row)

    return new_table


# ── 議員情報（members_XXX.json）の保存・読み込み ──
def members_json_path(session_num):
    """公式サイト由来（および missing）の議員情報マスターのパス"""
    return os.path.join(DATA_DIR, f"members_{session_num}.json")


def members_archive_json_path(session_num):
    """アーカイブ由来で補完した議員情報のみを保存するファイルのパス"""
    return os.path.join(DATA_DIR, f"members_{session_num}_archive.json")


def members_update_log_path(session_num, date_str):
    return os.path.join(DATA_DIR, f"members_{session_num}_update_{date_str}.json")


def load_members_json(session_num):
    """既存の members_XXX.json（公式由来マスター）を読み込む。なければ None。"""
    path = members_json_path(session_num)
    if not os.path.exists(path):
        return None
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def load_members_archive_json(session_num):
    """既存の members_XXX_archive.json（アーカイブ由来の補完分）を読み込む。なければ None。"""
    path = members_archive_json_path(session_num)
    if not os.path.exists(path):
        return None
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def load_members_combined(session_num):
    """
    members_XXX.json と members_XXX_archive.json をマージして返す
    （CSV補完など「会期全体の最新議員情報」が必要な場面で使う）。
    同名の議員がいる場合は archive 側の内容で上書きする
    （archive ファイルは「公式に無かった分の補完」のみを保持しているため）。
    """
    base = load_members_json(session_num) or {}
    archive = load_members_archive_json(session_num) or {}
    combined = dict(base)
    combined.update(archive)
    return combined

def load_yakuin_archive_urls():
    """config/yakuin_archive_urls.json を読み込む（archive_urls.json と同形式）"""
    if not os.path.exists(YAKUIN_ARCHIVE_URLS_PATH):
        return {}
    with open(YAKUIN_ARCHIVE_URLS_PATH, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith('_')}


def load_role_overrides():
    """
    config/role_overrides.json を読み込む。
    yakuin.htm（公式・アーカイブとも）が取得できない会期について、
    役職を手動で補うための最終手段。
    {"会期番号(文字列)": {"役職名": 氏名, ...}, ...} の形式。
    """
    if not os.path.exists(ROLE_OVERRIDES_PATH):
        return {}
    with open(ROLE_OVERRIDES_PATH, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith('_')}


# 変更検出（仕組みB）の対象とするフィールド。
# 会派(sect)は仕組みA（scraping.py の change 履歴文字列）で別途管理しているため、
# ここでの比較対象には含めない。
DIFF_FIELDS = ('district', 'term', 'url')


def diff_members(old_members, new_members):
    """
    既存マスター(old_members)と新たに取得した情報(new_members)を比較し、
    DIFF_FIELDS のいずれかが変化した既存議員のみを {議員名: {before, after}} で返す。
    新規に登場した議員（old_membersに存在しない）は「変更」には含めない。
    """
    changes = {}
    for name, new_info in new_members.items():
        old_info = old_members.get(name)
        if old_info is None:
            continue  # 新規登場議員は変更ログには含めない（マスターには追加される）

        old_subset = {k: old_info.get(k, '') for k in DIFF_FIELDS}
        new_subset = {k: new_info.get(k, '') for k in DIFF_FIELDS}
        if old_subset != new_subset:
            changes[name] = {'before': old_subset, 'after': new_subset}
    return changes


def save_members_json(sc, session_num):
    """
    CVL_concillors を、出典に応じて2つのファイルに分けて保存する。

      - members_XXX.json         : source が "archive" 以外（"official" / "missing"）の議員
                                    会期の議員情報マスターとして、ほぼ全議員を網羅する
      - members_XXX_archive.json : source が "archive" の議員のみ
                                    既存ファイルがあれば内容をマージしたうえで上書きする

    マスター（members_XXX.json）側については、既存ファイルと比較し
    district/term/url のいずれかが変化した議員がいれば、その変化内容を
    members_XXX_update_YYYYMMDD.json として別途記録する。
    新規登場した議員は変更ログに含めず、マスターにそのまま追加される。
    （会派(sect)の変化は仕組みA：scraping.py の change 履歴文字列で別途管理）
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    all_members = sc.export_concillors()

    new_master  = {name: info for name, info in all_members.items() if info.get('source') != 'archive'}
    new_archive = {name: info for name, info in all_members.items() if info.get('source') == 'archive'}

    # --- マスター（公式 / missing）の保存 ---
    path = members_json_path(session_num)
    old_members = load_members_json(session_num)
    if old_members:
        changes = diff_members(old_members, new_master)
        if changes:
            date_str = datetime.date.today().strftime("%Y%m%d")
            log_path = members_update_log_path(session_num, date_str)
            log_data = {
                '_detected_at': sc.today,
                '_compared_against': os.path.basename(path),
                '_changed_count': len(changes),
                'changes': changes,
            }
            with open(log_path, 'w', encoding='utf-8') as f:
                json.dump(log_data, f, ensure_ascii=False, indent=2)
            print(f"  議員情報の変更を検出: {len(changes)}名 → {log_path}")

    with open(path, 'w', encoding='utf-8') as f:
        json.dump(new_master, f, ensure_ascii=False, indent=2)
    print(f"  議員情報保存（マスター・official/missing）: {path}（{len(new_master)}名）")

    # --- アーカイブ補完分の保存（既存があればマージ） ---
    if new_archive:
        archive_path = members_archive_json_path(session_num)
        existing_archive = load_members_archive_json(session_num) or {}
        existing_archive.update(new_archive)
        with open(archive_path, 'w', encoding='utf-8') as f:
            json.dump(existing_archive, f, ensure_ascii=False, indent=2)
        print(f"  議員情報保存（アーカイブ補完分）: {archive_path}（今回{len(new_archive)}名 / 累計{len(existing_archive)}名）")


def has_unapplied_archive_url(session_num, archive_urls):
    """
    config/archive_urls.json に登録されたURLが、
    まだ data/members_XXX_archive.json に取り込まれていない（未適用）かどうかを判定する。

    判定方法：登録URLが既存のアーカイブ補完データのどの議員の source_url にも
    含まれていなければ「未適用」とみなす。
    """
    url = archive_urls.get(str(session_num))
    if not url:
        return False

    existing_archive = load_members_archive_json(session_num)
    if not existing_archive:
        return True  # アーカイブ補完データ自体がまだない → 適用すべき

    applied_urls = {info.get('source_url', '') for info in existing_archive.values()}
    return url not in applied_urls


# ── 投票データ（votes_XXX.csv）の保存 ─────────────
def _detect_info_cols(header_row1):
    """
    既存CSVの1行目（法案IDが入る行）を見て、議員情報列が何列あるかを判定する。
    1行目は議員情報部分が空文字で、法案IDが入る列から非空になる前提。
    """
    count = 0
    for cell in header_row1:
        if cell != "":
            break
        count += 1
    return count

def save_votes_csv(sc, session_num, csv_fields):
    """
    投票データを CSV として保存する。
    第1層（投票ページ由来）を build_table() から取得し、
    csv_fields の指定に従って第2層（members マスター由来）の列を追加してから保存する。

    通常は既存CSVに新規法案列のみ差分マージするが、
    csv_fields の構成が前回と異なる場合（既存CSVの議員情報列数と一致しない場合）は、
    部分マージが安全に行えないため、今回取得した全データで上書き保存する。
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    filepath = os.path.join(DATA_DIR, f"votes_{session_num}.csv")

    base_table = sc.build_table()
    new_table = augment_table_with_member_fields(base_table, sc, csv_fields)
    new_info_cols = info_cols_count(csv_fields)

    if os.path.exists(filepath):
        import csv
        with open(filepath, 'r', encoding='utf-8-sig') as f:
            existing_table = list(csv.reader(f))

        existing_info_cols = _detect_info_cols(existing_table[0])

        if existing_info_cols != new_info_cols:
            print(f"  csv_fields の構成変更を検出（旧:{existing_info_cols}列 → 新:{new_info_cols}列）。"
                  f"このファイルは全件再取得が必要なため、全会期データの再取得後にのみ正しく更新されます。"
                  f"今回は新しい列構成で取得済みデータのみを書き込みます。")
            table = new_table
        else:
            existing_ids = existing_table[0][existing_info_cols:]
            new_ids = new_table[0][new_info_cols:]
            add_ids = [id for id in new_ids if id not in existing_ids]

            if not add_ids:
                print(f"  CSV更新不要（新規法案なし）: {filepath}")
                return

            add_col_idx = [new_table[0].index(id) for id in add_ids]
            merged = []
            for i, row in enumerate(existing_table):
                if i < len(new_table):
                    add_cols = [new_table[i][j] for j in add_col_idx]
                else:
                    add_cols = [""] * len(add_ids)
                merged.append(row + add_cols)
            table = merged
    else:
        table = new_table

    sc.table_to_csv(table, filepath)


def fill_csv_member_fields_from_master(session_num, csv_fields):
    """
    既存の votes_{会期番号}.csv について、第2層（議員マスター由来）の列が
    空文字になっているセルがあれば、対応する議員情報（members_{会期番号}.json と
    members_{会期番号}_archive.json をマージしたもの）の値で埋める。

    投票データ（第1層・法案列）には一切手を加えない。
    対応する議員情報がどちらのファイルにも存在しない場合や、csv_fields が空の場合は何もしない。
    埋めた箇所が1つもなければファイルへの書き込みは行わない。
    """
    filepath = os.path.join(DATA_DIR, f"votes_{session_num}.csv")
    if not csv_fields or not os.path.exists(filepath):
        return

    members = load_members_combined(session_num)
    if not members:
        return

    import csv
    with open(filepath, 'r', encoding='utf-8-sig') as f:
        table = list(csv.reader(f))

    info_cols = _detect_info_cols(table[0])
    if info_cols != info_cols_count(csv_fields):
        # csv_fields の構成と既存CSVの列数が一致しない場合は、
        # どの列がどの項目かを安全に特定できないため何もしない（save_votes_csv 側の全件上書きに委ねる）
        return

    filled_count = 0
    for row in table[HEADER_ROWS:]:
        name = row[0]
        info = members.get(name)
        if not info:
            continue
        for i, key in enumerate(csv_fields):
            col = BASE_INFO_COLS + i
            if row[col] == "" and info.get(key, "") != "":
                row[col] = info[key]
                filled_count += 1

    if filled_count == 0:
        print(f"  CSV補完不要（members側に追加情報なし）: {filepath}")
        return

    with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerows(table)
    print(f"  既存CSVの議員情報列を members マスターから補完: {filepath}（{filled_count}セル）")


def sync_role_column_into_existing_csv(session_num, csv_fields):
    """
    既存の votes_{会期番号}.csv に、csv_fields の末尾に新しく追加されたが
    まだCSVには存在しない列（例：role）を挿入する。

    fill_csv_member_fields_from_master() は列数が一致しない場合に何もしない
    設計になっているため、csv_fields に新しいキーを"末尾に追加"したときだけ
    それを検知してCSVの構造自体を更新するための専用処理。
    途中への挿入・削除には対応しない（末尾追加のみ想定）。
    """
    filepath = os.path.join(DATA_DIR, f"votes_{session_num}.csv")
    if not os.path.exists(filepath):
        return

    import csv
    with open(filepath, 'r', encoding='utf-8-sig') as f:
        table = list(csv.reader(f))

    existing_info_cols = _detect_info_cols(table[0])
    target_info_cols = info_cols_count(csv_fields)

    if existing_info_cols >= target_info_cols:
        return  # 追加すべき列がない

    missing_fields = csv_fields[existing_info_cols - BASE_INFO_COLS:]
    if not missing_fields:
        return

    members = load_members_combined(session_num)
    if not members:
        return

    for row_idx, row in enumerate(table):
        if row_idx < HEADER_ROWS - 1:
            insert = [""] * len(missing_fields)
        elif row_idx == HEADER_ROWS - 1:
            insert = [MEMBER_FIELD_LABELS.get(k, k) for k in missing_fields]
        else:
            info = members.get(row[0], {})
            insert = [info.get(k, '') for k in missing_fields]
        row[existing_info_cols:existing_info_cols] = insert

    with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerows(table)
    print(f"  既存CSVに新規列を追加: {filepath}（+{len(missing_fields)}列: {missing_fields}）")

# ── 完結済み会期の議員情報のみ再補完するパス ─────
def refresh_members_only(num, archive_urls):
    """
    投票データは再取得せず、既存の議員情報（members_XXX.json + members_XXX_archive.json）に
    アーカイブURLからの議員情報だけを補完して保存し直す。
    完結済み会期に新しいアーカイブURLが追記されたときに使う軽量パス。
    """
    existing_members = load_members_combined(num)

    sc = ScrapingConcillors()
    sc.CVL_concillors = dict(existing_members)  # 既存スナップショット（official+archive）を引き継ぐ

    url = archive_urls[str(num)]
    print(f"  [軽量補完] アーカイブURLから議員情報のみ再取得: {url}")
    sc.ret_concillors(url=url, source="archive")

    save_members_json(sc, num)


# ── 過去会期の議員情報を遡って取得するバックフィル処理 ──
MAX_CONSECUTIVE_SKIPS = 7  # この回数連続でスキップしたら遡り処理を終了する

def backfill_members(start_number=None):
    """
    会期番号を1つずつ遡りながら、公式サイトの議員一覧ページ（giin.htm）から
    members_{会期番号}.json を生成する。

    各会期について：
      - 既に members_{会期番号}.json が存在する → スキップ（連続スキップ数を加算）
      - 公式サイトに議員一覧が存在しない（404 やテーブル不在） → スキップ（連続スキップ数を加算）
      - 取得できた → members_{会期番号}.json を保存し、連続スキップ数をリセット

    連続スキップ数が MAX_CONSECUTIVE_SKIPS に達したら遡り処理を終了する。
    （初回実行後は大半が「既存ファイルあり」でスキップされるため、軽量にすぐ終了する）

    start_number: 遡り処理の開始会期番号。省略時は touhyoulist.html 上の最大会期番号を使う。
    """
    if start_number is None:
        start_number = get_latest_session_number()
        if start_number is None:
            print("[backfill] 最新会期番号が取得できなかったため、バックフィルをスキップします")
            return

    print(f"\n===== 議員情報バックフィル開始（第{start_number}回から遡り）=====")

    consecutive_skips = 0
    num = start_number

    while consecutive_skips < MAX_CONSECUTIVE_SKIPS:
        path = members_json_path(num)

        if os.path.exists(path):
            print(f"[backfill] 第{num}回: 既存ファイルあり → スキップ")
            consecutive_skips += 1
            num -= 1
            continue

        url = f"https://www.sangiin.go.jp/japanese/joho1/kousei/giin/{num}/giin.htm"
        sc = ScrapingConcillors()

        try:
            found = sc.ret_concillors(url=url, source="official")
        except requests.exceptions.RequestException as e:
            print(f"[backfill] 第{num}回: アクセス失敗（{e}） → スキップ")
            consecutive_skips += 1
            num -= 1
            continue

        if not found:
            print(f"[backfill] 第{num}回: 議員一覧が見つからない（not found 等） → スキップ")
            consecutive_skips += 1
            num -= 1
            continue

        save_members_json(sc, num)
        print(f"[backfill] 第{num}回: 議員情報を新規取得 → {path}")
        consecutive_skips = 0
        num -= 1

    print(f"===== 議員情報バックフィル終了（第{num + 1}回で{MAX_CONSECUTIVE_SKIPS}連続スキップ） =====")

def backfill_roles(sessions):
    """
    各対象会期の役員一覧ページ（yakuin.htm）から役職を取得し、
    既存の members_{会期番号}.json に role フィールドとして反映する。

    取得順：公式ページ → yakuin_archive_urls.json のアーカイブURL
           → role_overrides.json の手動設定（最終手段）

    欠席率（無効票率）の計算そのものは変更しない。あくまで
    「なぜ無効票率が高いのか」を後から説明できるようにする注記情報。
    """
    sc = ScrapingConcillors()
    yakuin_archives = load_yakuin_archive_urls()
    role_overrides = load_role_overrides()

    for session in sessions:
        num = session['number']
        members = load_members_json(num)
        if not members:
            continue

        # 終了済み会期で、既に役職情報が入っていれば再取得不要
        # （議長・委員長等は会期終了後に変わらないため）
        already_has_roles = any(info.get('role') for info in members.values())
        if session.get('closed') and already_has_roles:
            continue

        url = f"https://www.sangiin.go.jp/japanese/joho1/kousei/giin/{num}/yakuin.htm"
        try:
            officers = sc.ret_yakuin(url=url)
        except requests.exceptions.RequestException as e:
            print(f"[role] 第{num}回: 公式ページ取得失敗（{e}）")
            officers = {}

        if not officers and str(num) in yakuin_archives:
            archive_url = yakuin_archives[str(num)]
            print(f"[role] 第{num}回: アーカイブから取得を試行 → {archive_url}")
            try:
                officers = sc.ret_yakuin(url=archive_url)
            except requests.exceptions.RequestException as e:
                print(f"[role] 第{num}回: アーカイブ取得も失敗（{e}）")
                officers = {}

        if not officers and str(num) in role_overrides:
            officers = role_overrides[str(num)]
            print(f"[role] 第{num}回: 手動設定を使用 → {officers}")

        name_to_role = {name: role for role, name in officers.items()}

        changed = False
        for name, info in members.items():
            new_role = name_to_role.get(name, "")
            if info.get('role', '') != new_role:
                info['role'] = new_role
                changed = True

        if changed:
            path = members_json_path(num)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(members, f, ensure_ascii=False, indent=2)
            print(f"[role] 第{num}回: 役職情報を反映（{len([v for v in name_to_role])}名）→ {path}")

def bill_types_path(session_num):
    return os.path.join(DATA_DIR, f"bill_types_{session_num}.json")


def load_known_bill_types(session_num):
    """
    data/bill_types_{会期}.json を読み込む。
    起立採決の法案はCSVに列として残らないため、
    「記名投票か起立採決か判定済み」であることをこのファイルで別途記録する。
    """
    path = bill_types_path(session_num)
    if not os.path.exists(path):
        return {}
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_known_bill_types(sc, session_num):
    """今回時点で判明している全法案の vote_type を保存する（次回の差分取得に使う）"""
    types = {id: v['vote_type'] for id, v in sc.CVL_bills.items() if v.get('vote_type')}
    if not types:
        return
    with open(bill_types_path(session_num), 'w', encoding='utf-8') as f:
        json.dump(types, f, ensure_ascii=False, indent=2)


def load_known_votes(session_num, csv_fields):
    """
    既存の votes_{会期}.csv から、記名投票と判明済みの法案の投票結果を読み込む。
    戻り値: {議員名: {法案id: 投票結果}}
    """
    filepath = os.path.join(DATA_DIR, f"votes_{session_num}.csv")
    if not os.path.exists(filepath):
        return {}

    import csv
    with open(filepath, 'r', encoding='utf-8-sig') as f:
        table = list(csv.reader(f))

    info_cols = _detect_info_cols(table[0])
    if info_cols != info_cols_count(csv_fields):
        return {}  # 列構成が変わっている場合は対応関係を特定できないため諦める

    bill_ids = table[0][info_cols:]
    votes = {}
    for row in table[HEADER_ROWS:]:
        name = row[0]
        member_votes = {}
        for i, id in enumerate(bill_ids):
            idx = info_cols + i
            if idx < len(row) and row[idx]:
                member_votes[id] = row[idx]
        if member_votes:
            votes[name] = member_votes
    return votes


def merge_sect_change_history(sc, existing_members):
    """
    差分取得では _finalize_sect_change_history() が「前回時点の会派」を起点とした
    今回分の変化しか計算できない。既存の members_*.json の履歴文字列と連結し、
    通算の変化履歴に戻す。
    """
    if not existing_members:
        return
    for name, info in sc.CVL_concillors.items():
        old_change = existing_members.get(name, {}).get('change', '')
        new_change = info.get('change', '')
        if old_change and new_change:
            info['change'] = f"{old_change}, {new_change}"
        elif old_change and not new_change:
            info['change'] = old_change

# ── メイン ────────────────────────────────────────
def run():
    # 投票データの差分更新より先に議員情報のバックフィルを行う。
    # これにより、今回新たに生成された members_*.json が、
    # 直後の CSV 補完処理（fill_csv_member_fields_from_master）で利用できる。
    backfill_members()

    sessions = get_target_sessions()
    archive_urls = load_archive_urls()
    csv_fields = load_csv_fields()
    backfill_roles(sessions) 

    for session in sessions:
        sync_role_column_into_existing_csv(session['number'], csv_fields) 

    print(f"対象会期: {[s['number'] for s in sessions]}")
    print(f"アーカイブURL登録済み会期: {list(archive_urls.keys())}")
    print(f"CSV第2層フィールド: {csv_fields}")

    for session in sessions:
        num       = session['number']
        is_closed = session['is_closed']
        votes_path = os.path.join(DATA_DIR, f"votes_{num}.csv")

        print(f"\n===== 第{num}回 (終了済み:{is_closed}) =====")

        # 終了済み＋CSVあり
        if is_closed and os.path.exists(votes_path):
            if has_unapplied_archive_url(num, archive_urls):
                print("  完結済みだが未適用のアーカイブURLあり → 議員情報のみ再補完")
                refresh_members_only(num, archive_urls)
            else:
                print("  スキップ（完結済みCSVあり・アーカイブ適用済み）")
            # members_N.json に votes_N.csv の第2層へまだ反映されていない情報があれば補完する
            fill_csv_member_fields_from_master(num, csv_fields)
            continue

        sc = ScrapingConcillors()
        sc.input_CVL_session(num)

        existing_members_for_seed = load_members_combined(num)
        known_bill_types = load_known_bill_types(num)
        known_votes = load_known_votes(num, csv_fields)
        known_sects = {name: info.get('sect', '') for name, info in existing_members_for_seed.items()}

        sc.ret_CVL(
            known_bill_types=known_bill_types,
            known_votes=known_votes,
            known_sects=known_sects,
        )
        merge_sect_change_history(sc, existing_members_for_seed)

        bill_ids = [id for id, v in sc.CVL_bills.items() if v.get('vote_type') == '記名投票']
        if not bill_ids:
            print("  スキップ（記名投票なし）")
            continue

        if existing_members_for_seed:
            sc.fill_missing_concillors_from_archive(existing_members_for_seed)

        if str(num) in archive_urls:
            print(f"  アーカイブURLから議員情報を補完: {archive_urls[str(num)]}")
            sc.ret_concillors(url=archive_urls[str(num)], source="archive")

        save_members_json(sc, num)
        save_votes_csv(sc, num, csv_fields)
        save_known_bill_types(sc, num)

    print("\n===== 全会期 処理完了 =====")


if __name__ == "__main__":
    run()