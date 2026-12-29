# -*- coding: utf-8 -*-
import csv
import datetime
import json
import os
import re

import requests
from bs4 import BeautifulSoup

from scraping import ScrapingConcillors, polite_requester
from sect_history import sync_official_sects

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
SESSION_STATUS_PATH      = os.path.join(DATA_DIR, "session_status.json")

# 会期終了からこの日数が過ぎるまでは「完結済み」とみなさない。
# 会期末の投票が掲載されるまでの時間差と、週1回という実行間隔を見込んだ余裕。
FINALIZE_GRACE_DAYS = 7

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
    戻り値: [{'number': int, 'end_date': date, 'is_closed': bool}, ...]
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
            'end_date':  end_date,
            'is_closed': end_date < today,
        })

    sessions.sort(key=lambda s: s['number'])
    # 開会中の会期が一覧に載らないことがある（第222回で発生）ので、次の回を直接確かめる
    if sessions:
        for number in find_unlisted_sessions(sessions[-1]['number']):
            print(f"第{number}回は会期一覧にありませんが、投票結果ページがあるため対象にします")
            sessions.append({'number': number, 'end_date': None, 'is_closed': False})
    return sessions


def find_unlisted_sessions(listed_max):
    """
    会期一覧の最大回次より後で、投票結果ページがすでにある会期番号を返す。
    通常の週は、存在しないページへの1リクエストで終わる。
    """
    found = []
    number = listed_max + 1
    while len(found) < 3:
        url = f"https://www.sangiin.go.jp/japanese/touhyoulist/{number}/vote_ind.htm"
        if polite_requester.get(url).status_code != 200:
            break
        found.append(number)
        number += 1
    return found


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

    if not numbers:
        return None
    unlisted = find_unlisted_sessions(max(numbers))
    return unlisted[-1] if unlisted else max(numbers)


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


def keep_fetched_at(old_members, new_members):
    """
    取得日(fetched_at)以外が前回と同じ議員は、前回の取得日を引き継ぐ。
    毎週全員の行が書き換わると、会派などの実際の変更がコミットの差分に埋もれるため。
    """
    for name, info in new_members.items():
        old = (old_members or {}).get(name)
        if old and {**old, 'fetched_at': ''} == {**info, 'fetched_at': ''}:
            info['fetched_at'] = old.get('fetched_at', '')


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

    keep_fetched_at(old_members, new_master)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(new_master, f, ensure_ascii=False, indent=2)
    print(f"  議員情報保存（マスター・official/missing）: {path}（{len(new_master)}名）")

    # --- アーカイブ補完分の保存（既存があればマージ） ---
    if new_archive:
        archive_path = members_archive_json_path(session_num)
        existing_archive = load_members_archive_json(session_num) or {}
        keep_fetched_at(existing_archive, new_archive)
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

def csv_path(session_num):
    return os.path.join(DATA_DIR, f"votes_{session_num}.csv")


def read_votes_table(session_num):
    """votes_{会期}.csv を二重リストで返す。なければ None"""
    path = csv_path(session_num)
    if not os.path.exists(path):
        return None
    with open(path, 'r', encoding='utf-8-sig') as f:
        return list(csv.reader(f))


def merge_vote_tables(old, new, info_cols):
    """
    既存の表 old に、今回の表 new を「議員名」と「法案ID」をキーにして重ねる。

    行の位置ではなく名前で突き合わせるので、議員の並び順が変わっても、
    会期途中で議員が増えても、投票結果が別人の行に入ることはない。
      - 法案・議員の並びは既存の順を保ち、新しいものを末尾に足す
      - 会派・会派変更履歴・第2層は今回の値で更新する（今回が空なら既存値を残す）
      - 無効票率は、重ねた後の全投票から計算し直す
    """
    def split(table):
        ids = table[0][info_cols:]
        heads = {id: [table[r][info_cols + i] for r in range(HEADER_ROWS)] for i, id in enumerate(ids)}
        info, votes = {}, {}
        for row in table[HEADER_ROWS:]:
            info[row[0]] = row[:info_cols]
            votes[row[0]] = dict(zip(ids, row[info_cols:]))
        return ids, heads, info, votes

    old_ids, old_heads, old_info, old_votes = split(old)
    new_ids, new_heads, new_info, new_votes = split(new)
    ids = old_ids + [i for i in new_ids if i not in old_heads]
    names = list(old_info) + [n for n in new_info if n not in old_info]
    heads = {**old_heads, **new_heads}

    table = [new[r][:info_cols] + [heads[i][r] for i in ids] for r in range(HEADER_ROWS)]
    for name in names:
        before = old_info.get(name, [""] * info_cols)
        after = new_info.get(name, [""] * info_cols)
        info = [a or b for a, b in zip(after, before)]
        cells = [new_votes.get(name, {}).get(i) or old_votes.get(name, {}).get(i, "") for i in ids]
        cast = [c for c in cells if c]
        if cast:
            invalid = sum(1 for c in cast if c == "無効")
            info[3] = f"{invalid / len(cast) * 100:.1f}%"
        table.append(info + cells)
    return table


