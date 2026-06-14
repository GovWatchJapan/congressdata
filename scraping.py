# -*- coding: utf-8 -*-
import requests
from bs4 import BeautifulSoup
import re
import datetime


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

        self.CVL_session = {'number': 0, 'name': '', 'url': '', 'url_concillors': ''}
        self.CVL_bills = {}
        self.CVL_votes = {}
        self.CVL_concillors = {}

    def input_CVL_session(self, session):
        """会期番号を指定する"""
        self.CVL_session['number'] = session

    def ret_CVL(self, session=None):
        """指定された会期情報で全プロセスを実行する"""
        if session is None:
            session = self.CVL_session['number']
        CVL_IP = requests.get(self.CVL_commonurl + self.index)
        soup_CVL_IP = BeautifulSoup(CVL_IP.content.decode("utf-8", "ignore"), "html.parser")
        end = "{}/{}".format(self.CVL_session['number'], self.index_session)
        session = soup_CVL_IP.find(href=re.compile('/' + end))
        if session is None:
            print("その会期は存在しません")
            return
        else:
            self.CVL_session['name'] = session.text
            self.CVL_session['url'] = "{}{}".format(self.CVL_commonurl, end)
            self.CVL_session['url_concillors'] = "{}{}/{}".format(
                self.CVL_concillorsurl, self.CVL_session['number'], self.index_concillors)

        self.ret_ids()
        self.ret_votes()
        self.ret_concillors()

    def ret_concillors(self):
        """議員一覧ページから議員情報（URL・選挙区・任期）を取得する"""
        request_page = requests.get(self.CVL_session['url_concillors'])
        soup = BeautifulSoup(request_page.content.decode("utf-8", "ignore"), "html.parser")

        tables = soup.find_all("table", class_="list")
        if len(tables) < 2:
            print("議員一覧テーブルが見つかりません")
            return

        giin_table = tables[1]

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
            profile_url = self.CVL_rooturl + "/japanese/joho1/kousei/giin/" + href.lstrip("../")

            sect     = tds[2].get_text(strip=True)  # 会派
            district = tds[3].get_text(strip=True)  # 選挙区
            term     = tds[4].get_text(strip=True) if len(tds) > 4 else ""  # 任期満了

            if name in self.CVL_concillors:
                self.CVL_concillors[name]['url']      = profile_url
                self.CVL_concillors[name]['district'] = district
                self.CVL_concillors[name]['term']     = term
            else:
                self.CVL_concillors[name] = {
                    'sect':     sect,
                    'url':      profile_url,
                    'district': district,
                    'term':     term,
                    'change':   False
                }

        print(f"議員情報取得完了: {len(self.CVL_concillors)}名")

    def ret_ids(self, session=None):
        """各会期での法案をリスト化する"""
        if session is None:
            session = self.CVL_session['name']
        request_bills = requests.get(self.CVL_session['url'])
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

    def bills_dict2list(self):
        """CVL_bills をリスト形式に変換して返す"""
        item_list = list(self.CVL_bills.items())
        item_list = [(item_list[i][0], item_list[i][1]['name'], item_list[i][1]['date'], item_list[i][1]['url'])
                     for i in range(len(item_list))]
        item_list = list(zip(*item_list))
        return item_list

    def ret_votes(self):
        """全法案に対する投票行動の取得を実行する"""
        if not self.CVL_bills:
            print("法案データなし、スキップします")
            return
        id_list = self.bills_dict2list()[0]
        total = len(id_list)
        for i, id in enumerate(id_list):
            self.ret_votes_id(id)
            if (i + 1) % 10 == 0:
                print(f"進捗: {i+1}/{total} 件処理済み")
        print(f"完了: 全{total}件処理済み")

    def ret_votes_id(self, id):
        """指定した法案IDの投票行動を取得する"""
        request_votes = requests.get(self.CVL_bills[id]['url'])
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
                        self.CVL_concillors[name] = {'sect': current_party, 'url': '', 'change': False}
                    else:
                        if self.CVL_concillors[name]['sect'] != current_party:
                            self.CVL_concillors[name]['change'] = True

                    if name not in self.CVL_votes:
                        self.CVL_votes[name] = {}

                    if li.find("span", class_="novote"):
                        self.CVL_votes[name][id] = "投票なし"
                    elif li.find("span", class_="pros") and li.find("span", class_="pros").get_text(strip=True) == "賛成":
                        self.CVL_votes[name][id] = "賛成"
                    elif li.find("span", class_="cons") and li.find("span", class_="cons").get_text(strip=True) == "反対":
                        self.CVL_votes[name][id] = "反対"
                    else:
                        print(f"ERROR: 投票判定不明 {name} {id}")

        return soup_votes

    def build_table(self):
        """CVL_bills と CVL_votes から二重リスト形式のテーブルを生成する"""
        bill_ids = [id for id, v in self.CVL_bills.items() if v.get('vote_type') == '記名投票']
        member_names = list(self.CVL_votes.keys())
        absence = self.calc_absence_rate()

        row1 = ["", "", "", "", "", "", ""] + bill_ids
        row2 = ["", "", "", "", "", "", ""] + [self.CVL_bills[id]['name'] for id in bill_ids]
        row3 = ["", "", "", "", "", "", ""] + [self.CVL_bills[id]['date'] for id in bill_ids]
        row4 = ["議員名", "政党/会派", "選挙区", "任期満了", "情報URL", "会派変更", "欠席率"] + \
               [self.CVL_bills[id]['url'] for id in bill_ids]

        member_rows = []
        for name in member_names:
            info = self.CVL_concillors.get(name, {'sect': '', 'url': '', 'district': '', 'term': '', 'change': False})
            ab = absence.get(name, {'rate': ''})
            row = [
                name,
                info.get('sect', ''),
                info.get('district', ''),
                info.get('term', ''),
                info.get('url', ''),
                str(info.get('change', False)),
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
        議員ごとの欠席率（投票なし率）を計算する
        戻り値: {議員名: {'total': 総投票数, 'absent': 投票なし数, 'rate': 欠席率}}
        """
        bill_ids = [id for id, v in self.CVL_bills.items() if v.get('vote_type') == '記名投票']
        result = {}
        for name, votes in self.CVL_votes.items():
            participated = {id: v for id, v in votes.items() if id in bill_ids}
            total = len(participated)
            absent = sum(1 for v in participated.values() if v == "投票なし")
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
