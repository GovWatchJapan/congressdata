# -*- coding: utf-8 -*-
"""
議案情報（発議者・付託委員会・議案ページURLなど）を data/bills_{会期}.json にまとめ、
votes_{会期}.csv の法案IDと結びつけるモジュール（issue #4）。

取得元は2つ。どちらも同じ形式で保存する。このプロジェクトでは 2（参議院サイト）を使う。
  1. SmartNews メディア研究所の公開データ（MIT License）… 過去会期の一括取り込み用。
     参議院サイトに負荷をかけずに済む。
     https://github.com/smartnews-smri/house-of-councillors
  2. 参議院サイトの議案情報ページ … 1. に載っていない新しい会期用。

使い方:
    python bills.py --import-csv gian.csv --sessions 214 217 219 221
    python bills.py --fetch 214 216 222
    python bills.py --update          # 定期実行用
"""
import argparse
import csv
import json
import os
import re
import unicodedata
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from scraping import polite_requester

DATA_DIR = "data"
SMARTNEWS_URL = "https://github.com/smartnews-smri/house-of-councillors"
GIAN_URL = "https://www.sangiin.go.jp/japanese/joho1/kousei/gian/{}/gian.htm"

A, C, P = "議案審議情報一覧", "参議院委員会等経過情報", "参議院本会議経過情報"
FIELDS = {   # 保存するキー ← 「表の名前 - 見出し」
    "submitted_on":     f"{A} - 提出日",
    "first_house":      f"{A} - 先議区分",
    "carried_over":     f"{A} - 継続区分",
    "sponsor":          f"{A} - 発議者",
    "submitter":        f"{A} - 提出者",
    "submitter_type":   f"{A} - 提出者区分",
    "referred_on":      f"{C} - 本付託日",
    "committee":        f"{C} - 付託委員会等",
    "committee_result": f"{C} - 議決・継続結果",
    "decided_on":       f"{P} - 議決日",
    "decision":         f"{P} - 議決",
    "voting_method":    f"{P} - 採決方法",
    "promulgated_on":   "その他の情報 - 公布年月日",
    "law_number":       "その他の情報 - 法律番号",
}
DATE_KEYS = ("submitted_on", "referred_on", "decided_on", "promulgated_on")


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\u3000", " ")).strip()


def to_iso(s):
    m = re.search(r"(令和|平成|昭和)(\d+|元)年(\d+)月(\d+)日", unicodedata.normalize("NFKC", s or ""))
    if not m:
        return clean(s)
    year = {"令和": 2018, "平成": 1988, "昭和": 1925}[m[1]] + (1 if m[2] == "元" else int(m[2]))
    return f"{year}-{int(m[3]):02d}-{int(m[4]):02d}"


def split_sponsor(text):
    """'秋野公造君 外3名' → ('秋野公造', 3)。人名でなければ (None, 0)"""
    s = re.sub(r"\s", "", unicodedata.normalize("NFKC", text or ""))
    m = re.fullmatch(r"(.+?)君(?:外(\d+)名)?", s)
    return (m[1], int(m[2] or 0)) if m else (None, 0)


def title_key(title):
    """投票ページと議案ページの件名を比べるため、「日程第１」や「（衆議院提出）」を除く"""
    s = re.sub(r"\s", "", unicodedata.normalize("NFKC", title))
    s = re.sub(r"^日程第\d+", "", s)
    s = re.sub(r"「委員長報告のとおり[^」]*」$", "", s)  # 決算は「是認」「警告」が別々の投票になる
    while True:
        t = re.sub(r"\([^()]*(提出|送付|継続|発議)[^()]*\)$", "", s)
        if t == s:
            return s
        s = t


def make_record(kind, session, number, title, url, get, vote_url):
    rec = {"kind": kind, "submitted_session": int(session), "number": int(number),
           "title": clean(title), "url": url}
    rec.update({key: clean(get(src)) for key, src in FIELDS.items()})
    for key in DATE_KEYS:
        rec[key] = to_iso(rec[key])
    rec["sponsor_lead"], rec["sponsor_others"] = split_sponsor(rec["sponsor"])
    # 1つの議案が複数回に分けて採決されることがある（同意人事、決算など）
    rec["vote_ids"] = list(dict.fromkeys(re.findall(r"\d+-\d+-v\d+", vote_url or "")))
    return rec


