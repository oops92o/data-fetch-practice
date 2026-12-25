"""공급계약 공시 원문에서 계약 이름·금액·상대방 등을 뽑아요 (DART document.xml, 표준 라이브러리만).
못 뽑으면 빈 dict 를 돌려줘서, 알림은 제목만이라도 나가게 해요."""

import html
import io
import re
import urllib.parse
import urllib.request
import zipfile

DOC_URL = "https://opendart.fss.or.kr/api/document.xml"
# 코스피는 '체결계약명', 코스닥은 '판매ㆍ공급계약 내용' 칸에 계약 이름이 있어요
FIELDS = [("name", r"체결계약명|판매\s*[ㆍ·]?\s*공급계약\s*내용"), ("amount", r"계약금액\s*(?:총액)?\s*\(원\)"), ("ratio", r"매출액\s*대비\s*\(%\)"),
          ("party", r"계약상대(?:방)?"), ("region", r"판매\s*[ㆍ·]?\s*공급지역"), ("start", r"시작일"), ("end", r"종료일")]


def to_cells(raw):
    """XML/HTML 을 표 칸 단위 글자 목록으로 바꿔요."""
    raw = re.sub(r"(?is)<(style|script).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)</?(td|th|te|tu|tr|p|table|title)\b[^>]*>", "\x01", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return [c for c in (re.sub(r"\s+", " ", x).strip(" \u3000") for x in text.split("\x01")) if c]


def parse(raw):
    cells, out = to_cells(raw), {}
    for key, pat in FIELDS:
        for i, c in enumerate(cells[:-1]):
            if re.fullmatch(r"[-\d.\s]*(?:" + pat + ")", c):
                v = cells[i + 1]
                if v not in ("-", "") and len(v) < 200:
                    out[key] = v        # 정정 공시는 정정 전·후가 같이 나와서, 뒤에 나오는 본문 값을 써요
    return out


def fetch(api_key, rcept_no):
    url = DOC_URL + "?" + urllib.parse.urlencode({"crtfc_key": api_key, "rcept_no": rcept_no})
    try:
        with urllib.request.urlopen(url, timeout=30) as res:
            z = zipfile.ZipFile(io.BytesIO(res.read()))
        data = z.read(max(z.namelist(), key=lambda n: z.getinfo(n).file_size))
        for enc in ("utf-8", "cp949"):
            try:
                return parse(data.decode(enc))
            except UnicodeDecodeError:
                continue
        return parse(data.decode("utf-8", "ignore"))
    except Exception as e:              # 주소에 인증키가 들어 있어 오류 내용은 종류만 적어요
        print("  공시 원문을 못 읽었어요:", rcept_no, type(e).__name__)
        return {}
