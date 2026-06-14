# -*- coding: utf-8 -*-
import gspread
import json
from oauth2client.service_account import ServiceAccountCredentials
import re
import datetime


class SpreadSheet:

    def __init__(self, jsonf=None, spread_sheet_key=None):
        if jsonf is None:
            jsonf = "drive/MyDrive/Colab Notebooks/newscheck-somoud-a7decbc2f8ce.json"
        if spread_sheet_key is None:
            spread_sheet_key = "1WlOEO2VnypypDEi9Wvyz70WtGIGUJOihXxce4wGLh1Y"
        self.wb = self.connect_gspread(jsonf, spread_sheet_key)
        self.ws = self.wb.sheet1
        self.worksheets = self.wb.worksheets()
        self.n_legend = 5
        self.tags = [[], []]
        JST = datetime.timezone(datetime.timedelta(hours=+9), 'JST')
        now = datetime.datetime.now(JST)
        self.today = now.strftime("%Y/%m/%d")

    def connect_gspread(self, jsonf, key):
        scope = ['https://spreadsheets.google.com/feeds', 'https://www.googleapis.com/auth/drive']
        credentials = ServiceAccountCredentials.from_json_keyfile_name(jsonf, scope)
        gc = gspread.authorize(credentials)
        workbook = gc.open_by_key(key)
        return workbook

    def isSheet(self, name_sheet):
        self.worksheets = self.wb.worksheets()
        for i in self.worksheets:
            if i.title == name_sheet:
                return True
        return False

    def select_sheet(self, name_sheet):
        if self.isSheet(name_sheet):
            self.ws = self.wb.worksheet(name_sheet)

    def make_sheet(self, name_sheet, n_row=500, n_col=500):
        if not self.isSheet(name_sheet):
            self.wb.add_worksheet(title=name_sheet, rows=n_row, cols=n_col)
        self.select_sheet(name_sheet)

    def sort_sheets(self):
        worksheets = self.wb.worksheets()
        tmp_worksheets_title_list = [worksheet.title for worksheet in worksheets]
        worksheets_title_list = sorted(tmp_worksheets_title_list, reverse=True)
        worksheets_obj_list = [worksheet for title in worksheets_title_list for worksheet in worksheets if worksheet.title == title]
        self.wb.reorder_worksheets(worksheets_obj_list)

    def write_spread(self, sentence=None, row=1, column=1, force=False):
        if sentence is None:
            sentence = "test"
        if (force is True) or (self.ws.cell(row, column).value is None):
            self.ws.update_cell(row, column, sentence)
        else:
            print("force = {}, cell.value = {} のため書き込みません".format(force, self.ws.cell(row, column).value))

    def write_line(self, input_list, n_row, start_col):
        n_col = len(input_list)
        cell_list = self.ws.range(n_row, start_col, n_row, start_col + n_col - 1)
        for i, value in enumerate(input_list):
            cell_list[i].value = value
        self.ws.update_cells(cell_list)

    def write_table(self, input_lists, start_row, start_col):
        n_row = len(input_lists)
        n_col = len(input_lists[0])
        cell_list = self.ws.range(start_row, start_col, start_row + n_row - 1, start_col + n_col - 1)
        for i in range(len(input_lists)):
            for j, value in enumerate(input_lists[i]):
                cell_list[i * n_col + j].value = value
        self.ws.update_cells(cell_list)

    def find_key_col(self, row, key):
        tmp_index = 0
        headerlist = self.ws.row_values(row)
        try:
            tmp_index = headerlist.index(key)
            tmp_index += 1
        except ValueError:
            pass
        return tmp_index

    def find_key_row(self, col, key):
        tmp_index = 0
        headerlist = self.ws.col_values(col)
        try:
            tmp_index = headerlist.index(key)
            tmp_index += 1
        except ValueError:
            pass
        return tmp_index

    def find_lowest(self, column, all=False):
        columnlist = self.ws.col_values(column)
        lowest = len(columnlist) + 1
        if all is False:
            return lowest
        isValue = True
        taglist = sum(self.tags, [])
        while isValue is True:
            rowlist = self.ws.row_values(lowest)
            rowlist = [x for x in rowlist if (x not in taglist) and (x != "#REF!") and (x != "")]
            rowlist_str = re.sub(r'\d+', '', "".join(rowlist))
            if len(rowlist_str) == 0:
                isValue = False
            lowest += 1
        return lowest - 1
