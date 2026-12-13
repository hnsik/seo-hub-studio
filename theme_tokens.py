"""Validated presentation values for generated themes. Never accept raw CSS."""
import re

PAINT = re.compile('#[0-9a-fA-F]{6}')
SHADOWS = {'none': 'none', 'soft': '0 4px 16px #0003', 'strong': '0 10px 28px #0008'}
EFFECTS = {'none', 'fade', 'slide', 'scale'}


def decoration(raw):
    if (not isinstance(raw, dict) or set(raw) != {'gradient', 'card', 'shadow', 'radius', 'effect'}
            or not all(isinstance(raw[key], str) for key in ('gradient', 'card', 'shadow', 'effect'))
            or not PAINT.fullmatch(raw['gradient']) or not PAINT.fullmatch(raw['card'])
            or raw['shadow'] not in SHADOWS or raw['effect'] not in EFFECTS
            or type(raw['radius']) is not int or not 0 <= raw['radius'] <= 48):
        raise ValueError('Некорректное оформление темы.')
    return dict(raw)


def css(values):
    if not values:
        return ''
    style = decoration(values)
    edges = f'border-radius:{style["radius"]}px;box-shadow:{SHADOWS[style["shadow"]]}'
    result = (f'.hero{{background:linear-gradient(130deg,var(--bg),{style["gradient"]})}}'
              f'.cards article,details,.notice{{background:{style["card"]};{edges}}}'
              f'.cards span{{color:var(--site-text)}}.cta{{background:var(--accent);color:#fff;{edges}}}'
              '.motion .cta:hover{filter:none;text-decoration:underline}')
    if style['effect'] != 'none':
        transform = {'slide': 'translateY(12px)', 'scale': 'scale(.96)', 'fade': 'none'}[style['effect']]
        result += ('@media(prefers-reduced-motion:no-preference){'
                   f'@keyframes studioThemeIn{{from{{opacity:0;transform:{transform}}}}}'
                   '.motion .cards article,.motion .hero h1{animation:studioThemeIn .45s ease-out both}}')
    return result
