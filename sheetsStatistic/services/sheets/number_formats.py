"""Number-only formatting for the verified shortened workbook layouts.

Percent points and fractional percentages deliberately use different formats.
Requests never change values, formulas, validation or visual styling.
"""

COUNT = {"type": "NUMBER", "pattern": "#,##0"}
MONEY = {"type": "NUMBER", "pattern": "#,##0.00"}
CPC = {"type": "NUMBER", "pattern": "#,##0.000"}
DECIMAL = {"type": "NUMBER", "pattern": "0.00"}
PERCENT = {"type": "PERCENT", "pattern": "0.00%"}
PERCENT_POINTS = {"type": "NUMBER", "pattern": '0.00"%"'}
TEXT = {"type": "TEXT", "pattern": "@"}


def _rows(*ranges):
    return {row for start, end in ranges for row in range(start, end + 1)}


SKU_PERCENT = {18, 19, 22, 27, 28, 30, 44, 45, 46, 61, 65, 114, 124}
SKU_MONEY = _rows((9, 11), (14, 14), (21, 21), (23, 23), (32, 37),
                  (57, 58), (67, 67), (98, 100), (102, 104), (106, 108),
                  (110, 110), (112, 112), (115, 123), (125, 126))
SKU_COUNT = _rows((6, 8), (13, 13), (16, 16), (38, 43), (50, 55),
                  (62, 63), (66, 66), (69, 94), (96, 96))
STORE_PERCENT = {12, 14, 28, 29, 30, 32, 34, 48, 55}
STORE_MONEY = _rows((4, 4), (6, 6), (10, 10), (16, 18), (20, 22),
                    (36, 36), (38, 38), (52, 52), (83, 85), (87, 89), (91, 93),
                    (97, 97), (99, 99), (101, 101), (103, 103), (105, 105))
STORE_COUNT = _rows((5, 5), (7, 8), (40, 42), (44, 46), (49, 50),
                    (53, 53), (57, 81))
CLUSTER_PERCENT = _rows((228, 229), (232, 232), (237, 238), (244, 244),
                       (253, 253), (542, 542), (552, 582))
CLUSTER_MONEY = _rows((69, 131), (164, 194), (231, 231), (233, 233),
                     (240, 241), (249, 250), (285, 315), (343, 344),
                     (346, 408), (410, 472), (474, 536), (538, 538),
                     (540, 540), (543, 551), (583, 614))
CLUSTER_COUNT = _rows((6, 68), (133, 163), (196, 226), (242, 243),
                     (246, 247), (254, 284), (316, 338), (340, 342))


def row_formats(title):
    groups = {
        "РНП по SKU": [(SKU_COUNT, COUNT), (SKU_MONEY, MONEY),
                       (SKU_PERCENT, PERCENT), ({47, 48, 49}, CPC),
                       ({25, 59, 95}, DECIMAL)],
        "РНП по кабинету": [(STORE_COUNT, COUNT), (STORE_MONEY, MONEY),
                            (STORE_PERCENT, PERCENT_POINTS), ({24, 25, 26}, CPC)],
        "РНП по склейке": [(CLUSTER_COUNT, COUNT), (CLUSTER_MONEY, MONEY),
                           (CLUSTER_PERCENT, PERCENT_POINTS), ({245}, CPC),
                           ({235}, DECIMAL)],
    }
    result = {}
    for rows, fmt in groups[title]:
        for row in rows:
            if row in result:
                raise ValueError(f"Overlapping metric format at {title}:{row}")
            result[row] = fmt
    return result


def repeat_number_format(sheet_id, first_row, last_row, first_col, last_col, fmt):
    if not (1 <= first_row <= last_row and 1 <= first_col <= last_col):
        raise ValueError("Invalid number-format range")
    return {"repeatCell": {
        "range": {"sheetId": sheet_id, "startRowIndex": first_row - 1,
                  "endRowIndex": last_row, "startColumnIndex": first_col - 1,
                  "endColumnIndex": last_col},
        "cell": {"userEnteredFormat": {"numberFormat": dict(fmt)}},
        "fields": "userEnteredFormat.numberFormat",
    }}


def metric_format_requests(title, sheet_id, last_col):
    first_col = 4 if title == "РНП по кабинету" else 3
    requests = []
    # Coalesce adjacent rows to keep the API payload small.
    runs = []
    for row, fmt in sorted(row_formats(title).items()):
        if runs and runs[-1][1] == row - 1 and runs[-1][2] == fmt:
            runs[-1][1] = row
        else:
            runs.append([row, row, fmt])
    for start, end, fmt in runs:
        requests.append(repeat_number_format(sheet_id, start, end, first_col, last_col, fmt))
    if title == "РНП по кабинету":
        # E is a daily average, not an integer quantity.
        for row in sorted(STORE_COUNT):
            requests.append(repeat_number_format(sheet_id, row, row, 5, 5, DECIMAL))
    else:
        count_rows = SKU_COUNT if title == "РНП по SKU" else CLUSTER_COUNT
        for row in sorted(count_rows):
            requests.append(repeat_number_format(sheet_id, row, row, 4, 4, DECIMAL))
    return requests


def column_format_requests(title, sheet_id, row_count, col_count):
    requests = []

    def add(first_row, first_col, last_col, fmt):
        if row_count >= first_row and first_col <= col_count:
            requests.append(repeat_number_format(
                sheet_id, first_row, row_count, first_col, min(last_col, col_count), fmt))

    if title == "Мои товары":
        for start, end in [(2, 8), (13, 14)]:
            add(4, start, end, TEXT)
        add(4, 9, 12, COUNT)
        add(4, 15, 15, MONEY)
    elif title == "Планирование":
        for start, end in [(3, 7)]:
            add(7, start, end, TEXT)
        for start, end in [(8, 40), (49, 49)]:
            add(7, start, end, COUNT)
        for start, end in [(41, 42), (44, 45), (47, 48), (50, 51)]:
            add(7, start, end, MONEY)
        for start, end in [(43, 43), (52, 53)]:
            add(7, start, end, PERCENT)
    elif title == "План/Факт":
        add(6, 2, 3, TEXT)
        add(6, 4, 5, MONEY)
        for col in [6, 10, 14]:
            add(6, col, col, COUNT)
            add(6, col + 1, col + 1, PERCENT)
            add(6, col + 2, col + 2, MONEY)
            add(6, col + 3, col + 3, PERCENT)
        for col in range(19, col_count + 1, 5):
            add(5, col, col + 1, COUNT)
            add(5, col + 2, col + 3, MONEY)
    elif title == "Внешняя реклама и самовыкупы":
        add(5, 7, 7, MONEY)
        add(5, 13, 13, COUNT)
    else:
        raise ValueError(f"Unsupported sheet: {title}")
    return requests
