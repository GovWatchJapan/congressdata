# -*- coding: utf-8 -*-
import datetime
import os
import re
import requests
from bs4 import BeautifulSoup

from scraping import ScrapingConcillors

TARGET_START = datetime.date(2024, 10, 1)
HEADER_ROWS  = 4
INFO_COLS    = 7


def wareki_to_date(wareki_str):
    wareki_map = {'令和': 2018, '平成': 1988, '昭和': 1925}
    for era, base in wareki_map.items():
        if era in wareki_str:
            m = re.search(r'(\d+)年(\d+)月(\d+)日', wareki_str)
            if m:
                return datetime.date(base + int(m.group(1)), int(m.group(2)), int(m.group(3)))
    raise ValueError(f"変換できない日付: {wareki_str}")


def get_target_sessions():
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


def save_csv(sc, session_num):
    """データをCSVファイルとして data/ ディレクトリに保存する"""
    os.makedirs("data", exist_ok=True)
    filepath = f"data/votes_{session_num}.csv"
    if os.path.exists(filepath):
        # 既存CSVとの差分マージ
        import csv
        with open(filepath, 'r', encoding='utf-8-sig') as f:
            existing_table = list(csv.reader(f))
        existing_ids = existing_table[0][INFO_COLS:]
        new_table = sc.build_table()
        new_ids = new_table[0][INFO_COLS:]
        add_ids = [id for id in new_ids if id not in existing_ids]
        if not add_ids:
            print(f"  CSV更新不要: {filepath}")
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
        table = sc.build_table()

    sc.table_to_csv(table, filepath)
    print(f"  CSV保存: {filepath}")


def run():
    sessions = get_target_sessions()
    print(f"対象会期: {[s['number'] for s in sessions]}")

    for session in sessions:
        num       = session['number']
        is_closed = session['is_closed']
        filepath  = f"data/votes_{num}.csv"

        print(f"\n===== 第{num}回 (終了済み:{is_closed}) =====")

        # 終了済み＋CSVあり → スキップ
        if is_closed and os.path.exists(filepath):
            print("  スキップ（完結済みCSVあり）")
            continue

        sc = ScrapingConcillors()
        sc.input_CVL_session(num)
        sc.ret_CVL()

        bill_ids = [id for id, v in sc.CVL_bills.items() if v.get('vote_type') == '記名投票']
        if not bill_ids:
            print("  スキップ（記名投票なし）")
            continue

        save_csv(sc, num)

    print("\n===== 全会期 処理完了 =====")


if __name__ == "__main__":
    run()
