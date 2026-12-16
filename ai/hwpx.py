"""hwpx 공고 읽기(11.18.) — 한글 개방형 문서(hwpx)의 글과 표를 구조대로 읽어 AI ② 공고 구조화에 넘긴다.

2차 교류회 '구조적 한계': 지자체 공고는 양식이 제각각이고 표 안의 표·병합 셀·체크박스 기호가 많아 LLM이 읽기 어렵다.
- hwpx는 압축 파일 안의 XML이라 표의 행·열·병합(colSpan·rowSpan)을 그대로 알 수 있음 → 병합 셀은 차지하는 칸마다 값을 다시 적어
  행마다 완결된 줄로 만듦(LLM이 '어느 칸의 값인지' 헷갈리지 않게)
- 표 안의 표는 그 칸 안에서 '가: 나 / 다: 라'처럼 한 줄로 펼침
- 체크박스 기호(☑ ■ ✔ □ ☐ 등)는 [선택] / [ ] 로 바꿈
- 옛 hwp(바이너리)는 읽지 않음 — 정부도 공공 문서 유통망에서 hwp 첨부를 제한하고 개방형 형식으로 바꾸는 중
"""
from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET

HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
CHECKED = re.compile(r"[☑☒■✔✓▣◉●]")
UNCHECKED = re.compile(r"[□☐◯○]")


def _norm(t: str) -> str:
    t = CHECKED.sub("[선택]", t)
    t = UNCHECKED.sub("[ ]", t)
    return re.sub(r"[ \t ]+", " ", t).strip()


def _own_text(el) -> str:
    """요소 안의 글자 — 안에 든 표(hp:tbl) 아래는 건너뜀(표는 따로 처리)."""
    out = []

    def walk(e):
        if e.tag == HP + "tbl":
            return
        if e.tag == HP + "t" and e.text:
            out.append(e.text)
        for ch in e:
            walk(ch)
            if ch.tail and e.tag == HP + "t":
                out.append(ch.tail)
    walk(el)
    return "".join(out)


def _tables_in(el) -> list:
    """요소 바로 아래(표 안의 표가 아닌) 표들."""
    out = []

    def walk(e):
        for ch in e:
            if ch.tag == HP + "tbl":
                out.append(ch)
            else:
                walk(ch)
    walk(el)
    return out


def _flat(tbl) -> str:
    rows = _grid(tbl)
    return " / ".join(": ".join(c for c in r if c) for r in rows if any(r))


def _cell_text(tc) -> str:
    sub = tc.find(HP + "subList")
    box = sub if sub is not None else tc
    parts = [_own_text(box)] + [_flat(t) for t in _tables_in(box)]   # 표 안의 표 → 한 줄
    return _norm(" ".join(x for x in parts if x.strip()))


def _grid(tbl) -> list[list[str]]:
    """표 → 2차원 칸. 병합 셀은 차지하는 칸마다 같은 값."""
    cells = []
    for r_i, tr in enumerate(tbl.findall(HP + "tr")):
        for tc in tr.findall(HP + "tc"):
            addr, span = tc.find(HP + "cellAddr"), tc.find(HP + "cellSpan")
            row = int(addr.get("rowAddr", r_i)) if addr is not None else r_i
            col = int(addr.get("colAddr", 0)) if addr is not None else None
            rs = int(span.get("rowSpan", 1)) if span is not None else 1
            cs = int(span.get("colSpan", 1)) if span is not None else 1
            cells.append((row, col, rs, cs, _cell_text(tc)))
    if not cells:
        return []
    # 주소가 없는 칸은 줄 안 순서대로
    nxt = {}
    fixed = []
    for row, col, rs, cs, v in cells:
        if col is None:
            col = nxt.get(row, 0)
        nxt[row] = col + cs
        fixed.append((row, col, rs, cs, v))
    nr = max(r + rs for r, _, rs, _, _ in fixed)
    nc = max(c + cs for _, c, _, cs, _ in fixed)
    g = [[""] * nc for _ in range(nr)]
    for row, col, rs, cs, v in fixed:
        for i in range(row, row + rs):
            for j in range(col, col + cs):
                g[i][j] = v
    return g


def _table_lines(tbl) -> list[str]:
    g = _grid(tbl)
    if not g:
        return []
    head = g[0]
    lines = ["[표] " + " | ".join(head)]
    for r in g[1:]:
        if not any(r):
            continue
        # 머리글이 있으면 '머리글: 값'으로 — 표 밖으로 꺼내도 뜻이 남게
        pairs = [f"{h}: {v}" if h and h != v else v for h, v in zip(head, r)]
        lines.append(" | ".join(dict.fromkeys(p for p in pairs if p)))
    return lines


def to_lines(data: bytes) -> list[str]:
    """hwpx 바이트 → 줄 목록(문단 한 줄, 표는 행마다 한 줄). AI ② extract()에 OCR 줄 대신 넣는다."""
    if data[:4] != b"PK\x03\x04":
        raise ValueError("hwpx(압축 XML) 형식이 아니에요 — 옛 hwp는 hwpx나 PDF로 저장해 올려 주세요")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        secs = sorted(n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n))
        if not secs:
            raise ValueError("hwpx 본문(Contents/section*.xml)을 찾지 못했어요")
        lines: list[str] = []
        for name in secs:
            root = ET.fromstring(z.read(name))
            for el in _top_paragraphs(root):
                t = _norm(_own_text(el))
                if t:
                    lines.append(t)
                for tbl in _tables_in(el):
                    lines += _table_lines(tbl)
    return lines


def _top_paragraphs(root):
    """표 칸 안에 있지 않은 문단만 순서대로."""
    inside = set()
    for tc in root.iter(HP + "tc"):
        for p in tc.iter(HP + "p"):
            inside.add(id(p))
    return [p for p in root.iter(HP + "p") if id(p) not in inside]
