# -*- coding: utf-8 -*-
import requests
from bs4 import BeautifulSoup
import re
import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin
import time
import random

REQUEST_MIN_DELAY = 0.8       # 最低でもこれだけは間隔を空ける
REQUEST_MAX_DELAY = 5.0       # 応答が遅くても、際限なく広げすぎない上限
REQUEST_LATENCY_FACTOR = 2.0  # 直近の応答時間の何倍を次の間隔にするか
REQUEST_TIMEOUT = 60          # 応答がないとき、これ以上は待たない（秒）
RETRY_AFTER_DEFAULT = 30.0    # 429/503 で Retry-After が無い・読めないときの待機秒数
RETRY_AFTER_MAX = 300.0       # Retry-After がこれより長ければ再試行せず諦める
USER_AGENT = (
    "GovWatchJapan-congressdata/1.0 "
    "(+https://github.com/GovWatchJapan/congressdata; "
    "Non-commercial civic-tech project collecting Diet voting records. "
    "Contact via GitHub Issues on the repository above.)"
)

class PoliteRequester:
    """
    情報源サーバーへの配慮のため、リクエスト間隔を管理するクラス。

    ・応答を受け取り終えてから次のリクエストまで、必ず間隔を空ける
      （こちらの処理にかかった時間は差し引く）
    ・サーバーの応答時間に応じて、次回の間隔を適応的に調整する
      （応答が遅い＝負荷がかかっているとみなし、間隔を広げる）
    ・429 / 503 応答時は Retry-After ヘッダーに従って待ち、1回だけ再試行する
    ・同じ実行の中で同じページは1回しか取得しない
    """

    def __init__(self):
        self._next_delay = REQUEST_MIN_DELAY
        self._last_request_started_at = None
        self._page_cache = {}  # 同じ実行の中で同じページを二度取りに行かないための控え

    def get(self, url, **kwargs):
        cacheable = not kwargs
        if cacheable and url in self._page_cache:
            return self._page_cache[url]

        response = self._request(url, **kwargs)
        if response.status_code in (429, 503):
            wait = self._retry_after_seconds(response)
            if wait <= RETRY_AFTER_MAX:
                print(f"  {response.status_code}応答: {wait:.0f}秒待機して1回だけ再試行します")
                time.sleep(wait)
                response = self._request(url, **kwargs)

        if cacheable and response.status_code in (200, 404):
            self._page_cache[url] = response
        return response

    def _request(self, url, **kwargs):
        self._wait_if_needed()

        headers = dict(kwargs.pop('headers', None) or {})
        headers.setdefault('User-Agent', USER_AGENT)
        kwargs.setdefault('timeout', REQUEST_TIMEOUT)

        start = time.monotonic()
        self._last_request_started_at = start
        response = requests.get(url, headers=headers, **kwargs)
        elapsed = time.monotonic() - start

        adaptive = min(REQUEST_MAX_DELAY, max(REQUEST_MIN_DELAY, elapsed * REQUEST_LATENCY_FACTOR))
        self._next_delay = elapsed + adaptive * random.uniform(0.9, 1.1)
        return response

    @staticmethod
    def _retry_after_seconds(response):
        """Retry-After は秒数と日時の2形式がある。読めなければ既定値を返す"""
        raw = response.headers.get('Retry-After', '')
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
        try:
            until = parsedate_to_datetime(raw)
            return max(0.0, (until - datetime.datetime.now(until.tzinfo)).total_seconds())
        except (TypeError, ValueError):
            return RETRY_AFTER_DEFAULT

    def _wait_if_needed(self):
        if self._last_request_started_at is None:
            return
        elapsed_since_last = time.monotonic() - self._last_request_started_at
        remaining = self._next_delay - elapsed_since_last
        if remaining > 0:
            time.sleep(remaining)


polite_requester = PoliteRequester()

