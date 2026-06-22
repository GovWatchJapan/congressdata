# -*- coding: utf-8 -*-
import datetime
import json
import os
import re

import requests
from bs4 import BeautifulSoup

from scraping import ScrapingConcillors

# ── 定数 ──────────────────────────────────────────
TARGET_START   = datetime.date(2024, 10, 1)  # ねじれ国会成立以降
HEADER_ROWS    = 4   # ヘッダー行数（法案ID / 法案名 / 日付 / URL）
BASE_INFO_COLS = 4   # 第1層（投票ページ由来）の列数：議員名・会派・会派変更履歴・投票なし率

DATA_DIR          = "data"
CONFIG_DIR        = "config"
ARCHIVE_URLS_PATH = os.path.join(CONFIG_DIR, "archive_urls.json")
CSV_FIELDS_PATH   = os.path.join(CONFIG_DIR, "csv_fields.json")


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
    page = requests.get(url)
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
    page = requests.get(url)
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


def augment_table_with_member_fields(table, sc, csv_fields):
    """
    build_table() が返す二重リスト（第1層のみ）に、
    csv_fields で指定された members マスター由来の項目を列として追加する。

    table: sc.build_table() の戻り値（4行ヘッダー＋議員行、列はBASE_INFO_COLS列＋法案列）
    csv_fields: 追加する members のキー名リスト（順序つき）。例: ["district", "term", "url"]
    """
    if not csv_fields:
        return table

    # ヘッダー名の日本語対応表（なければキー名をそのまま見出しにする）
    header_labels = {
        'district':   '選挙区',
        'term':       '任期満了',
        'url':        '情報URL',
        'source':     '情報出典',
        'source_url': '出典URL',
        'fetched_at': '取得日',
    }

    new_table = []
    for row_idx, row in enumerate(table):
        if row_idx < HEADER_ROWS - 1:
            # 1〜3行目（法案ID/法案名/日付）：第2層部分は空文字
            insert = [""] * len(csv_fields)
        elif row_idx == HEADER_ROWS - 1:
            # 4行目：見出し行
            insert = [header_labels.get(k, k) for k in csv_fields]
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
    return os.path.join(DATA_DIR, f"members_{session_num}.json")


def members_update_log_path(session_num, date_str):
    return os.path.join(DATA_DIR, f"members_{session_num}_update_{date_str}.json")


def load_members_json(session_num):
    """既存の members_XXX.json（最新マスター）を読み込む。なければ None。"""
    path = members_json_path(session_num)
    if not os.path.exists(path):
        return None
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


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
    CVL_concillors を members_XXX.json（最新マスター）として保存する。
    既存マスターと比較し、district/term/url のいずれかが変化した議員がいれば、
    その変化内容を members_XXX_update_YYYYMMDD.json として別途記録する。
    新規登場した議員は変更ログに含めず、マスターにそのまま追加される。
    （会派(sect)の変化は仕組みA：scraping.py の change 履歴文字列で別途管理）
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    path = members_json_path(session_num)
    new_members = sc.export_concillors()

    old_members = load_members_json(session_num)
    if old_members:
        changes = diff_members(old_members, new_members)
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
        json.dump(new_members, f, ensure_ascii=False, indent=2)
    print(f"  議員情報保存（マスター）: {path}")


def has_unapplied_archive_url(session_num, archive_urls):
    """
    config/archive_urls.json に登録されたURLが、
    まだ data/members_XXX.json に取り込まれていない（未適用）かどうかを判定する。

    判定方法：登録URLが既存スナップショットのどの議員の source_url にも
    含まれていなければ「未適用」とみなす。
    """
    url = archive_urls.get(str(session_num))
    if not url:
        return False

    existing_members = load_members_json(session_num)
    if not existing_members:
        return True  # スナップショット自体がまだない → 適用すべき

    applied_urls = {info.get('source_url', '') for info in existing_members.values()}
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


# ── 完結済み会期の議員情報のみ再補完するパス ─────
def refresh_members_only(num, archive_urls):
    """
    投票データは再取得せず、既存の members_XXX.json に
    アーカイブURLからの議員情報だけを補完して保存し直す。
    完結済み会期に新しいアーカイブURLが追記されたときに使う軽量パス。
    """
    existing_members = load_members_json(num) or {}

    sc = ScrapingConcillors()
    sc.CVL_concillors = dict(existing_members)  # 既存スナップショットを引き継ぐ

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


# ── メイン ────────────────────────────────────────
def run():
    sessions = get_target_sessions()
    archive_urls = load_archive_urls()
    csv_fields = load_csv_fields()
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
            continue

        sc = ScrapingConcillors()
        sc.input_CVL_session(num)
        sc.ret_CVL()  # 法案取得 → 投票取得（会派変更履歴の確定含む） → 議員情報取得（公式）まで一括実行

        bill_ids = [id for id, v in sc.CVL_bills.items() if v.get('vote_type') == '記名投票']
        if not bill_ids:
            print("  スキップ（記名投票なし）")
            continue

        # 公式サイトで議員情報が取得できなかった議員を、過去の members_XXX.json から補完
        existing_members = load_members_json(num)
        if existing_members:
            sc.fill_missing_concillors_from_archive(existing_members)

        # config/archive_urls.json に登録されたアーカイブURLがあれば、そこからも補完を試みる
        if str(num) in archive_urls:
            print(f"  アーカイブURLから議員情報を補完: {archive_urls[str(num)]}")
            sc.ret_concillors(url=archive_urls[str(num)], source="archive")

        save_members_json(sc, num)
        save_votes_csv(sc, num, csv_fields)

    print("\n===== 全会期 処理完了 =====")

    backfill_members()


if __name__ == "__main__":
    run()