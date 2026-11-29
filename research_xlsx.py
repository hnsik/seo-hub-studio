"""Import ordinary Excel workbooks into the same validated GEO dataset as CSV."""
from datetime import date, datetime
from io import BytesIO
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from research import FIELDS, LIMIT, MAX_ROWS, REQUIRED, validate_row


def read_excel(payload):
    try:
        from defusedxml.common import DefusedXmlException
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as exc:
        raise ValueError('Для импорта Excel установите зависимости из requirements-code.txt.') from exc
    stream = BytesIO(payload)
    try:
        with ZipFile(stream) as files:
            entries = files.infolist()
            if (len(payload) > LIMIT or len(entries) > 256 or sum(item.file_size for item in entries) > 16 * 1024**2
                    or any(item.flag_bits & 1 for item in entries)):
                raise ValueError('Книга Excel превышает лимит или зашифрована.')
        stream.seek(0)
        book = load_workbook(stream, read_only=True, data_only=False, keep_links=False)
        try:
            if not book.worksheets:
                raise ValueError('В книге нет листов с данными.')
            sheet = book['Наблюдения'] if 'Наблюдения' in book.sheetnames else book.worksheets[0]
            if sheet not in book.worksheets:
                raise ValueError('Лист «Наблюдения» должен содержать таблицу.')
            # Read physical rows even if the producer wrote an incorrect sheet dimension.
            sheet.reset_dimensions()
            records = sheet.iter_rows()
            first = next(records, ())
            fields = [str(cell.value or '').strip().lower() for cell in first]
            while fields and not fields[-1]:
                fields.pop()
            if not fields or len(fields) > 80 or len(set(fields)) != len(fields) or not set(REQUIRED) <= set(fields):
                raise ValueError('Обязательные колонки Excel: ' + ', '.join(REQUIRED) + '.')
            rows = []
            for index, cells in enumerate(records, 2):
                if index > MAX_ROWS + 1:
                    raise ValueError(f'В таблице допускается до {MAX_ROWS} строк данных.')
                if not any(cell.value is not None for cell in cells):
                    continue
                if any(cell.value is not None for cell in cells[len(fields):]):
                    raise ValueError(f'Строка {index}: значения выходят за пределы заголовков.')
                raw = {}
                for field, cell in zip(fields, cells):
                    if field not in FIELDS or cell.value is None:
                        continue
                    if cell.data_type in {'f', 'e'}:
                        raise ValueError(f'Строка {index}, {field}: сохраните значение ячейки без формулы или ошибки.')
                    value = cell.value
                    if isinstance(value, datetime):
                        value = value.date()
                    raw[field] = value.isoformat() if isinstance(value, date) else str(value)
                try:
                    rows.append(validate_row(raw))
                except ValueError as exc:
                    raise ValueError(f'Строка {index}: {exc}') from exc
            if not rows:
                raise ValueError('Excel не содержит ни одной строки данных.')
            return rows
        finally:
            book.close()
    except (BadZipFile, InvalidFileException, DefusedXmlException, ParseError, KeyError, IndexError,
            OSError, EOFError, TypeError, NotImplementedError, OverflowError) as exc:
        raise ValueError('Не удалось прочитать книгу XLSX. Проверьте формат файла.') from exc