def record_id(rec):
    return f"{rec['submitted_session']}-{rec['kind']}-{rec['number']}"


# ── 取得元1：SmartNews の CSV ────────────────────
def import_smartnews(csv_file, session):
    csv.field_size_limit(10 ** 9)
    bills = {}
    with open(csv_file, encoding="utf-8-sig") as f:
        for x in csv.DictReader(f):
            if x["審議回次"] == str(session):
                rec = make_record(x["種類"], x["提出回次"], x["提出番号"], x["件名"], x["議案URL"],
                                  lambda k: x.get(k, ""), x[f"{P} - 投票結果"])
                bills[record_id(rec)] = rec
    return bills


# ── 取得元2：参議院サイト ────────────────────────
def parse_list(html, base_url):
    """議案一覧ページ → [(種類, 提出回次, 番号, 件名, URL)]"""
    items = []
    for table in BeautifulSoup(html, "html.parser").find_all("table", class_="list_c"):
        kind = unicodedata.normalize("NFKC", table.get("summary", "")).replace("一覧", "")
        kind = kind.replace("(", "（").replace(")", "）")  # 取り込みデータの表記にそろえる
        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            link = tds[2].find("a") if len(tds) >= 3 else None
            nums = [unicodedata.normalize("NFKC", td.get_text()).strip() for td in tds[:2]]
            if link and all(n.isdigit() for n in nums):
                items.append((kind, *nums, link.get_text(), urljoin(base_url, link["href"])))
    return items


def parse_detail(html):
    """議案の個別ページ → ({'表の名前 - 見出し': 値}, 投票結果ページのURL（複数あれば空白区切り）)"""
    values = {}
    soup = BeautifulSoup(html, "html.parser")
    # 採決方法の行が複数あっても取りこぼさないよう、ページ内の投票結果リンクをすべて拾う
    vote_urls = [a["href"] for a in soup.find_all("a", href=re.compile(r"\d+-\d+-v\d+\.htm"))]
    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            th, td = tr.find("th"), tr.find("td")
            if not (th and td):
                continue
            heading = clean(th.get_text())
            # 委員会の結果は「議決・継続結果」のほか「議決」という見出しのページがある
            if table.get("summary", "") == C and heading.startswith("議決") and heading != "議決日":
                heading = "議決・継続結果"
            key = f"{table.get('summary', '')} - {heading}"
            values[key] = td.get_text()
            if key == f"{P} - 採決方法":
                values[key] = re.split(r"[（(]", values[key])[0]
    return values, " ".join(vote_urls)


def is_settled(rec):
    """この先内容が変わらない議案（公布済み、または公布を伴わない形で結論が出たもの）"""
    return bool(rec["promulgated_on"]) or rec["decision"] in ("否決", "同意", "承認", "承諾", "是認")


def fetch_session(session, known):
    """結論の出た議案は内容が変わらないので、保存済みならページを取り直さない"""
    url = GIAN_URL.format(session)
    page = polite_requester.get(url)
    items = parse_list(page.content.decode("utf-8", "ignore"), url) if page.status_code == 200 else []
    if not items:
        raise RuntimeError(f"議案一覧を読み取れませんでした（status={page.status_code}, url={url}）")
    bills, failed = {}, 0
    for i, (kind, sess, number, title, link) in enumerate(items, 1):
        if i % 20 == 0:
            print(f"  進捗: {i}/{len(items)} 件", flush=True)
        old = known.get(f"{int(sess)}-{kind}-{int(number)}")
        if old and is_settled(old):
            bills[record_id(old)] = old
            continue
        detail = polite_requester.get(link)
        if detail.status_code != 200:
            print(f"  取得失敗（status={detail.status_code}）: {link}")
            failed += 1
            if old:
                bills[record_id(old)] = old
            continue
        values, vote_url = parse_detail(detail.content.decode("utf-8", "ignore"))
        rec = make_record(kind, sess, number, title, link, lambda k: values.get(k, ""), vote_url)
        bills[record_id(rec)] = rec
    filled = {k: sum(1 for b in bills.values() if b.get(k)) for k in ("submitted_on", "sponsor", "referred_on")}
    print(f"第{session}回: 一覧{len(items)}件 / 取得失敗{failed}件 / 提出日あり{filled['submitted_on']}件"
          f" / 発議者あり{filled['sponsor']}件 / 付託日あり{filled['referred_on']}件")
    return bills


