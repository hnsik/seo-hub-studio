"""Static markup for formatted text, isolated HTML fragments and editable tables."""
import csv
from html import escape
from html.parser import HTMLParser
from io import StringIO
import re


INLINE = re.compile(r'\*\*([^*\n]+)\*\*|\*([^*\n]+)\*|`([^`\n]+)`')
INLINE_TAGS = ('strong', 'em', 'code')
FRAGMENT_TAGS = frozenset('div section p h3 h4 h5 h6 strong b em i u s code pre kbd small '
                          'mark sub sup blockquote ul ol li dl dt dd table caption thead tbody '
                          'tfoot tr th td details summary br hr'.split())
VOID = {'br', 'hr'}
DISCARD = {'script', 'style', 'template', 'iframe', 'object', 'svg', 'math'}


def table_cell_attributes(tag, attrs):
    if tag not in {'td', 'th'}:
        return ''
    spans = ((name, attrs.get(name) or '') for name in ('colspan', 'rowspan'))
    values = [f' {name}="{value}"' for name, value in spans
              if re.fullmatch(r'[1-9][0-9]{0,2}', value)]
    scope = attrs.get('scope')
    if tag == 'th' and scope in {'col', 'row', 'colgroup', 'rowgroup'}:
        values.append(f' scope="{scope}"')
    return ''.join(values)


def rich_text(value):
    def format_paragraph(text):
        output = []
        start = 0
        for match in INLINE.finditer(text):
            tag = INLINE_TAGS[match.lastindex - 1]
            output.extend((escape(text[start:match.start()]), f'<{tag}>{escape(match[match.lastindex])}</{tag}>'))
            start = match.end()
        output.append(escape(text[start:]))
        return ''.join(output)

    return ''.join(f'<p>{format_paragraph(text.strip())}</p>'
                   for text in re.split(r'\n\s*\n', value) if text.strip())


class StaticFragment(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.output = []
        self.open = []
        self.discard = []

    def handle_starttag(self, tag, attrs):
        if tag in DISCARD:
            self.discard.append(tag)
        elif not self.discard and tag in FRAGMENT_TAGS:
            self.output.append(f'<{tag}{table_cell_attributes(tag, dict(attrs))}>')
            if tag not in VOID:
                self.open.append(tag)

    def handle_endtag(self, tag):
        if self.discard:
            if tag == self.discard[-1]:
                self.discard.pop()
            return
        if tag in self.open:
            while self.open[-1] != tag:
                self.output.append(f'</{self.open.pop()}>')
            self.output.append(f'</{self.open.pop()}>')

    def handle_data(self, data):
        if not self.discard:
            self.output.append(escape(data))

    def fragment(self):
        self.close()
        return ''.join(self.output) + ''.join(f'</{tag}>' for tag in reversed(self.open))


def html_frame(value, title, lang):
    parser = StaticFragment()
    parser.feed(value)
    document = (
        f'<!doctype html><html lang="{escape(lang)}"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; '
        'base-uri \'none\'; form-action \'none\'">'
        '<style>html{color-scheme:dark}body{font:16px/1.55 system-ui,sans-serif;margin:1em;'
        'overflow-wrap:anywhere}pre{white-space:pre-wrap}table{width:100%}'
        'th,td{border:1px solid #888;padding:.4em}</style><body>'
        + parser.fragment() + '</body></html>'
    )
    return (f'<iframe sandbox="" loading="lazy" title="{escape(title or "HTML")}"'
            f' srcdoc="{escape(document)}"></iframe>')


def table_body(rows):
    buffer = StringIO()
    csv.writer(buffer, delimiter='|', lineterminator='\n').writerows(rows)
    return buffer.getvalue().rstrip('\n')


def table_rows(value):
    try:
        rows = [row for row in csv.reader(StringIO(value), delimiter='|', strict=True) if any(row)]
    except csv.Error:
        return []
    if not rows or not 2 <= len(rows[0]) <= 12 or len(rows) > 100:
        return []
    return rows if all(len(row) == len(rows[0]) for row in rows) else []
