# -*- coding: utf-8 -*-
"""
参議院サイトを模した応答を返して main.run() を通しで動かすテスト（通信はしない）。

    pip install pytest && pytest tests
"""
import csv
import datetime
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import main
import scraping

SITE = "https://www.sangiin.go.jp"
NAMES = [f"議員{i:03d}" for i in range(210)]


class Response:
    def __init__(self, body="", status=200, headers=None):
        self.content = body.encode("utf-8")
        self.status_code = status
        self.headers = headers or {}


class Site:
    """URL → HTML の疑似サイト。取得されたURLを log に残す"""

    def __init__(self):
        self.pages, self.log, self.fail = {}, [], {}

    def get(self, url, **kwargs):
        self.log.append(url)
        if self.fail.get(url):
            return self.fail[url].pop(0)
        return Response(self.pages[url]) if url in self.pages else Response("not found", 404)

    def sessions(self, items):
        links = "".join(f'<a href="/japanese/touhyoulist/{n}/vote_ind.htm">第{n}回国会（{a}～{b}）</a>' for n, a, b in items)
        self.pages[f"{SITE}/japanese/touhyoulist/touhyoulist.html"] = links

    def bills(self, num, items):
        rows = "".join(f'<tr><th class="touhyo_date" rowspan="1">{d}</th>'
                       f'<td><a href="{i}.htm">{name}</a></td></tr>' for i, name, d in items)
        self.pages[f"{SITE}/japanese/touhyoulist/{num}/vote_ind.htm"] = f"<table>{rows}</table>"

    def vote(self, num, bill_id, groups):
        """groups: [(会派, [(議員名, 賛成/反対/無効)])]。None なら起立採決"""
        body = "起立採決"
        if groups is not None:
            span = {"賛成": '<span class="pros">賛成</span>', "反対": '<span class="cons">反対</span>',
                    "無効": '<span class="novote">投票なし</span>'}
            body = '<div id="ContentsBox">' + "".join(
                f'<h4 class="party">{sect}({len(ms)}名)</h4><dl class="sanpilist">' + "".join(
                    f'<li class="giin">{span[v]}<span class="names">{n}</span></li>' for n, v in ms) + "</dl>"
                for sect, ms in groups) + "</div>"
        self.pages[f"{SITE}/japanese/touhyoulist/{num}/{bill_id}.htm"] = body

    def giin(self, num, sects):
        rows = "".join(f'<tr><td><a class="Graylink" href="../profile/{i}.htm">{n}</a></td><td>よみ</td>'
                       f'<td>{s}</td><td>東京</td><td>令和10年7月25日</td></tr>'
                       for i, (n, s) in enumerate(sects.items()))
        self.pages[f"{SITE}/japanese/joho1/kousei/giin/{num}/giin.htm"] = \
            f'<table class="list"></table><table class="list">{rows}</table>'

    def yakuin(self, num, roles):
        rows = "".join(f'<tr><th>{r}</th><td><a href="x">{n}</a></td></tr>' for r, n in roles)
        self.pages[f"{SITE}/japanese/joho1/kousei/giin/{num}/yakuin.htm"] = f"<table>{rows}</table>"


def wareki(d):
    return f"令和{d.year - 2018:02d}年{d.month}月{d.day}日"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    os.makedirs("config")
    with open("config/csv_fields.json", "w") as f:
        json.dump({"fields": ["district", "role"]}, f)
    s = Site()
    monkeypatch.setattr(scraping.requests, "get", s.get)
    monkeypatch.setattr(scraping.time, "sleep", lambda _: None)
    return s


def run(site):
    scraping.polite_requester._page_cache.clear()
    site.log.clear()
    main.run()