# ── 投票データとの結びつけ ───────────────────────
def link_votes(bills, vote_titles):
    """
    投票ID → 議案。議案ページの投票結果リンクを優先し、なければ件名の一致で補う。
    件名が同じ議案が複数あるときは、取り違えを避けて結びつけない。
    戻り値: 結びつかなかった投票の {投票ID: 件名}
    """
    linked = {v for b in bills.values() for v in b["vote_ids"]}
    by_title = {}
    for b in bills.values():
        by_title.setdefault(title_key(b["title"]), []).append(b)
    left = {}
    for vote_id, title in vote_titles.items():
        if vote_id in linked:
            continue
        found = by_title.get(title_key(title), [])
        if len(found) == 1:
            found[0]["vote_ids"].append(vote_id)
        else:
            left[vote_id] = title
    return left


def load_vote_titles(session):
    path = os.path.join(DATA_DIR, f"votes_{session}.csv")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig") as f:
        rows = csv.reader(f)
        ids, titles = next(rows), next(rows)
    return {i: t for i, t in zip(ids, titles) if i}


def bills_path(session):
    return os.path.join(DATA_DIR, f"bills_{session}.json")


def load(session):
    if not os.path.exists(bills_path(session)):
        return {}
    with open(bills_path(session), encoding="utf-8") as f:
        return json.load(f)["bills"]


def save(session, bills, source, is_open=False):
    titles = load_vote_titles(session)
    left = link_votes(bills, titles)
    with open(bills_path(session), "w", encoding="utf-8") as f:
        # _open: 最新の会期のしるし。次の会期が始まった後に一度だけ取り直して外す
        head = {"_source": source, **({"_open": True} if is_open else {})}
        json.dump({**head, "bills": bills}, f, ensure_ascii=False, indent=1)
    print(f"第{session}回: 議案{len(bills)}件 / 投票{len(titles)}件中{len(titles) - len(left)}件と対応")
    for vote_id, title in left.items():
        print(f"  未対応 {vote_id}: {title[:60]}")


def sessions_to_update(latest):
    """
    定期実行で取り直す会期。
    最新の会期、前回まで最新だった会期、保存済みの次から最新までの会期。
    """
    saved, targets = [], {latest}
    for name in os.listdir(DATA_DIR):
        m = re.fullmatch(r"bills_(\d+)\.json", name)
        if not m:
            continue
        saved.append(int(m[1]))
        with open(os.path.join(DATA_DIR, name), encoding="utf-8") as f:
            if json.load(f).get("_open"):
                targets.add(int(m[1]))
    if saved:
        targets.update(range(max(saved) + 1, latest + 1))
    return sorted(targets)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--import-csv", help="SmartNews の gian.csv")
    ap.add_argument("--sessions", nargs="+", type=int, default=[])
    ap.add_argument("--fetch", nargs="+", type=int, default=[], help="参議院サイトから取得する会期（複数可）")
    ap.add_argument("--update", action="store_true", help="定期実行用。必要な会期だけ更新する")
    args = ap.parse_args()
    latest = None
    if args.update:
        from main import get_latest_session_number
        latest = get_latest_session_number()
        if latest is None:
            raise SystemExit("最新の会期番号を取得できませんでした")
        args.fetch = sessions_to_update(latest)
        print(f"議案情報を更新する会期: {args.fetch}")
    for n in args.sessions if args.import_csv else []:
        save(n, import_smartnews(args.import_csv, n), f"{SMARTNEWS_URL} (MIT License)。原典は参議院ウェブサイト")
    errors = []
    for n in args.fetch:  # 会期ごとに保存するので、途中で失敗しても取得済みの分は残る
        try:
            save(n, fetch_session(n, load(n)), GIAN_URL.format(n), is_open=(n == latest))
        except (RuntimeError, requests.exceptions.RequestException) as e:
            print(f"第{n}回: 失敗 → {e}")
            errors.append(n)
    if errors:
        raise SystemExit(f"取得できなかった会期: {errors}")
