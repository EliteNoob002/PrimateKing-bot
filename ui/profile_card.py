"""Рендер клубной карточки с данными Discord."""

from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

FONT = Path(__file__).with_name("fonts") / "GolosText.ttf"
BACKGROUND = Path(__file__).with_name("assets") / "club-pass.png"
SIZE = (1008, 608)
BORDER = "#4a4943"
TEXT = "#f2eee3"
MUTED = "#c1bbb0"
ACCENT = "#e6bb76"


@dataclass(frozen=True)
class CardPeer:
    name: str
    duration_ms: int
    avatar: bytes | None


def format_duration(duration_ms: int) -> str:
    minutes = duration_ms // 60_000
    if duration_ms and not minutes:
        return "< 1 мин"
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} мин"
    return f"{hours:,} ч {minutes:02} мин".replace(",", " ")


def _font(size: int, weight: int = 450) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(FONT), size)
    font.set_variation_by_axes([weight])
    return font


def _fit(text: str, font: ImageFont.FreeTypeFont, width: int) -> str:
    text = " ".join(text.split())
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _portrait(image: Image.Image, position: tuple[int, int], size: int, name: str, avatar: bytes | None) -> None:
    tile = Image.new("RGB", (size, size), "#293537")
    if avatar:
        try:
            with Image.open(BytesIO(avatar)) as source:
                tile = ImageOps.fit(source.convert("RGB"), (size, size), Image.Resampling.LANCZOS)
        except (OSError, UnidentifiedImageError):
            avatar = None
    if not avatar:
        ImageDraw.Draw(tile).text((size / 2, size / 2), name[:1].upper() or "?", fill=TEXT, font=_font(size // 2, 550), anchor="mm")
    mask = Image.new("L", tile.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=8 if size >= 100 else 4, fill=255)
    image.paste(tile, position, mask)


@lru_cache(maxsize=1)
def _background() -> Image.Image:
    with Image.open(BACKGROUND) as source:
        return ImageOps.fit(source.convert("RGB"), SIZE, Image.Resampling.LANCZOS)


def render_profile_card(
    name: str,
    title: str | None,
    joined: str | None,
    avatar: bytes | None,
    total_ms: int,
    sent_away: int,
    peers: list[CardPeer],
) -> BytesIO:
    card = _background().copy()
    draw = ImageDraw.Draw(card)
    draw.text((48, 40), "Отлов приматов", font=_font(30, 550), fill=TEXT)
    draw.text((48, 80), "Клубный пропуск", font=_font(24), fill=MUTED)

    _portrait(card, (48, 136), 128, name, avatar)
    name_font = _font(64, 560)
    if name_font.getlength(name) > 492:
        name_font = _font(48, 560)
    draw.text((204, 128), _fit(name, name_font, 492), font=name_font, fill=TEXT)
    if title:
        title_font = _font(28, 550)
        draw.text((208, 208), _fit(title, title_font, 484), font=title_font, fill=ACCENT)
    if joined:
        draw.text((208, 248 if title else 212), f"На сервере с {joined}", font=_font(24), fill=MUTED)

    draw.line((48, 312, 960, 312), fill=BORDER, width=1)
    draw.text((48, 340), "Время в войсе", font=_font(28, 500), fill=TEXT)
    draw.text((48, 380), format_duration(total_ms), font=_font(52, 550), fill=TEXT)
    draw.text((48, 456), "За 30 дней", font=_font(24), fill=MUTED)
    draw.text((48, 524), f"Послали · {sent_away:,} за всё время".replace(",", " "), font=_font(24), fill=MUTED)
    draw.text((428, 340), "С кем чаще всего", font=_font(28, 500), fill=TEXT)

    if not peers:
        draw.text((428, 400), "Пока нет совместных сессий", font=_font(24), fill=MUTED)
    for index, peer in enumerate(peers[:3]):
        y = 396 + index * 60
        _portrait(card, (428, y), 40, peer.name, peer.avatar)
        peer_font = _font(27, 500)
        draw.text((484, y + 4), _fit(peer.name, peer_font, 276), font=peer_font, fill=TEXT)
        draw.text((960, y + 6), format_duration(peer.duration_ms), font=_font(24), fill=MUTED, anchor="ra")

    result = BytesIO()
    card.save(result, format="PNG", optimize=True)
    result.seek(0)
    return result
