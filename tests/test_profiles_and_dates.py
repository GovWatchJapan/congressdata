import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402
import profiles  # noqa: E402

HTML = """<html><head><title>青木　愛（あおき　あい）：参議院</title></head><body>
<h1>青木　愛（あおき　あい）</h1><img src="../photo/g7007006.jpg">
<table><tr><th>選挙種類/選挙区・比例区/当選年/当選回数/任期満了</th></tr>
<tr><td>通常選挙/比例代表選出/平成１９年、２８年、令和４年/当選 ３ 回/令和１０年７月２５日</td></tr></table>
</body></html>"""
URL = "https://www.sangiin.go.jp/japanese/joho1/kousei/giin/profile/7007006.htm"


def test_parse_profile():
    r = profiles.parse_profile(HTML, URL)
    assert r["reading"] == "あおき あい"
    assert r["elected_years"] == "平成19年、28年、令和4年"
    assert r["elected_count"] == 3
    assert r["photo_url"].endswith("/giin/photo/g7007006.jpg")


def test_parse_profile_unknown_layout():
    assert profiles.parse_profile("<html><title>Not Found</title></html>", URL) is None


def test_fetched_at_kept_only_when_unchanged():
    old = {"a": {"sect": "x", "fetched_at": "1"}, "b": {"sect": "x", "fetched_at": "1"}}
    new = {"a": {"sect": "x", "fetched_at": "2"}, "b": {"sect": "y", "fetched_at": "2"}}
    main.keep_fetched_at(old, new)
    assert new["a"]["fetched_at"] == "1"
    assert new["b"]["fetched_at"] == "2"
