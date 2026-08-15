"""
本会議の出欠データを、会議録PDFの出席者名簿ページからOCRで抽出するモジュール。
無効票率（賛成でも反対でもない「投票なし」の集計値）だけでは区別できない
「本当の欠席」と「出席していたが投票なし」を判別するためのデータを作る。

現時点では main.py の週次実行フローには組み込まれていない、独立したモジュール。
.github/workflows/test_attendance.yml から手動実行して検証する想定。
"""
import os
import re
import csv
import json
import subprocess
import tempfile

import regex
from pdf2image import convert_from_path

from scraping import polite_requester

DATA_DIR = "data"
ATTENDANCE_PAGES_DIR = os.path.join(DATA_DIR, "attendance_pages")

# NDLOCR-Lite の src ディレクトリの場所。環境変数で上書き可能にしておく
NDLOCR_LITE_SRC = os.environ.get(
    "NDLOCR_LITE_SRC",
    os.path.expanduser("~/github/GovWatchJapan/ndlocr-lite/src"),
)

COVERAGE_THRESHOLD = 0.7  # この割合未満しか一致しなければ、次のページも見に行く
MAX_SCAN_PAGES = 25       # 出席者ページを探す際、PDFの先頭から何ページまで見るか


# ── 和暦変換 ─────────────────────────────────────────
def wareki_to_iso(wareki_str):
    """'令和08年4月24日' のような文字列を '2026-04-24' に変換する（令和のみ対応）"""
    m = re.search(r'令和(\d+)年(\d+)月(\d+)日', wareki_str)
    if not m:
        raise ValueError(f"和暦の解析に失敗しました: {wareki_str!r}")
    year = 2018 + int(m.group(1))
    return f"{year:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


# ── 対象日付の洗い出し ───────────────────────────────
def get_all_vote_dates(session):
    """votes_{session}.csv の投票日行から、ユニークな開催日（ISO形式）の一覧を返す"""
    path = os.path.join(DATA_DIR, f"votes_{session}.csv")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if len(rows) < 3:
        return []
    dates_wareki = [d for d in rows[2][4:] if d.strip()]
    dates_iso = sorted({wareki_to_iso(d) for d in dates_wareki})
    return dates_iso