class ScrapingConcillors:

    def __init__(self):
        JST = datetime.timezone(datetime.timedelta(hours=+9), 'JST')
        now = datetime.datetime.now(JST)
        self.today = now.strftime("%Y/%-m/%-d")
        self.date_input = ""
        self.init_CVL()

    def init_CVL(self):
        self.CVL_rooturl = "https://www.sangiin.go.jp"
        self.CVL_commonurl = self.CVL_rooturl + "/japanese/touhyoulist/"
        self.CVL_concillorsurl = self.CVL_rooturl + "/japanese/joho1/kousei/giin/"
        self.index = "touhyoulist.html"
        self.index_session = 'vote_ind.htm'
        self.index_concillors = 'giin.htm'
        self.index_yakuin = 'yakuin.htm'  

        self.CVL_session = {'number': 0, 'name': '', 'url': '', 'url_concillors': ''}
        self.CVL_bills = {}
        self.CVL_votes = {}
        self.CVL_concillors = {}
        self._sect_history = {}  # {議員名: [(法案ID, 日付, 会派表記), ...]}（投票ページ掲載順）
        self.last_archive_names = []  # 直近の ret_concillors(source="archive") で処理した議員名
        self.CVL_officers = {}                    #（{'議長': 氏名, '副議長': 氏名}）

    def input_CVL_session(self, session):
        """会期番号を指定する"""
        self.CVL_session['number'] = session

    def ret_CVL(self, session=None, known_bill_types=None, known_votes=None, known_sects=None):
        """
        指定された会期情報で全プロセスを実行する。

        known_bill_types: {法案id: vote_type} 既に判定済みの法案があれば渡す。
                           該当法案は ret_votes() で再取得しない。
        known_votes: {議員名: {法案id: 投票結果}} 既存の投票結果。
                      known_bill_types で記名投票と判定済みの法案分を渡す。
        known_sects: {議員名: 会派} 前回実行時点での最新の会派表記。
                      会派変更検出の起点として使う（seed_sect_history参照）。
        """
        if session is None:
            session = self.CVL_session['number']
        CVL_IP = polite_requester.get(self.CVL_commonurl + self.index)
        soup_CVL_IP = BeautifulSoup(CVL_IP.content.decode("utf-8", "ignore"), "html.parser")
        end = "{}/{}".format(self.CVL_session['number'], self.index_session)
        session = soup_CVL_IP.find(href=re.compile('/' + end))
        # 一覧に未掲載でも、投票結果ページがあれば取得する
        if session is None and polite_requester.get(self.CVL_commonurl + end).status_code != 200:
            print("その会期は存在しません")
            return
        else:
            self.CVL_session['name'] = session.text if session else f"第{self.CVL_session['number']}回"
            self.CVL_session['url'] = "{}{}".format(self.CVL_commonurl, end)
            self.CVL_session['url_concillors'] = "{}{}/{}".format(
                self.CVL_concillorsurl, self.CVL_session['number'], self.index_concillors)

        self.ret_ids()

        if known_bill_types:
            for id, vote_type in known_bill_types.items():
                if id in self.CVL_bills:
                    self.CVL_bills[id]['vote_type'] = vote_type
        if known_votes:
            for name, votes in known_votes.items():
                self.CVL_votes.setdefault(name, {}).update(votes)
        if known_sects:
            self.seed_sect_history(known_sects)
            # 会派の正式名を先に入れておく。こうしないと、今回新しい投票がなかった議員の会派が
            # このあと ret_concillors() で giin.htm の略称（「自民」など）に置き換わってしまう。
            for name, sect in known_sects.items():
                self.CVL_concillors.setdefault(name, {
                    'sect': sect, 'url': '', 'district': '', 'term': '',
                    'change': '', 'role': '',
                    'source': 'missing', 'source_url': '', 'fetched_at': '',
                })

        self.ret_votes()
        self.ret_concillors()
        # 役職は main.py の backfill_roles() が members_*.json に書き込み済み。
        # ここで yakuin.htm を取り直すと同じページを二度読むことになるため、呼ばない。

    def ret_yakuin(self, url=None):
        """
        役員一覧ページ（yakuin.htm）から役職と氏名の対応を取得する。
        議長・副議長だけでなく、常任委員長・特別委員長・調査会長・各審査会長
        など、表に載っている役職をすべて拾う（事務総長のみ議員でないため除外）。

        議長・副議長は参議院の先例上、表決に加わらない慣例があるため
        （参議院先例録59・66）、無効票率だけでは「欠席」なのか「役職上投票し
        ない立場」なのかが区別できない。それ以外の役職（委員長等）は本会議
        の表決自体には通常どおり参加するため、あくまで属性情報として扱う。

        url: 取得先URL。省略時は当該会期の公式ページ
             （self.CVL_concillorsurl + 会期番号 + /yakuin.htm）を使う。
             Wayback Machine等のアーカイブURLを渡すこともできる。

        戻り値: {役職名: 氏名, ...} 形式の辞書。self.CVL_officers にも保持する。

        ※ 会期中に役職者が交代した場合、このページはスクレイピング時点の
          最新の役員構成のみを反映する（過去の在任者は捕捉できない）。
        """
        if url is None:
            url = "{}{}/{}".format(
                self.CVL_concillorsurl, self.CVL_session['number'], self.index_yakuin)

        request_page = polite_requester.get(url)
        if request_page.status_code != 200:
            print(f"役員情報が取得できませんでした（status={request_page.status_code}, url={url}）")
            self.CVL_officers = {}
            return {}
        soup = BeautifulSoup(request_page.content.decode("utf-8", "ignore"), "html.parser")

        officers = {}
        for tr in soup.find_all("tr"):
            link = tr.find("a")
            if link is None:
                continue  # 事務総長など、議員個人ページへのリンクがない役職は対象外

            cells = tr.find_all(["th", "td"])
            name_cell = link.find_parent(["td", "th"])
            try:
                name_idx = cells.index(name_cell)
            except ValueError:
                continue

            # 氏名セルより手前のセルのうち、空でない最後のものを役職名として採用する
            # （rowspanで区分セルが省略されている行では、細目セルがそのまま役職名になる）
            role = ""
            for cell in cells[:name_idx]:
                text = cell.get_text(strip=True)
                if text:
                    role = text

            if not role:
                continue

            name = link.get_text(strip=True)
            name = re.sub(r'[\[［].*?[\]］]', '', name).replace('\u3000', '').replace(' ', '').strip()
            officers[role] = name

        self.CVL_officers = officers
        if officers:
            print(f"役員情報取得完了（{len(officers)}役職）: {officers}")
        else:
            print(f"役員情報が取得できませんでした（url={url}）")
        return officers

    def ret_concillors(self, url=None, source="official"):
        """
        議員一覧ページから議員情報（URL・選挙区・任期）を取得する。

        url: 取得先URL。省略時は当該会期の公式ページ（self.CVL_session['url_concillors']）を使う。
             Wayback Machine等のアーカイブURLを渡すことで過去データの取得にも使える。
        source: 取得元の種別。"official"（公式サイト）または "archive"（アーカイブ）。
                CVL_concillors の各議員情報に記録される。
                source="archive" で処理した議員名は self.last_archive_names に記録される
                （members_*_archive.json の構築に使う）。
        """
        target_url = url or self.CVL_session['url_concillors']
        request_page = polite_requester.get(target_url)
        soup = BeautifulSoup(request_page.content.decode("utf-8", "ignore"), "html.parser")

        tables = soup.find_all("table", class_="list")
        if len(tables) < 2:
            print(f"議員一覧テーブルが見つかりません（source={source}, url={target_url}）")
            return False

        giin_table = tables[1]
        fetched_at = self.today
        found_any = False
        archive_names = []

        for tr in giin_table.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 4:
                continue

            link = tds[0].find("a", class_="Graylink")
            if link is None:
                continue

            raw = link.get_text()
            name = re.sub(r'[\[［].*?[\]］]', '', raw)
            name = name.replace('\u3000', '').replace(' ', '').replace('　', '').strip()
            href = link.get("href", "")

            # urllib.parse.urljoin で相対パスを正しく絶対URLに変換する。
            # Wayback Machine のアーカイブページ等、特殊なURL構造を持つ場合にも対応できる。
            # urljoin が埋め込みURLの https:// を https:/ に圧縮してしまう場合があるため後処理で修正する。
            profile_url = urljoin(target_url, href)
            profile_url = re.sub(r'(https?:/)(?!/)', r'\1/', profile_url)

            sect     = tds[2].get_text(strip=True)  # 会派
            district = tds[3].get_text(strip=True)  # 選挙区
            term     = tds[4].get_text(strip=True) if len(tds) > 4 else ""  # 任期満了

            found_any = True
            info = {
                'sect':       sect,
                'url':        profile_url,
                'district':   district,
                'term':       term,
                'change':     '',
                'role':       '',
                'source':     source,
                'source_url': target_url,
                'fetched_at': fetched_at,
            }

            if name in self.CVL_concillors:
                # 既存情報があれば選挙区・任期・URL・出典のみ更新（sect/change/roleは他の処理で管理）
                self.CVL_concillors[name]['url']        = info['url']
                self.CVL_concillors[name]['district']   = info['district']
                self.CVL_concillors[name]['term']       = info['term']
                self.CVL_concillors[name]['source']     = info['source']
                self.CVL_concillors[name]['source_url'] = info['source_url']
                self.CVL_concillors[name]['fetched_at'] = info['fetched_at']
                self.CVL_concillors[name].setdefault('role', '')
            else:
                self.CVL_concillors[name] = info

            if source == "archive":
                archive_names.append(name)

        self.last_archive_names = archive_names
        print(f"議員情報取得完了（source={source}）: {len(self.CVL_concillors)}名")
        return found_any

    def fill_missing_concillors_from_archive(self, archive_members):
        """
        公式サイトから取得できなかった議員情報を、アーカイブ済みデータ（dict）から補完する。

        archive_members: {議員名: {sect, url, district, term, source, source_url, fetched_at, ...}}
                          load_members_json() 等で読み込んだ辞書を渡す。

        戻り値: 実際に補完を行った議員名のリスト（呼び出し側で members_*_archive.json を
                構築する際に、CVL_concillors のうちどの議員がアーカイブ由来かを特定するために使う）
        """
        filled_names = []
        for name in list(self.CVL_votes.keys()):
            current = self.CVL_concillors.get(name)
            has_url = current and current.get('url')
            if has_url:
                continue  # 既に情報がある議員はスキップ

            archived = archive_members.get(name)
            if not archived:
                continue  # アーカイブにも情報がない

            self.CVL_concillors[name] = {
                # 今回の投票ページで会派が分かっているなら、古い保存値よりそちらを優先する
                'sect':       (current or {}).get('sect') or archived.get('sect', ''),
                'url':        archived.get('url', ''),
                'district':   archived.get('district', ''),
                'term':       archived.get('term', ''),
                'change':     current.get('change', '') if current else '',
                'role':       archived.get('role', ''),
                'source':     'archive',
                'source_url': archived.get('source_url', ''),
                'fetched_at': archived.get('fetched_at', ''),
            }
            filled_names.append(name)

        if filled_names:
            print(f"アーカイブから議員情報を補完: {len(filled_names)}名")
        return filled_names

    def ret_ids(self, session=None):
        """各会期での法案をリスト化する"""
        if session is None:
            session = self.CVL_session['name']
        request_bills = polite_requester.get(self.CVL_session['url'])
        soup_bills = BeautifulSoup(request_bills.content.decode("utf-8", "ignore"), "html.parser")

        # .pdf を除外
        all_bills = soup_bills.find_all(href=re.compile("{}".format(self.CVL_session['number'])))
        bills = [b for b in all_bills if not b.attrs.get('href', '').endswith('.pdf')]

        if not bills:
            self.CVL_bills = {}
            return

        # 日付取得：th.touhyo_date 形式 と td[rowspan+nowrap] 形式の両方に対応
        dates_th = soup_bills.find_all('th', class_='touhyo_date')
        if dates_th:
            datelist = [date.get_text() for date in dates_th for i in range(int(date['rowspan']))]
        else:
            dates_td = soup_bills.find_all('td', attrs={'rowspan': True, 'nowrap': True})
            datelist = []
            for td in dates_td:
                text = td.get_text(strip=True)
                count = int(td.get('rowspan', 1))
                datelist.extend([text] * count)

        self.CVL_bills = {
            bill.attrs['href'].split('.')[0]: {
                'name': bill.get_text().replace('\u3000', ' '),
                'date': datelist[i] if i < len(datelist) else '',
                'url': "{}{}/{}".format(self.CVL_commonurl, self.CVL_session['number'], bill.attrs['href'])
            }
            for i, bill in enumerate(bills)
        }

    def _wareki_sort_key(self, wareki_str):
        """
        和暦の日付文字列を時系列ソート用のキー(タプル)に変換する。
        変換できない場合は文字列をそのまま返す（並び順は崩れるが処理は継続する）。
        """
        wareki_map = {'令和': 2018, '平成': 1988, '昭和': 1925}
        for era, base in wareki_map.items():
            if era in wareki_str:
                m = re.search(r'(\d+)年(\d+)月(\d+)日', wareki_str)
                if m:
                    return (base + int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return (0, 0, 0)

    def seed_sect_history(self, seed_sects):
        """
        差分取得のため、前回実行時点での「最新の会派表記」を
        _sect_history の起点として注入する。

        個々の過去法案時点の会派表記そのものは保持していないため、
        「前回までの状態」を1点だけ代表させた近似になる。これにより、
        今回新規取得する法案のみを処理しても、前回状態との比較で
        会派変更を検出できる（既存の履歴文字列との連結は main.py 側で行う）。

        seed_sects: {議員名: 会派} の辞書
        """
        for name, sect in seed_sects.items():
            if sect:
                # 日付を空にすることで _wareki_sort_key() が (0,0,0) を返し、
                # 実際の法案日付より必ず前として扱われる
                self._sect_history.setdefault(name, []).append(('_seed_', '', sect))

    def _finalize_sect_change_history(self):
        """
        ret_votes() で蓄積した _sect_history から、議員ごとに会派表記が
        実際に変化したタイミングだけを抜き出し、CVL_concillors[name]['change'] に
        "日付: from→to, 日付: from→to" 形式の文字列として格納する。
        変化がなければ空文字のままにする。

        _sect_history には（差分取得のシードにより）今回一度も実際の投票データが
        見つからなかった議員も登録されうる。その場合 CVL_concillors にまだ
        エントリが無いので、ここでは何もしない（既存データはこの後 main.py 側の
        fill_missing_concillors_from_archive() が復元する）。
        """
        for name, history in self._sect_history.items():
            if name not in self.CVL_concillors:
                continue

            sorted_history = sorted(history, key=lambda h: self._wareki_sort_key(h[1]))

            changes = []
            prev_sect = None
            for _id, date, sect in sorted_history:
                if prev_sect is not None and sect != prev_sect:
                    changes.append(f"{date}: {prev_sect}→{sect}")
                prev_sect = sect

            self.CVL_concillors[name]['change'] = ", ".join(changes)

            if sorted_history:
                self.CVL_concillors[name]['sect'] = sorted_history[-1][2]

    def bills_dict2list(self):
        """CVL_bills をリスト形式に変換して返す"""
        item_list = list(self.CVL_bills.items())
        item_list = [(item_list[i][0], item_list[i][1]['name'], item_list[i][1]['date'], item_list[i][1]['url'])
                     for i in range(len(item_list))]
        item_list = list(zip(*item_list))
        return item_list

    def ret_votes(self):
        """全法案に対する投票行動の取得を実行する（未取得分のみ）"""
        if not self.CVL_bills:
            print("法案データなし、スキップします")
            return
        id_list = self.bills_dict2list()[0]
        pending_ids = [id for id in id_list if not self.CVL_bills[id].get('vote_type')]
        skipped = len(id_list) - len(pending_ids)
        if skipped:
            print(f"  {skipped}件は取得済みのためスキップ（新規{len(pending_ids)}件のみ取得）")

        total = len(pending_ids)
        for i, id in enumerate(pending_ids):
            self.ret_votes_id(id)
            if (i + 1) % 10 == 0:
                print(f"進捗: {i+1}/{total} 件処理済み")
        if total:
            print(f"完了: 新規{total}件処理済み")
        self._finalize_sect_change_history()

    def ret_votes_id(self, id):
        """指定した法案IDの投票行動を取得する"""
        request_votes = polite_requester.get(self.CVL_bills[id]['url'])
        if request_votes.status_code != 200:
            # エラーページを「起立採決」と誤認して記録すると、二度と取り直されなくなる。
            # vote_type を付けずに戻り、次回の実行で再取得させる。
            print(f"[RETRY] {id} : 取得失敗（status={request_votes.status_code}）→ 次回再取得")
            return None
        soup_votes = BeautifulSoup(request_votes.content.decode("utf-8", "ignore"), "html.parser")

        # 起立採決チェック
        li_giin = soup_votes.find_all("li", class_="giin")
        if not li_giin:
            print(f"[SKIP] {id} : 記名投票データなし（起立採決等）")
            self.CVL_bills[id]['vote_type'] = '起立採決'
            return None

        self.CVL_bills[id]['vote_type'] = '記名投票'

        contents = soup_votes.find(id="ContentsBox")
        current_party = ""
        bill_date = self.CVL_bills[id].get('date', '')

        for tag in contents.children:
            if tag.name == "h4" and tag.get("class") == ["party"]:
                party_raw = tag.get_text(strip=True)
                current_party = re.sub(r'[（(]\s*\d+\s*名\s*[）)]', '', party_raw).strip()

            elif tag.name == "dl" and "sanpilist" in tag.get("class", []):
                for li in tag.find_all("li", class_="giin"):
                    name_span = li.find("span", class_="names")
                    if name_span is None:
                        continue
                    name = name_span.get_text().replace('\u3000', '').replace(' ', '').replace('　', '')

                    if name not in self.CVL_concillors:
                        self.CVL_concillors[name] = {
                            'sect': current_party, 'url': '', 'district': '', 'term': '',
                            'change': '', 'role': '',
                            'source': 'missing', 'source_url': '', 'fetched_at': '',
                        }

                    # 仕組みA：その議員が各法案の投票ページでどの会派と表示されていたかを
                    # (法案ID, 日付, 会派) のタプルとして蓄積する。
                    # 会期内の表記変化履歴は ret_votes() 完了後に _finalize_sect_change_history() で確定する。
                    self._sect_history.setdefault(name, []).append((id, bill_date, current_party))

                    if name not in self.CVL_votes:
                        self.CVL_votes[name] = {}

                    if li.find("span", class_="novote"):
                        self.CVL_votes[name][id] = "無効"
                    elif li.find("span", class_="pros") and li.find("span", class_="pros").get_text(strip=True) == "賛成":
                        self.CVL_votes[name][id] = "賛成"
                    elif li.find("span", class_="cons") and li.find("span", class_="cons").get_text(strip=True) == "反対":
                        self.CVL_votes[name][id] = "反対"
                    else:
                        print(f"ERROR: 投票判定不明 {name} {id}")

        return soup_votes

    def build_table(self):
        """
        CVL_bills と CVL_votes から二重リスト形式のテーブルを生成する。
        ここで生成するのは「投票ページから直接わかる情報」（第1層）のみ。
        議員マスター（CVL_concillors）由来のその他項目（選挙区・URL等／第2層）は、
        呼び出し側（main.py）が config/csv_fields.json の指定に従って後から列を追加する想定。

        列構成（INFO_COLS = 4）:
          1: 議員名 / 2: 会派（最新表記） / 3: 会派変更履歴 / 4: 無効票率
        """
        bill_ids = [id for id, v in self.CVL_bills.items() if v.get('vote_type') == '記名投票']
        member_names = list(self.CVL_votes.keys())
        absence = self.calc_absence_rate()

        row1 = ["", "", "", ""] + bill_ids
        row2 = ["", "", "", ""] + [self.CVL_bills[id]['name'] for id in bill_ids]
        row3 = ["", "", "", ""] + [self.CVL_bills[id]['date'] for id in bill_ids]
        row4 = ["議員名", "会派", "会派変更履歴", "無効票率"] + \
               [self.CVL_bills[id]['url'] for id in bill_ids]

        member_rows = []
        for name in member_names:
            info = self.CVL_concillors.get(name, {'sect': '', 'change': ''})
            ab = absence.get(name, {'rate': ''})
            row = [
                name,
                info.get('sect', ''),
                info.get('change', ''),
                f"{ab['rate']*100:.1f}%" if isinstance(ab.get('rate'), float) else '',
            ]
            for id in bill_ids:
                row.append(self.CVL_votes[name].get(id, ""))
            member_rows.append(row)

        return [row1, row2, row3, row4] + member_rows

    def table_to_csv(self, table, filepath="votes.csv"):
        """二重リストをCSVファイルに出力する"""
        import csv
        with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerows(table)
        print(f"CSV出力完了: {filepath}  ({len(table)}行 × {len(table[0])}列)")

    def calc_absence_rate(self):
        """
        議員ごとの欠席率（無効票率）を計算する。
        ※ 公式サイトでは「無効」が欠席・棄権・議長職等のいずれかを区別せずに記録されているため、
          この値は厳密な欠席率ではなく「無効票率」である点に留意。
        戻り値: {議員名: {'total': 総投票数, 'absent': 無効数, 'rate': 無効率}}
        """
        bill_ids = [id for id, v in self.CVL_bills.items() if v.get('vote_type') == '記名投票']
        result = {}
        for name, votes in self.CVL_votes.items():
            participated = {id: v for id, v in votes.items() if id in bill_ids}
            total = len(participated)
            absent = sum(1 for v in participated.values() if v == "無効")
            rate = absent / total if total > 0 else 0
            result[name] = {'total': total, 'absent': absent, 'rate': round(rate, 4)}
        return result

    def search_by_district(self, district):
        """選挙区名で議員を検索する（部分一致）"""
        return {name: info for name, info in self.CVL_concillors.items()
                if district in info.get('district', '')}

    def search_by_sect(self, sect):
        """政党/会派名で議員を検索する（部分一致）"""
        return {name: info for name, info in self.CVL_concillors.items()
                if sect in info.get('sect', '')}

    def export_concillors(self):
        """
        CVL_concillors をそのまま JSON 保存用の辞書として返す。
        （members_XXX.json の保存に使う）
        """
        return self.CVL_concillors