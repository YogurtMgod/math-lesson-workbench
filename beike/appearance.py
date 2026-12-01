"""Small, validated UI preferences stored in the existing local settings table."""
import re
from .store import get_setting, set_setting

BACKGROUNDS = ('#f7f8f6', '#f7f9fc', '#fcf8f1', '#faf7fc', '#ffffff')
WIDTH_LIMITS = {'navigation': (164, 280), 'chapters': (160, 360), 'lesson': (250, 480)}
FONT_SCALES = (100, 110, 120, 130, 140)
CHAPTER_SIZES = (14, 16, 18, 20, 22)


def validate_preferences(value):
    if not isinstance(value, dict):
        raise ValueError('界面设置格式不正确')
    accent = value.get('accent', '#285347')
    background = value.get('background', BACKGROUNDS[0])
    widths = value.get('widths', {})
    font_scale = value.get('font_scale', 100)
    chapter_font_size = value.get('chapter_font_size', 16)
    if type(font_scale) is not int or font_scale not in FONT_SCALES:
        raise ValueError('请选择提供的整体字号')
    if type(chapter_font_size) is not int or chapter_font_size not in CHAPTER_SIZES:
        raise ValueError('请选择提供的目录字号')
    if not isinstance(accent, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', accent):
        raise ValueError('请选择有效的主题颜色')
    if background not in BACKGROUNDS:
        raise ValueError('请选择提供的页面底色')
    if not isinstance(widths, dict):
        raise ValueError('分区宽度格式不正确')
    result = {}
    for key, (minimum, maximum) in WIDTH_LIMITS.items():
        width = widths.get(key)
        if width is not None and (type(width) is not int or not minimum <= width <= maximum):
            raise ValueError('分区宽度超出允许范围')
        result[key] = width
    return {'accent': accent.lower(), 'background': background, 'widths': result,
            'font_scale': font_scale, 'chapter_font_size': chapter_font_size}


def preferences():
    return validate_preferences(get_setting('appearance', {}))


def save_preferences(value):
    validated = validate_preferences(value)
    set_setting('appearance', validated)
    return validated
