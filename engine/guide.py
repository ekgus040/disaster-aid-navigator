"""피해 입증 가이드 — 프로필별 '지금 무엇을, 어떻게 남기고, 신고서에 무엇을 체크할지'.

근거: 자연재난 구호 및 복구 비용 부담기준 등에 관한 규정 제9조·제12조, 별지 제1호서식(피해신고서),
별표 1 비고(피해 정의). 법령에 있는 것은 '필수', 실무 요령은 '권장'으로 구분한다.
"""
from __future__ import annotations

import html
import json
from datetime import date
from pathlib import Path

from match import AVAILABLE, NEED_INFO, RECHECK, Profile, match

KB = Path(__file__).resolve().parent.parent / "kb"


def _load() -> dict:
    return json.loads((KB / "proof_guide.json").read_text(encoding="utf-8"))


def guide(profile: Profile, event_id: str, as_of: date, mvp_only: bool = True) -> dict:
    g = _load()
    res = match(profile, event_id, as_of, mvp_only=mvp_only)
    by_id = {r.program_id: r for r in res}

    # 1) 단계 — 피해 신고 기한(D01)을 D-day로
    steps = []
    for s in g["steps"]:
        item = dict(s)
        if s.get("deadline_program") and s["deadline_program"] in by_id:
            r = by_id[s["deadline_program"]]
            item["deadline"], item["d_day"] = r.deadline, r.d_day
            item["deadline_verified"] = r.deadline_verified
            item["deadline_note"] = r.deadline_note
        steps.append(item)

    # 2) 신고서 체크 칸 — 공통 + 매칭된 지원별 (재확인 대상도 미리 체크해 두면 선포 확대 시 원스톱)
    fields = [dict(f, programs=[]) for f in g["form_fields_always"]]
    seen = {}
    for pid, spec in g["form_fields_by_program"].items():
        r = by_id.get(pid)
        if not r:
            continue
        key = spec["field"]
        tag = r.name + (" (선포 확대 시)" if r.status == RECHECK else "")
        if key in seen:
            seen[key]["programs"].append(tag)
            continue
        seen[key] = dict(spec, programs=[tag])
        fields.append(seen[key])

    # 3) 촬영 — 공통 + 피해 유형(별표 1 정의) + 사업장
    pg = g["photo_guide"]
    # 별표 1 정의는 주택 기준 — 화면의 '파손'은 별표의 '소파'(10.31. 점검: 파손이면 촬영 안내가 비고,
    # 사업장에도 '주거생활 공간' 정의가 나오던 문제)
    by_type = None
    if profile.target == "주택":
        key = {"파손": "소파"}.get(profile.damage_type, profile.damage_type)
        if pg.get(key):
            by_type = dict(pg[key], label=profile.damage_type if key == profile.damage_type else f"{profile.damage_type}(별표 1의 {key})")
    photos = {"common": pg["common"], "by_type": by_type, "note": pg["_note"]}
    if profile.target == "사업장":
        photos["business"] = pg["사업장"]["shots"]

    # 4) 서류 — 조건별
    docs = []
    for d in g["documents"]:
        w = d["when"]
        ok = (w == "always" or w == "no_info_sharing_consent"
              or (w.startswith("target:") and profile.target == w.split(":", 1)[1])
              or (w.startswith("program:") and any(p in by_id for p in w.split(":", 1)[1].split("|")))
              or (w.startswith("extra:") and profile.extra.get(w.split(":", 1)[1]) is True))
        if ok:
            docs.append(d)

    return {"steps": steps, "form_fields": fields, "photos": photos, "documents": docs,
            "sources": g["sources"], "as_of": as_of.isoformat(),
            "profile": {"sigungu_code": profile.sigungu_code, "emd": profile.emd,
                        "target": profile.target, "damage_type": profile.damage_type}}


def render_html(g: dict, title: str) -> str:
    e = html.escape
    lvl = {"필수": "#2F4FA8", "권장": "#6B7280", "안내": "#6B7280", "조건부": "#6B7280"}
    out = [f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)}</title>
