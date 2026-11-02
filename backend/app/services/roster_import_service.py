"""Strict XLSX parsing and deterministic, side-effect-free import preflight."""
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook, load_workbook

from app.errors import api_error

HEADERS = {'学号': 'student_no', '姓名': 'real_name', '院系': 'department',
           '班级编码': 'class_code', '班级名称': 'class_name',
           '行政班编码': 'class_code', '行政班名称': 'class_name',
           '专业编码': 'major_code', '入学年份': 'entry_year',
           # Legacy template header kept readable for files downloaded earlier.
           '入学年级': 'entry_year'}
MAX_ROWS = 5000


def spreadsheet(kind, rows=None):
    headers = ['班级编码', '班级名称'] if kind == 'classes' else ['学号', '姓名', '院系', '班级编码']
    if kind == 'class_students':
        headers = headers[:3]
    elif kind == 'password_reset':
        headers = ['学号', '姓名']
    if kind == 'administrative_classes':
        headers = ['专业编码', '入学年份', '行政班编码', '行政班名称']
    elif kind == 'administrative_students':
        headers = ['学号', '姓名', '院系', '行政班编码', '行政班名称', '专业编码', '入学年份']
    elif kind == 'administrative_class_students':
        headers = ['学号', '姓名', '院系']
    if rows is not None:
        headers = ['行号', '状态', '说明', '学号', '姓名', '行政班编码' if kind.startswith('administrative_') else '班级编码']
    wb = Workbook()
    ws = wb.active
    ws.title = '名单' if rows is None else '结果'
    ws.append(headers)
    if rows is None:
        for col in range(1, len(headers) + 1):
            for row in range(2, MAX_ROWS + 2):
                ws.cell(row, col).number_format = '@'
    else:
        for values in rows:
            for col, value in enumerate(values, start=1):
                cell = ws.cell(ws.max_row + 1 if col == 1 else ws.max_row, col)
                cell.value = str(value if value is not None else '')
                cell.data_type = 's'
    ws.freeze_panes = 'A2'
    from openpyxl.utils import get_column_letter
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 24
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def parse_xlsx(content, filename, kind):
    if not filename or not filename.lower().endswith('.xlsx') or len(content) > 5 * 1024 * 1024:
        raise api_error(422, 'INVALID_XLSX', '仅支持不超过 5 MiB 的 .xlsx 文件')
    try:
        from defusedxml.ElementTree import fromstring
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 1000 or sum(e.file_size for e in entries) > 50 * 1024 * 1024:
                raise ValueError('工作簿解压后过大')
            if any('vbaproject' in e.filename.lower() or 'externallinks/' in e.filename.lower() for e in entries):
                raise ValueError('不支持宏或外部链接')
            for entry in entries:
                if entry.filename.endswith('.rels'):
                    if any(node.attrib.get('TargetMode') == 'External' for node in fromstring(archive.read(entry))):
                        raise ValueError('不支持外部链接')
        wb = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            if len(wb.worksheets) != 1:
                raise ValueError('只允许一个工作表')
            ws = wb.worksheets[0]
            ws.reset_dimensions()  # Do not trust producer-supplied worksheet dimensions.
            iterator = ws.iter_rows()
            first = next(iterator, ())
            if len(first) > 20:
                raise ValueError('最多允许 20 列')
            headers = [str(c.value or '').strip() for c in first]
            while headers and not headers[-1]:
                headers.pop()
            allowed = {'学号', '姓名'} if kind == 'password_reset' else set(HEADERS)
            if kind == 'administrative_classes':
                allowed = {'专业编码', '入学年份', '入学年级', '行政班编码', '行政班名称'}
            elif kind == 'administrative_class_students':
                allowed = {'学号', '姓名', '院系'}
            elif kind == 'administrative_students':
                allowed = {'学号', '姓名', '院系', '行政班编码', '行政班名称', '专业编码',
                           '入学年份', '入学年级'}
            if (len(headers) != len(set(headers))
                    or any(h not in allowed for h in headers)
                    or ('入学年份' in headers and '入学年级' in headers)):
                raise ValueError('请使用模板表头，不允许重复列或额外列')
            required = {'学号'} if kind == 'password_reset' else {'班级编码', '班级名称'} if kind == 'classes' else {'学号', '姓名'}
            if kind == 'administrative_classes':
                required = {'专业编码', '行政班编码', '行政班名称'}
                if not ({'入学年份', '入学年级'} & set(headers)):
                    raise ValueError('缺少必填表头')
            if not required.issubset(headers):
                raise ValueError('缺少必填表头')
            output = []
            scanned = 0
            for number, cells in enumerate(iterator, 2):
                scanned += 1
                if scanned > MAX_ROWS:
                    raise ValueError('最多允许 5000 行数据')
                if len(cells) > 20:
                    raise ValueError('最多允许 20 列')
                if not any(c.value is not None for c in cells):
                    continue
                data = {}
                errors = []
                for col, cell in enumerate(cells):
                    if cell.value is None:
                        continue
                    if col >= len(headers):
                        errors.append('存在无表头数据')
                        continue
                    key = HEADERS[headers[col]]
                    if cell.data_type == 'f':
                        errors.append('不允许公式')
                    if key in {'student_no', 'class_code', 'major_code'} and not isinstance(cell.value, str):
                        errors.append(f'{headers[col]}必须为文本，不能恢复已丢失的前导零')
                    value = str(cell.value).strip()
                    if len(value) > (160 if key == 'class_name' else 120 if key in {'real_name', 'department'} else 80):
                        errors.append(f'{headers[col]}超长')
                    data[key] = value
                data['_parse_errors'] = errors
                output.append((number, data))
            if not output:
                raise ValueError('工作簿没有数据')
            return output
        finally:
            wb.close()
    except (BadZipFile, ValueError, KeyError, OSError, TypeError) as exc:
        raise api_error(422, 'INVALID_XLSX', str(exc))
    except Exception:
        # Parser internals and XML paths must not be returned to the client.
        raise api_error(422, 'INVALID_XLSX', '工作簿损坏或包含不支持的 XML 数据')


def preflight(db, kind, scope, inputs, *, locking=False):
    from app.services.administrative_import_service import preflight as administrative_preflight
    return administrative_preflight(db, kind, scope, inputs, locking=locking)
