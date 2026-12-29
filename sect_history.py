# -*- coding: utf-8 -*-
"""
議員の「いまの会派」を、投票とは独立に追跡するモジュール（issue #9）。

votes_*.csv の会派は「その投票をした時点の会派」であり、投票のない期間に起きた変更は
現れない。閉会中の改称・解散・移籍を拾うため、最新会期の議員一覧（giin.htm）を週1回だけ
読み、前回と違っていれば data/sect_history.json に追記する。

giin.htm の会派は略称（「自民」「い党」など）なので、投票ページの正式名とは比べず、
略称どうしで比べる。

    [{"sect": "れ新", "first_seen": "...", "last_seen": "...", "basis": "official"}, ...]

first_seen は「変更された日」ではなく「変更を確認した日」。正確な日付が分かっている変更は
config/sect_events.json に出典つきで書く（basis が "event" になる）。
"""
import datetime
import json
import os

import requests

from scraping import ScrapingConcillors

SECT_HISTORY_PATH = os.path.join("data", "sect_history.json")
SECT_EVENTS_PATH = os.path.join("config", "sect_events.json")
MIN_MEMBERS = 200  # これより少なければページの読み取りに失敗しているとみなす


def _load(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def apply_snapshot(history, sects, as_of, source_url, basis="official"):
    """{議員名: 会派略称} を履歴に重ね、会派が変わった議員を [(議員名, 前, 後)] で返す"""
    changes = []
    for name, sect in sects.items():
        if not sect:
            continue
        entries = history.setdefault(name, [])
        if entries and entries[-1]["sect"] == sect:
            entries[-1]["last_seen"] = max(entries[-1]["last_seen"], as_of)
            continue
        # 手動で登録した改称・解散より前の会派が出てきた場合は、
        # ページの更新が止まっているとみなして無視する（閉会後の議員一覧など）
        if entries and entries[-1]["basis"] == "event" and sect in [e["sect"] for e in entries[:-1]]:
            continue
        if entries:
            changes.append((name, entries[-1]["sect"], sect))
        entries.append({"sect": sect, "first_seen": as_of, "last_seen": as_of,
                        "basis": basis, "source_url": source_url})
    return changes


def apply_events(history, events):
    """
    日付の分かっている会派の改称・解散を反映する。何度実行しても結果は同じ。
    その日より後に公式ページで旧会派のままと確認できている議員には適用しない。
    """
    changes = []
    for ev in sorted(events, key=lambda e: e["date"]):
        for name, entries in history.items():
            last = entries[-1]
            if last["sect"] == ev["from"] and last["last_seen"] < ev["date"]:
                entries.append({"sect": ev["to"], "first_seen": ev["date"], "last_seen": ev["date"],
                                "basis": "event", "source_url": ev["source_url"]})
                changes.append((name, ev["from"], ev["to"]))
    return changes


def sync_official_sects(session_num, today=None):
    """最新会期の giin.htm を読み、会派の履歴を更新する"""
    if session_num is None:
        print("[sect] 最新会期が分からないためスキップします")
        return []
    today = today or datetime.date.today().isoformat()
    history = _load(SECT_HISTORY_PATH, {})
    changes = apply_events(history, _load(SECT_EVENTS_PATH, {}).get("events", []))

    url = f"https://www.sangiin.go.jp/japanese/joho1/kousei/giin/{session_num}/giin.htm"
    sc = ScrapingConcillors()
    try:
        found = sc.ret_concillors(url=url)
    except requests.exceptions.RequestException as e:
        print(f"[sect] 議員一覧の取得に失敗しました（{e}）")
        found = False
    sects = {name: info["sect"] for name, info in sc.CVL_concillors.items()} if found else {}
    if len(sects) >= MIN_MEMBERS:
        changes += apply_snapshot(history, sects, today, url)
    else:
        print(f"[sect] 議員一覧を読めなかったため、会派の照合を見送ります（{len(sects)}名）")

    for name, before, after in changes:
        print(f"[sect] {name}: {before} → {after}")
    with open(SECT_HISTORY_PATH, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2, sort_keys=True)
    return changes