<style>body{{font-family:-apple-system,'Malgun Gothic','Apple SD Gothic Neo',sans-serif;max-width:640px;margin:0 auto;padding:16px;color:#1C1E22;background:#F6F6F3;line-height:1.55}}
h1{{font-size:22px;margin:4px 0 2px}}h2{{font-size:17px;margin:22px 0 8px;border-bottom:2px solid #1C1E22;padding-bottom:4px}}
.meta{{color:#6B7280;font-size:13px}}.card{{background:#fff;border:1px solid #DCDCD6;border-radius:10px;padding:12px 14px;margin:8px 0}}
.tag{{display:inline-block;font-size:12px;font-weight:700;color:#fff;border-radius:4px;padding:1px 6px;margin-right:6px}}
.dday{{color:#2F4FA8;font-weight:700}}.small{{font-size:13px;color:#4B5563}}ul{{margin:4px 0 0;padding-left:18px}}</style></head><body>
<h1>{e(title)}</h1><div class="meta">기준일 {e(g['as_of'])} · 근거: 자연재난 구호 및 복구 비용 부담기준 등에 관한 규정, 피해신고서 서식</div>
<h2>1. 지금 해야 할 순서</h2>"""]
    for i, s in enumerate(g["steps"], 1):
        dd = ""
        if s.get("deadline"):
            dd = f' <span class="dday">기한 {e(s["deadline"])} ({"D-" + str(s["d_day"]) if s["d_day"] >= 0 else "기한 경과 — 행정복지센터에 연장 여부 문의"})</span>'
        out.append(f'<div class="card"><span class="tag" style="background:{lvl.get(s["level"], "#6B7280")}">{e(s["level"])}</span>'
                   f'<b>{i}. {e(s["title"])}</b>{dd}<div class="small">{e(s["detail"])}</div></div>')
    out.append("<h2>2. 신고서에 꼭 적을 칸</h2>")
    for f in g["form_fields"]:
        why = f'<div class="small">{e(f["why"])}</div>' if f.get("why") else ""
        prog = f'<div class="small">관련 지원: {e(", ".join(f["programs"]))}</div>' if f.get("programs") else ""
        out.append(f'<div class="card"><b>{e(f["field"])}</b><div>{e(f["how"])}</div>{why}{prog}</div>')
    p = g["photos"]
    out.append(f'<h2>3. 권장 촬영 방법</h2><div class="small">{e(p["note"])}</div><div class="card"><span class="tag" style="background:{lvl["권장"]}">권장</span><b>공통</b><ul>'
               + "".join(f"<li>{e(x)}</li>" for x in p["common"]) + "</ul></div>")
    if p.get("by_type"):
        t = p["by_type"]
        out.append(f'<div class="card"><span class="tag" style="background:{lvl["권장"]}">권장</span><b>{e(t.get("label") or g["profile"]["damage_type"])} — 피해 정의와 촬영 방법</b><div class="small">{e(t["definition"])}</div><ul>'
                   + "".join(f"<li>{e(x)}</li>" for x in t["shots"]) + "</ul></div>")
    if p.get("business"):
        out.append(f'<div class="card"><span class="tag" style="background:{lvl["권장"]}">권장</span><b>사업장</b><ul>' + "".join(f"<li>{e(x)}</li>" for x in p["business"]) + "</ul></div>")
    out.append("<h2>4. 준비 서류</h2>")
    for d in g["documents"]:
        out.append(f'<div class="card"><span class="tag" style="background:{lvl.get(d["level"], "#6B7280")}">{e(d["level"])}</span>{e(d["doc"])}'
                   + (f'<div class="small">{e(d["note"])}</div>' if d.get("note") else "") + "</div>")
    out.append('<p class="small">이 안내는 신고 준비를 돕는 자료이며 지원 대상 여부는 담당 공무원의 피해사실 확인으로 확정됩니다.</p></body></html>')
    return "\n".join(out)


if __name__ == "__main__":
    import sys
    out = Path(__file__).resolve().parent.parent / "demo"
    out.mkdir(exist_ok=True)
    cases = [
        ("피해 입증 가이드 — 통영 광도면 주택 침수", Profile("48220", "광도면", "주택", "침수", {"is_resident": True}), "2026-08-22", "guide_tongyeong_gwangdo.html"),
        ("피해 입증 가이드 — 거제 고현동 사업장 침수", Profile("48310", "고현동", "사업장", "침수", {"is_business": True}), "2026-08-22", "guide_geoje_business.html"),
    ]
    for title, prof, d, fn in cases:
        g = guide(prof, "EV-2026-08-GN-RAIN", date.fromisoformat(d))
        (out / fn).write_text(render_html(g, title), encoding="utf-8")
        s2 = next(s for s in g["steps"] if s["id"] == "S2")
        print(f"{fn}: 신고기한 {s2.get('deadline')} D-{s2.get('d_day')}, 체크 칸 {len(g['form_fields'])}개, 서류 {len(g['documents'])}건")
