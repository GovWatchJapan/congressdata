# -*- coding: utf-8 -*-
"""
議員プロフィール（読み・本名・当選年・当選回数・顔写真と紹介ページのURL）を
参議院の議員紹介ページから取得し、data/profiles.json にまとめる（issue #2）。

経歴の本文と顔写真の画像は保存しない（紹介ページと写真のURLだけを持つ）。
取得済みの議員は、任期満了日が変わる（改選される）まで取り直さない。

    python profiles.py              # 未取得の議員を全員取得
    python profiles.py --limit 3    # 動作確認用に3名だけ
"""
import argparse
import glob
import json
import os
import re
import sys
import unicodedata
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from scraping import polite_requester

DATA_DIR = "data"
PATH = os.path.join(DATA_DIR, "profiles.json")
SOURCE = "参議院ウェブサイトの議員紹介ページ。写真・経歴の著作権は参議院等に帰属"
MAX_CONSECUTIVE_FAILURES = 5  # ページ構成の変化などで失敗が続くときは打ち切る

ERA_YEAR = r"(?:昭和|平成|令和)\s*(?:\d+|元)\s*年"
ELECTED = re.compile(
    rf"({ERA_YEAR}(?:\s*[、,]\s*(?:昭和|平成|令和)?\s*(?:\d+|元)\s*年)*)"
    r"[\s/|]*当選\s*(\d+)\s*回")


def parse_profile(html, url):
    """紹介ページから項目を抜き出す。読みか当選回数が取れなければ None"""
    soup = BeautifulSoup(html, "html.parser")
    title = unicodedata.normalize("NFKC", soup.title.get_text() if soup.title else "")
    text = unicodedata.normalize("NFKC", soup.get_text(" "))

    reading = re.search(r"\(([ぁ-ゖァ-ヺー\s]+)\)", title)
    elected = ELECTED.search(text)
    if not reading or not elected:
        return None

    legal = re.search(r"[\[(]\s*本名\s*:?\s*([^\])]+)[\])]", text)
    photo = soup.find("img", src=re.compile(r"photo/"))
    return {
        "reading": " ".join(reading.group(1).split()),
        "legal_name": " ".join(legal.group(1).split()) if legal else "",
        "url": url,
        "photo_url": urljoin(url, photo["src"]) if photo else "",
        "elected_years": re.sub(r"\s", "", elected.group(1)),
        "elected_count": int(elected.group(2)),
    }


def latest_members():
    """番号が最大の members_{会期}.json（現職の一覧）を返す"""
    files = {}
    for path in glob.glob(os.path.join(DATA_DIR, "members_*.json")):
        m = re.fullmatch(r"members_(\d+)\.json", os.path.basename(path))
        if m:
            files[int(m.group(1))] = path
    if not files:
        sys.exit("data/members_*.json がありません")
    with open(files[max(files)], encoding="utf-8") as f:
        return json.load(f)


def load_profiles():
    try:
        with open(PATH, encoding="utf-8") as f:
            profiles = json.load(f)["profiles"]
    except FileNotFoundError:
        return {}
    # term がないものは旧形式（経歴本文を含む）なので引き継がない
    return {name: p for name, p in profiles.items() if "term" in p}


def save(profiles):
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump({"_source": SOURCE, "profiles": dict(sorted(profiles.items()))},
                  f, ensure_ascii=False, indent=1)


def update(limit=None):
    profiles = load_profiles()
    targets = [(name, info) for name, info in latest_members().items()
               if info.get("url") and profiles.get(name, {}).get("term") != info.get("term", "")]
    targets = targets[:limit]
    print(f"取得対象: {len(targets)}名（取得済み: {len(profiles)}名）")

    failed, in_a_row = [], 0
    for name, info in targets:
        try:
            response = polite_requester.get(info["url"])
            record = (parse_profile(response.content.decode("utf-8", "ignore"), info["url"])
                      if response.status_code == 200 else None)
        except requests.exceptions.RequestException as e:
            print(f"  {name}: 取得失敗（{e}）")
            record = None

        if record:
            profiles[name] = {**record, "term": info.get("term", "")}
            in_a_row = 0
        else:
            failed.append(name)
            in_a_row += 1
            print(f"  {name}: 読み取れませんでした → {info['url']}")
            if in_a_row >= MAX_CONSECUTIVE_FAILURES:
                print(f"  {MAX_CONSECUTIVE_FAILURES}件続けて失敗したため中止します")
                break

    save(profiles)
    print(f"{PATH}: {len(profiles)}名 / 取得失敗 {len(failed)}件")
    return failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="取得する人数の上限（動作確認用）")
    sys.exit(1 if update(parser.parse_args().limit) else 0)