def table(num):
    with open(f"data/votes_{num}.csv", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    return {r[0]: dict(zip(rows[0][6:], r[6:])) for r in rows[4:]}, {r[0]: r[:6] for r in rows[4:]}


def days_ago(n):
    return datetime.date.today() - datetime.timedelta(days=n)


def setup_open_session(site, end):
    site.sessions([(300, wareki(days_ago(60)), wareki(end))])
    site.bills(300, [("300-01-v001", "法案A", wareki(days_ago(20))), ("300-01-v002", "法案B", wareki(days_ago(20)))])
    site.vote(300, "300-01-v001", [("甲野党", [(n, "賛成") for n in NAMES[:100]]),
                                   ("乙野党", [(n, "無効" if n == "議員150" else "反対") for n in NAMES[100:]])])
    site.vote(300, "300-01-v002", None)
    site.giin(300, {n: "甲" if i < 100 else "乙" for i, n in enumerate(NAMES)})
    site.yakuin(300, [("議長", "議員150"), ("予算委員長", "議員000"), ("懲罰委員長", "議員000")])


def test_first_run_has_no_false_sect_change(site):
    setup_open_session(site, days_ago(-10))
    run(site)
    votes, info = table(300)
    assert info["議員000"] == ["議員000", "甲野党", "", "0.0%", "東京", "予算委員長、懲罰委員長"]
    assert info["議員150"][3] == "100.0%" and info["議員150"][5] == "議長"
    assert len(site.log) == len(set(site.log)), "同じページを二度取得している"


def test_votes_follow_names_even_if_order_changes(site):
    setup_open_session(site, days_ago(-10))
    run(site)
    # 並び順が逆で、新しい議員がいて、乙野党が改称した投票が増える
    site.bills(300, [("300-02-v001", "法案C", wareki(days_ago(2))),
                     ("300-01-v001", "法案A", wareki(days_ago(20))), ("300-01-v002", "法案B", wareki(days_ago(20)))])
    site.vote(300, "300-02-v001", [("新乙党", [(n, "無効") for n in ["新人"] + NAMES[:99:-1]]),
                                   ("甲野党", [(n, "賛成") for n in NAMES[99::-1]])])
    run(site)
    votes, info = table(300)
    assert votes["議員000"] == {"300-01-v001": "賛成", "300-02-v001": "賛成"}
    assert votes["議員209"] == {"300-01-v001": "反対", "300-02-v001": "無効"}
    assert votes["新人"] == {"300-01-v001": "", "300-02-v001": "無効"}
    assert info["議員209"][1:4] == ["新乙党", f"{wareki(days_ago(2))}: 乙野党→新乙党", "50.0%"]
    assert not any("300-01-v" in u for u in site.log), "取得済みの法案を取り直している"

    run(site)  # 新しい投票がない週：正式名・履歴・役職が消えない
    assert table(300)[1]["議員209"][1:3] == ["新乙党", f"{wareki(days_ago(2))}: 乙野党→新乙党"]
    assert table(300)[1]["議員150"][5] == "議長"
    with open("data/members_300.json", encoding="utf-8") as f:
        members = json.load(f)
    assert members["議員209"]["sect"] == "新乙党" and members["議員150"]["role"] == "議長"
    assert all("role" in m for m in members.values())


def test_votes_after_last_run_are_collected_then_session_is_closed(site):
    setup_open_session(site, days_ago(-10))
    run(site)
    # 会期が終わってから次の実行。会期末の投票が増えている
    site.sessions([(300, wareki(days_ago(60)), wareki(days_ago(8)))])
    site.bills(300, [("300-01-v001", "法案A", wareki(days_ago(20))), ("300-03-v001", "法案D", wareki(days_ago(9)))])
    site.vote(300, "300-03-v001", [("甲野党", [(n, "反対") for n in NAMES])])
    url = f"{SITE}/japanese/touhyoulist/300/300-03-v001.htm"
    site.fail[url] = [Response("error", 500)]
    run(site)
    assert "300-03-v001" not in table(300)[0]["議員000"]
    assert not os.path.exists("data/session_status.json"), "未取得があるのに完結扱いにしている"
    run(site)
    assert table(300)[0]["議員000"]["300-03-v001"] == "反対"
    run(site)  # 完結後は投票ページに触れない
    assert not any("/touhyoulist/300/" in u for u in site.log)


def test_retry_after_and_roles_survive_outage(site):
    setup_open_session(site, days_ago(-10))
    url = f"{SITE}/japanese/touhyoulist/300/300-01-v001.htm"
    site.fail[url] = [Response("busy", 503, {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})]
    run(site)
    assert table(300)[0]["議員000"]["300-01-v001"] == "賛成"
    del site.pages[f"{SITE}/japanese/joho1/kousei/giin/300/yakuin.htm"]
    run(site)
    assert table(300)[1]["議員150"][5] == "議長"


def test_official_sect_change_without_votes(site):
    setup_open_session(site, days_ago(-10))
    run(site)
    site.giin(300, {n: "甲" if i < 100 else "無所属" for i, n in enumerate(NAMES)})
    run(site)
    with open("data/sect_history.json", encoding="utf-8") as f:
        hist = json.load(f)
    assert [e["sect"] for e in hist["議員150"]] == ["乙", "無所属"]
    assert [e["sect"] for e in hist["議員000"]] == ["甲"]
    assert table(300)[1]["議員150"][1] == "乙野党", "投票時点の会派は書き換えない"


def test_session_missing_from_list_is_still_collected(site):
    setup_open_session(site, days_ago(8))
    site.bills(301, [("301-01-v001", "法案E", wareki(days_ago(3)))])
    site.vote(301, "301-01-v001", [("甲野党", [(n, "賛成") for n in NAMES])])
    run(site)
    assert table(301)[0]["議員000"] == {"301-01-v001": "賛成"}
    with open("data/session_status.json", encoding="utf-8") as f:
        assert "301" not in json.load(f), "終了日が分からない会期を完結扱いにしている"


def test_stale_member_list_does_not_undo_event():
    import sect_history
    history = {}
    sect_history.apply_snapshot(history, {"甲": "旧"}, "2026-01-01", "u")
    sect_history.apply_events(history, [{"date": "2026-12-24", "from": "旧", "to": "無所属", "source_url": "e"}])
    assert sect_history.apply_snapshot(history, {"甲": "旧"}, "2026-12-29", "u") == []
    assert history["甲"][-1]["sect"] == "無所属"
    assert sect_history.apply_snapshot(history, {"甲": "別"}, "2027-01-30", "u") == [("甲", "無所属", "別")]