def load_members_for_session(session):
    """members_{session}.json / _archive.json をマージして {議員名: info} を返す（簡易版）"""
    merged = {}
    for suffix in ("", "_archive"):
        path = os.path.join(DATA_DIR, f"members_{session}{suffix}.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                merged.update(json.load(f))
    return merged


# ── ① 開催日 → 会議録PDFの特定 ───────────────────────
def find_meeting_pdf(session, date_iso, house="参議院", meeting="本会議"):
    """
    会期番号・開催日から、該当する本会議録の issueID・pdfURL・号数を特定する。
    戻り値: {'issueID', 'pdfURL', 'issue'} または None
    """
    params = {
        "nameOfHouse": house,
        "nameOfMeeting": meeting,
        "sessionFrom": session,
        "sessionTo": session,
        "from": date_iso,
        "until": date_iso,
        "maximumRecords": 1,
        "recordPacking": "json",
    }
    resp = polite_requester.get("https://kokkai.ndl.go.jp/api/speech", params=params)
    data = resp.json()

    records = data.get("speechRecord", [])
    if not records:
        print(f"  会議録が見つかりません（session={session}, date={date_iso}）")
        return None

    r = records[0]
    return {"issueID": r["issueID"], "pdfURL": r["pdfURL"], "issue": r["issue"]}


def download_pdf(url, dest_path):
    resp = polite_requester.get(url, headers={"User-Agent": "Mozilla/5.0"})
    with open(dest_path, "wb") as f:
        f.write(resp.content)


# ── ② OCR（NDLOCR-Liteをサブプロセスで呼ぶ） ─────────
def _ocr_image(image_path, output_dir):
    """NDLOCR-Liteで1枚の画像をOCRし、認識結果のテキストを返す"""
    subprocess.run(
        ["python3", "ocr.py", "--sourceimg", image_path,
         "--output", output_dir, "--enable-tcy", "--json-only"],
        cwd=NDLOCR_LITE_SRC, capture_output=True, text=True, check=False,
    )
    stem = os.path.splitext(os.path.basename(image_path))[0]
    json_path = os.path.join(output_dir, f"{stem}.json")
    if not os.path.exists(json_path):
        return ""
    with open(json_path, encoding="utf-8") as f:
        result = json.load(f)
    # NDLOCR-Liteの出力キー構造は実際の結果を見て要調整
    return "".join(line.get("text", "") for line in result.get("contents", []))


# ── ③ 出席者ページの自動特定（ページまたぎ対応） ─────
def locate_and_ocr_attendance(pdf_path, known_member_names, work_dir):
    """
    PDFの先頭から出席者ページを探し、OCRテキストと使用したページ番号を返す。
    「出席者は」等のマーカーが見つかったページを起点とし、
    既知の議員リストに対する一致率が COVERAGE_THRESHOLD 未満なら
    次のページも連結して見る（名簿がページをまたいでいる場合の対応）。

    戻り値: (使用したページ番号のリスト, 結合したOCRテキスト, {ページ番号: 画像パス})
            見つからなければ ([], "", {})
    """
    images = convert_from_path(pdf_path, dpi=350, first_page=1, last_page=MAX_SCAN_PAGES)
    page_image_paths = {}

    for i, img in enumerate(images, start=1):
        page_path = os.path.join(work_dir, f"page_{i}.png")
        img.save(page_path)
        page_image_paths[i] = page_path

        text = _ocr_image(page_path, work_dir)
        if "出席者は" in text or "出席議員" in text:
            pages_used = [i]
            combined_text = text

            status = match_attendance(combined_text, known_member_names)
            coverage = sum(1 for v in status.values() if v != "not_found") / max(len(status), 1)

            if coverage < COVERAGE_THRESHOLD and (i + 1) in page_image_paths_pending(images, i):
                next_path = os.path.join(work_dir, f"page_{i+1}.png")
                images[i].save(next_path)  # images[i] は i+1ページ目（0始まりのため）
                page_image_paths[i + 1] = next_path
                next_text = _ocr_image(next_path, work_dir)
                combined_text += next_text
                pages_used.append(i + 1)
                print(f"  一致率が低いため次ページも結合（{coverage*100:.0f}% → 再判定）")

            return pages_used, combined_text, page_image_paths

    print(f"  {MAX_SCAN_PAGES}ページ以内に出席者ページが見つかりませんでした（要目視確認）")
    return [], "", page_image_paths


def page_image_paths_pending(images, i):
    """i+1ページ目がスキャン範囲内に存在するかの判定用ヘルパー"""
    return range(1, len(images) + 1) if i < len(images) else []


# ── ④ 議員リストとの照合 ─────────────────────────────
def match_attendance(ocr_text, known_member_names):
    """
    OCRテキストと議員名リストを照合する。
    戻り値: {議員名: "exact" | "fuzzy" | "not_found"}
    """
    text_clean = regex.sub(r'[\s　]', '', ocr_text).replace('君', '')

    def max_errors_for(name):
        n = len(name)
        return 1 if n <= 3 else (2 if n <= 5 else 3)

    status = {}
    claimed_spans = []

    for name in known_member_names:
        m = regex.search(regex.escape(name), text_clean)
        if m:
            status[name] = "exact"
            claimed_spans.append((m.start(), m.end()))

    def overlaps_claimed(start, end):
        return any(not (end <= s or start >= e) for s, e in claimed_spans)

    for name in known_member_names:
        if name in status:
            continue
        max_err = max_errors_for(name)
        pattern = f'({regex.escape(name)}){{e<={max_err}}}'
        found = False
        for m in regex.finditer(pattern, text_clean, flags=regex.BESTMATCH):
            if not overlaps_claimed(m.start(), m.end()):
                status[name] = "fuzzy"
                claimed_spans.append((m.start(), m.end()))
                found = True
                break
        if not found:
            status[name] = "not_found"

    return status


# ── ⑤ 保存 ───────────────────────────────────────────
def attendance_json_path(session, date_iso):
    return os.path.join(DATA_DIR, f"attendance_{session}_{date_iso}.json")


def save_attendance(session, date_iso, meeting_info, status, pages_used):
    result = {
        "session": session,
        "date": date_iso,
        "issueID": meeting_info["issueID"],
        "issue": meeting_info["issue"],
        "pdf_source_url": meeting_info["pdfURL"],
        "attendance_pages": pages_used,
        "status": status,
    }
    path = attendance_json_path(session, date_iso)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    matched = sum(1 for v in status.values() if v != "not_found")
    print(f"  保存: {path}（{matched}/{len(status)}名を検出）")


def save_attendance_page_images(session, date_iso, pages_used, page_image_paths):
    """出席者ページの画像だけを data/attendance_pages/ に保存し、PDF本体は残さない"""
    os.makedirs(ATTENDANCE_PAGES_DIR, exist_ok=True)
    for p in pages_used:
        src = page_image_paths.get(p)
        if src is None or not os.path.exists(src):
            continue
        dest = os.path.join(ATTENDANCE_PAGES_DIR, f"{session}_{date_iso}_p{p}.png")
        with open(src, "rb") as fin, open(dest, "wb") as fout:
            fout.write(fin.read())


# ── 全体のオーケストレーション ───────────────────────
def sync_attendance_for_date(session, date_iso):
    if os.path.exists(attendance_json_path(session, date_iso)):
        print(f"[{date_iso}] 既に取得済みのためスキップ")
        return

    members = load_members_for_session(session)
    if not members:
        print(f"[{date_iso}] members_{session}.json が見つからないためスキップ")
        return

    meeting_info = find_meeting_pdf(session, date_iso)
    if meeting_info is None:
        return

    with tempfile.TemporaryDirectory() as work_dir:
        pdf_path = os.path.join(work_dir, "meeting.pdf")
        download_pdf(meeting_info["pdfURL"], pdf_path)

        pages_used, ocr_text, page_image_paths = locate_and_ocr_attendance(
            pdf_path, list(members.keys()), work_dir
        )
        if not pages_used:
            return

        status = match_attendance(ocr_text, list(members.keys()))
        save_attendance_page_images(session, date_iso, pages_used, page_image_paths)
        save_attendance(session, date_iso, meeting_info, status, pages_used)
        # PDF本体は tempfile のスコープを抜けると自動的に削除される


def sync_attendance(session, date_iso=None):
    """指定会期の出欠データを同期する。date_iso指定時はその日のみ、省略時は全開催日"""
    dates = [date_iso] if date_iso else get_all_vote_dates(session)
    print(f"対象日: {dates}")
    for d in dates:
        sync_attendance_for_date(session, d)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="本会議の出欠データを抽出する（実験用）")
    parser.add_argument("--session", required=True, type=int)
    parser.add_argument("--date", default=None, help="YYYY-MM-DD形式。省略時は会期内の全投票日")
    args = parser.parse_args()

    sync_attendance(args.session, args.date)