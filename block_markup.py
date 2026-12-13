"""Static markup for formatted text, isolated HTML fragments and editable tables."""
import csv
from html import escape
from html.parser import HTMLParser
from io import StringIO
import re
from xml.etree import ElementTree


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
    tags = FRAGMENT_TAGS
    void = VOID

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.output = []
        self.open = []
        self.discard = []

    def handle_starttag(self, tag, attrs):
        if tag in DISCARD:
            self.discard.append(tag)
        elif not self.discard and tag in self.tags:
            self.output.append(f'<{tag}{self.attributes(tag, dict(attrs))}>')
            if tag not in self.void:
                self.open.append(tag)

    def attributes(self, tag, attrs):
        return table_cell_attributes(tag, attrs)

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


class CodeFragment(StaticFragment):
    tags = FRAGMENT_TAGS | {'button', 'input', 'label', 'output'}
    void = VOID | {'input'}

    def __init__(self):
        super().__init__()
        self.errors = []
        self.warnings = []

    def handle_starttag(self, tag, attrs):
        if not self.discard and tag not in self.tags:
            self.warnings.append(f'Тег <{tag}> исключается из фрагмента.')
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if not self.discard and tag in self.tags - self.void and (not self.open or self.open[-1] != tag):
            self.errors.append(f'Проверьте закрывающий тег </{tag}> в строке {self.getpos()[0]}.')
        super().handle_endtag(tag)

    def attributes(self, tag, attrs):
        result = super().attributes(tag, attrs)
        for key, value in attrs.items():
            if value is None:
                continue
            if key in {'id', 'class', 'title', 'aria-label'} or re.fullmatch(r'data-[a-z0-9_-]{1,64}', key):
                result += f' {key}="{escape(value)}"'
        if tag == 'button':
            result += ' type="button"'
        if tag == 'input':
            kind = attrs.get('type')
            result += f' type="{kind if kind in ("text", "number", "range", "checkbox") else "text"}"'
            for key in ('value', 'min', 'max', 'step', 'placeholder'):
                if attrs.get(key) is not None:
                    result += f' {key}="{escape(attrs[key])}"'
            if 'checked' in attrs:
                result += ' checked'
        if tag in {'label', 'output'} and attrs.get('for'):
            result += f' for="{escape(attrs["for"])}"'
        return result

    def fragment(self):
        result = super().fragment()
        if self.open or self.discard:
            self.errors.append('Закройте теги ' + ', '.join((self.open + self.discard)[:10]) + '.')
        return result


def code_fragment(value):
    parser = CodeFragment()
    parser.feed(value)
    return dict(html=parser.fragment(), errors=parser.errors[:20], warnings=list(dict.fromkeys(parser.warnings))[:20])


def style_tag(css):
    return '<style>' + re.sub(r'</style', lambda _: r'\3c /style', css, flags=re.I) + '</style>'


def html_frame(value, title, lang, css=None):
    parser = CodeFragment() if css is not None else StaticFragment()
    parser.feed(value)
    user_styles = '' if css is None else style_tag(css)
    document = (
        f'<!doctype html><html lang="{escape(lang)}"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; '
        'base-uri \'none\'; form-action \'none\'">'
        '<style>html{color-scheme:dark}body{font:16px/1.55 system-ui,sans-serif;margin:1em;'
        'overflow-wrap:anywhere}pre{white-space:pre-wrap}table{width:100%}'
        'th,td{border:1px solid #888;padding:.4em}</style>' + user_styles + '<body>'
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


def semantic_table(block):
    # The importer already emits a single table with explicit row/cell end
    # tags and escaped plain text. Keep other HTML in the sandboxed frame.
    if block['kind'] != 'custom_html' or 'code' in block:
        return None
    text = block['body'].strip()
    if not text.startswith('<table>') or '<!' in text or '<?' in text:
        return None
    try:
        table = ElementTree.fromstring(text)
    except (ElementTree.ParseError, UnicodeError):
        return None
    if not len(table) or (table.text or '').strip():
        return None
    for row in table:
        if (row.tag != 'tr' or row.attrib or not len(row)
                or (row.text or '').strip() or (row.tail or '').strip()):
            return None
        for cell in row:
            if cell.tag not in ('td', 'th') or len(cell) or (cell.tail or '').strip():
                return None
            allowed = {'colspan', 'rowspan', 'scope'} if cell.tag == 'th' else {'colspan', 'rowspan'}
            if cell.attrib.keys() - allowed:
                return None
    return table


def semantic_markup(table):
    rows = []
    for row in table:
        cells = ''.join(f'<{c.tag}{table_cell_attributes(c.tag, c.attrib)}>{escape(c.text or "")}</{c.tag}>'
                        for c in row)
        rows.append(f'<tr>{cells}</tr>')
    return '<table><tbody>' + ''.join(rows) + '</tbody></table>'
