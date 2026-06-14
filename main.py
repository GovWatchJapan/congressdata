# -*- coding: utf-8 -*-
import requests
from bs4 import BeautifulSoup
import re
import datetime
import json
import os

from scraping import ScrapingConcillors
from spreadsheet import SpreadSheet


# ── 定数 ──────────────────────────────────────────
SPREADSHEET_KEY = "1WlOEO2VnypypDEi9Wvyz70WtGIGUJOihXxce4wGLh1Y"
TARGET_START    = datetime.date(2024, 10, 1)  # ねじれ国会成立以降
CHUNK_SIZE      = 50
HEADER_ROWS     = 4   # ヘッダー行数（法案ID / 法案名 / 日付 / URL）
INFO_COLS       = 7   # 議員情報列数（議員名〜欠席率）


# ── 認証 ──────────────────────────────────────────
def get_creds_path():
    creds_json = os.environ.get('GOOGLE_CREDENTIALS')
    print(f"GOOGLE_CREDENTIALS の長さ: {len(creds_json) if creds_json else 'None'}")
    if creds_json:
        path = '/tmp/creds.json'
        creds_dict = json.loads(creds_json)
        with open(path, 'w') as f:
            json.dump(creds_dict, f)
        print(f"認証ファイル書き込み完了: {path}")
        return path
    # 環境変数がない場合はエラーで止める（ローカル用パスへのフォールバックをしない）
    raise EnvironmentError("環境変数 GOOGLE_CREDENTIALS が設定されていません")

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

        # 開始・終了日を取得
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

    # 番号昇順で返す
    return sorted(sessions, key=lambda s: s['number'])


# ── スプレッドシート操作 ──────────────────────────
def get_existing_bill_ids(ss, sheet_name):
    """既存シートの1行目から取得済み法案IDを返す（INFO_COLS列目以降）"""
    try:
        ss.select_sheet(sheet_name)
        row1 = ss.ws.row_values(1)
        return row1[INFO_COLS:]  # 最初のINFO_COLS列は議員情報
    except Exception:
        return []


def write_full(ss, sc, sheet_name):
    """シートを全上書きする"""
    table = sc.build_table()
    print(f"  全書き込み: {len(table)}行 × {len(table[0])}列")
    ss.make_sheet(sheet_name)
    for i in range(0, len(table), CHUNK_SIZE):
        chunk = table[i:i+CHUNK_SIZE]
        ss.write_table(chunk, start_row=i+1, start_col=1)
        print(f"    {i+1}〜{i+len(chunk)}行目 完了")


def append_new_bills(ss, sc, sheet_name, new_ids, existing_ids):
    """進行中会期のシートに新規法案列を追加する"""
    ss.select_sheet(sheet_name)
    start_col = INFO_COLS + len(existing_ids) + 1

    # 4行分のヘッダー（ID / 法案名 / 日付 / URL）
    headers = [
        new_ids,
        [sc.CVL_bills[id]['name'] for id in new_ids],
        [sc.CVL_bills[id]['date'] for id in new_ids],
        [sc.CVL_bills[id]['url']  for id in new_ids],
    ]
    for row_idx, row_data in enumerate(headers):
        ss.write_line(row_data, n_row=row_idx+1, start_col=start_col)

    # 5行目以降：議員ごとの投票
    member_names = ss.ws.col_values(1)[HEADER_ROWS:]  # 4行ヘッダーの次から
    for i, name in enumerate(member_names):
        row_data = [sc.CVL_votes.get(name, {}).get(id, "") for id in new_ids]
        ss.write_line(row_data, n_row=HEADER_ROWS+1+i, start_col=start_col)
        if (i+1) % 50 == 0:
            print(f"    {i+1}行目 完了")

    print(f"  {len(new_ids)}件の新規法案を追加完了")


# ── CSV出力 ───────────────────────────────────────
def save_csv(sc, session_num):
    """データをCSVファイルとして data/ ディレクトリに保存する"""
    import csv
    os.makedirs("data", exist_ok=True)
    filepath = f"data/votes_{session_num}.csv"

    # 既存CSVがあれば読み込む
    if os.path.exists(filepath):
        with open(filepath, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            existing_table = list(reader)

        # 既存の法案IDリスト（1行目のINFO_COLS列目以降）
        existing_ids = existing_table[0][INFO_COLS:]
        new_table = sc.build_table()
        new_ids = new_table[0][INFO_COLS:]

        # 差分IDのみ追加
        add_ids = [id for id in new_ids if id not in existing_ids]
        if not add_ids:
            print(f"  CSV更新不要: {filepath}")
            return

        # 列を追加マージ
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
        table = sc.build_table()

    sc.table_to_csv(table, filepath)
    print(f"  CSV保存: {filepath}")


def save_csv_from_sheet(ss, sheet_name, session_num):
    """既存シートのデータをCSVとして保存する"""
    import csv
    os.makedirs("data", exist_ok=True)
    filepath = f"data/votes_{session_num}.csv"
    
    if os.path.exists(filepath):
        print(f"  CSV既存のためスキップ: {filepath}")
        return
    
    ss.select_sheet(sheet_name)
    all_data = ss.ws.get_all_values()
    
    with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerows(all_data)
    print(f"  CSV保存（シートから）: {filepath}")
    

# ── メイン ────────────────────────────────────────
def run():
    jsonf = get_creds_path()
    ss = SpreadSheet(jsonf=jsonf, spread_sheet_key=SPREADSHEET_KEY)

    sessions = get_target_sessions()
    print(f"対象会期: {[s['number'] for s in sessions]}")

    for session in sessions:
        num        = session['number']
        is_closed  = session['is_closed']
        sheet_name = f"第{num}回_投票結果"
        sheet_exists = ss.isSheet(sheet_name)

        print(f"\n===== 第{num}回 (終了済み:{is_closed}) =====")

        # 終了済み＋シートあり → スキップ
        if is_closed and sheet_exists:
            print("  スキップ（完結済みシートあり）")
            save_csv_from_sheet(ss, sheet_name, num)
            continue

        # データ取得
        sc = ScrapingConcillors()
        sc.input_CVL_session(num)
        sc.ret_CVL()

        bill_ids = [id for id, v in sc.CVL_bills.items() if v.get('vote_type') == '記名投票']
        if not bill_ids:
            print("  スキップ（記名投票なし）")
            continue

        # 進行中＋シートあり → 差分のみ追加
        if sheet_exists and not is_closed:
            existing_ids = get_existing_bill_ids(ss, sheet_name)
            new_ids = [id for id in bill_ids if id not in existing_ids]
            if not new_ids:
                print("  新規法案なし、スキップ")
                save_csv_from_sheet(ss, sheet_name, num)
                continue
            print(f"  新規法案 {len(new_ids)}件を追加")
            append_new_bills(ss, sc, sheet_name, new_ids, existing_ids)

        # シートなし or 終了済みシートなし → 全書き込み
        else:
            write_full(ss, sc, sheet_name)
        
        save_csv(sc, num)

    
    ss.sort_sheets()
    print("\n===== 全会期 書き込み完了 =====")


if __name__ == "__main__":
    run()
