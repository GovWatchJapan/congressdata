import json

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bills


def test_sessions_to_update(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    for n, is_open in ((214, False), (221, True), (222, False)):
        head = {"_open": True} if is_open else {}
        (tmp_path / "data" / f"bills_{n}.json").write_text(json.dumps({**head, "bills": {}}))
    assert bills.sessions_to_update(222) == [221, 222]
    assert bills.sessions_to_update(224) == [221, 223, 224]


def test_settled_bills():
    assert bills.is_settled({"promulgated_on": "", "decision": "同意"})
    assert not bills.is_settled({"promulgated_on": "", "decision": "可決"})