def save_votes_csv(sc, session_num, csv_fields):
    """
    投票データを CSV として保存する。
    第1層（投票ページ由来）を build_table() から取得し、
    csv_fields の指定に従って第2層（members マスター由来）の列を追加してから、
    既存CSVがあれば merge_vote_tables() で重ねる。

    csv_fields の列数が既存CSVと違う場合は列の対応が取れないため、
    今回取得した全データで上書きする（run() がこの場合は全件を取り直している）。
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    table = augment_table_with_member_fields(sc.build_table(), sc, csv_fields)
    existing = read_votes_table(session_num)

    if existing and _detect_info_cols(existing[0]) == info_cols_count(csv_fields):
        table = merge_vote_tables(existing, table, info_cols_count(csv_fields))
        if table == existing:
            print(f"  CSV更新不要（変更なし）: {csv_path(session_num)}")
            return

    sc.table_to_csv(table, csv_path(session_num))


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

    ※ どの取得元からも役職が得られなかった場合は、保存済みの役職を消さずに残す。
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
        if session['is_closed'] and already_has_roles:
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

        name_to_role = {}
        for role, name in officers.items():
            # 1人が複数の役職を兼ねる場合は「、」でつなぐ
            name_to_role[name] = f"{name_to_role[name]}、{role}" if name in name_to_role else role

        changed = False
        for name, info in members.items():
            new_role = name_to_role.get(name, "") if officers else info.get('role', '')
            if info.get('role') != new_role:
                info['role'] = new_role
                changed = True

        if changed:
            path = members_json_path(num)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(members, f, ensure_ascii=False, indent=2)
            print(f"[role] 第{num}回: 役職情報を反映（{len(name_to_role)}名）→ {path}")


# ── 会期の完結管理 ────────────────────────────────
def load_session_status():
    """data/session_status.json（会期ごとの「最終取得済み」の記録）を読み込む"""
    if not os.path.exists(SESSION_STATUS_PATH):
        return {}
    with open(SESSION_STATUS_PATH, 'r', encoding='utf-8') as f:
        return json.load(f)


def is_finalized(session_num, status):
    return bool(status.get(str(session_num), {}).get('finalized_at'))


def mark_finalized_if_complete(session, sc, status, today=None):
    """
    会期終了から FINALIZE_GRACE_DAYS 日以上たち、かつ全法案の採決方法を判定できていれば、
    その会期を「最終取得済み」として記録する。以後の実行では投票ページを取りに行かない。

    「会期が終わった」だけで完結扱いにすると、最後の実行から会期末までの投票が
    永久に欠けてしまう（第221回で実際に起きた）。
    """
    today = today or datetime.date.today()
    # end_date が None = 会期一覧に未掲載で、終了日が分からない
    if session['end_date'] is None or today < session['end_date'] + datetime.timedelta(days=FINALIZE_GRACE_DAYS):
        return False
    if not sc.CVL_bills:
        return False  # 一覧ページが読めなかった可能性があるため、完結とはみなさない
    pending = [id for id, v in sc.CVL_bills.items() if not v.get('vote_type')]
    if pending:
        print(f"  未取得の法案が{len(pending)}件あるため、次回も取得を試みます: {pending[:5]}")
        return False
    status[str(session['number'])] = {'finalized_at': today.isoformat()}
    with open(SESSION_STATUS_PATH, 'w', encoding='utf-8') as f:
        json.dump(status, f, ensure_ascii=False, indent=2, sort_keys=True)
    print(f"  第{session['number']}回を最終取得済みとして記録しました")
    return True


def bill_types_path(session_num):
    return os.path.join(DATA_DIR, f"bill_types_{session_num}.json")


def load_known_bill_types(session_num, csv_fields):
    """
    判定済みの法案と採決方法を {法案id: vote_type} で返す。
    起立採決の法案はCSVに列として残らないため、data/bill_types_{会期}.json に別途記録している。
    このファイルがない会期でも、CSVに列がある法案は記名投票と分かっているので取り直さない。

    CSVの列構成が csv_fields と合わないときは投票結果を読み戻せないため、
    空を返して全件を取り直させる（判定済みとだけ伝えると、投票結果が失われる）。
    """
    table = read_votes_table(session_num)
    if table and _detect_info_cols(table[0]) != info_cols_count(csv_fields):
        return {}

    types = {}
    path = bill_types_path(session_num)
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            types = json.load(f)

    in_csv = set(table[0][info_cols_count(csv_fields):]) if table else set()
    # 記名投票なのにCSVに列がないものは、前回の保存が途中で止まっている → 取り直す
    types = {id: t for id, t in types.items() if t != '記名投票' or id in in_csv}
    types.update({id: '記名投票' for id in in_csv})
    return types


def save_known_bill_types(sc, session_num):
    """今回時点で判明している全法案の vote_type を保存する（次回の差分取得に使う）"""
    types = {id: v['vote_type'] for id, v in sc.CVL_bills.items() if v.get('vote_type')}
    if not types:
        return
    with open(bill_types_path(session_num), 'w', encoding='utf-8') as f:
        json.dump(types, f, ensure_ascii=False, indent=2)


def load_known_votes(session_num, csv_fields):
    """既存の votes_{会期}.csv から投票結果を {議員名: {法案id: 投票結果}} で読み戻す"""
    table = read_votes_table(session_num)
    info_cols = info_cols_count(csv_fields)
    if not table or _detect_info_cols(table[0]) != info_cols:
        return {}

    ids = table[0][info_cols:]
    votes = {}
    for row in table[HEADER_ROWS:]:
        cast = {id: cell for id, cell in zip(ids, row[info_cols:]) if cell}
        if cast:
            votes[row[0]] = cast
    return votes


def load_known_sects(session_num, csv_fields):
    """
    既存CSVから、投票ページで最後に確認した会派と変更履歴を {議員名: {sect, change}} で返す。

    members_*.json の sect は使わない。新しい会期では giin.htm 由来の略称（「自民」など）が
    入っており、投票ページの正式名と比べると全員が会派変更したことになってしまうため。
    """
    table = read_votes_table(session_num)
    if not table or _detect_info_cols(table[0]) != info_cols_count(csv_fields):
        return {}
    return {row[0]: {'sect': row[1], 'change': row[2]} for row in table[HEADER_ROWS:]}


def carry_over_roles(sc, existing_members):
    """members_*.json に保存済みの役職を、これから保存する議員情報へ引き継ぐ"""
    for name, info in sc.CVL_concillors.items():
        info['role'] = info.get('role') or existing_members.get(name, {}).get('role', '')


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

    sync_official_sects(get_latest_session_number())
    status = load_session_status()

    print(f"対象会期: {[s['number'] for s in sessions]}")
    print(f"アーカイブURL登録済み会期: {list(archive_urls.keys())}")
    print(f"CSV第2層フィールド: {csv_fields}")

    for session in sessions:
        num       = session['number']
        is_closed = session['is_closed']
        finalized = is_closed and is_finalized(num, status)

        print(f"\n===== 第{num}回 (終了済み:{is_closed} / 最終取得済み:{finalized}) =====")

        if finalized:
            if has_unapplied_archive_url(num, archive_urls):
                print("  完結済みだが未適用のアーカイブURLあり → 議員情報のみ再補完")
                refresh_members_only(num, archive_urls)
            else:
                print("  スキップ（最終取得済み・アーカイブ適用済み）")
            # members_N.json に votes_N.csv の第2層へまだ反映されていない情報があれば補完する
            fill_csv_member_fields_from_master(num, csv_fields)
            continue

        sc = ScrapingConcillors()
        sc.input_CVL_session(num)

        existing_members = load_members_combined(num)
        known = load_known_sects(num, csv_fields)

        sc.ret_CVL(
            known_bill_types=load_known_bill_types(num, csv_fields),
            known_votes=load_known_votes(num, csv_fields),
            known_sects={name: v['sect'] for name, v in known.items()},
        )
        merge_sect_change_history(sc, known)

        bill_ids = [id for id, v in sc.CVL_bills.items() if v.get('vote_type') == '記名投票']
        if not bill_ids:
            print("  スキップ（記名投票なし）")
            save_known_bill_types(sc, num)
            mark_finalized_if_complete(session, sc, status)
            continue

        if existing_members:
            sc.fill_missing_concillors_from_archive(existing_members)

        if str(num) in archive_urls:
            print(f"  アーカイブURLから議員情報を補完: {archive_urls[str(num)]}")
            sc.ret_concillors(url=archive_urls[str(num)], source="archive")

        carry_over_roles(sc, existing_members)
        save_members_json(sc, num)
        save_votes_csv(sc, num, csv_fields)
        save_known_bill_types(sc, num)
        mark_finalized_if_complete(session, sc, status)

    print("\n===== 全会期 処理完了 =====")


if __name__ == "__main__":
    run()