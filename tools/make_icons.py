"""앱 아이콘 만들기(11.13.) — 파란 바탕 + 흰 육각형·점(기존 디자인 그대로, 꼭짓점 깨짐 수정).

  python tools/make_icons.py

- icon-192/512.png        : 일반(any) — 모서리 둥근 사각형, 바깥 투명
- icon-maskable-192/512.png: 안드로이드 마스크용 — 꽉 찬 바탕, 그림은 가운데 안전 영역 안
- apple-touch-icon.png(180): 아이폰 홈 화면 — 꽉 찬 바탕(iOS가 모서리를 둥글게 깎음)
- favicon-32.png, favicon.ico(16·32·48): 브라우저 탭
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw

WEB = Path(__file__).resolve().parent.parent / "web"
BLUE, WHITE = (27, 100, 218, 255), (255, 255, 255, 255)
SS = 4   # 4배로 그린 뒤 줄여서 매끄럽게


def draw(size: int, mode: str) -> Image.Image:
    S = size * SS
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if mode == "any":
        d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=BLUE)
        scale = 0.56
    else:   # maskable·apple: 꽉 찬 바탕
        d.rectangle((0, 0, S, S), fill=BLUE)
        scale = 0.50 if mode == "maskable" else 0.54
    cx = cy = S / 2
    r = S * scale / 2                      # 육각형 외접원 반지름
    w = max(SS * 2, int(S * 0.055))        # 선 두께
    hexa = lambda rad: [(cx + rad * math.sin(math.radians(t)), cy - rad * math.cos(math.radians(t))) for t in range(0, 360, 60)]
    # 선을 이어 그리면 꼭짓점이 깨져서(기존 아이콘 위쪽 'V' 홈) — 바깥 육각형을 흰색, 안쪽을 바탕색으로 채워 테두리를 만듦
    c30 = math.cos(math.radians(30))
    d.polygon(hexa(r + w / 2 / c30), fill=WHITE)
    d.polygon(hexa(r - w / 2 / c30), fill=BLUE)
    dot = r * 0.24
    d.ellipse((cx - dot, cy - dot, cx + dot, cy + dot), fill=WHITE)
    return im.resize((size, size), Image.LANCZOS)


def main():
    for s in (192, 512):
        draw(s, "any").save(WEB / f"icon-{s}.png", optimize=True)
        draw(s, "maskable").save(WEB / f"icon-maskable-{s}.png", optimize=True)
    draw(180, "apple").convert("RGB").save(WEB / "apple-touch-icon.png", optimize=True)
    draw(32, "any").save(WEB / "favicon-32.png", optimize=True)
    draw(256, "any").save(WEB / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    print("ok")


if __name__ == "__main__":
    main()
