import asyncio
import csv
import io
import unittest
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from handlers.clients import account_rows_query, cmd_clients, cmd_cabinets, cmd_export_clients
from database.models import ClientStatus


class Result:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value

    def all(self):
        return self.value


class ClientsTests(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=1, telegram_id=123, username='owner',
                                    first_name='A < B', last_name=None, is_blocked=False,
                                    created_at=datetime(2026, 9, 12))

    def invoke(self, handler, results):
        session = SimpleNamespace(execute=AsyncMock(side_effect=[Result(r) for r in results]))

        @asynccontextmanager
        async def connection():
            yield session

        message = SimpleNamespace(answer=AsyncMock(), answer_document=AsyncMock())
        with patch('handlers.clients.get_session', connection):
            asyncio.run(handler(message))
        return message

    def test_one_account_two_cabinets_not_three_clients(self):
        message = self.invoke(cmd_clients, [1, 1, 2, [(self.user, 2)]])
        output = message.answer.call_args.args[0]
        self.assertIn('Всего аккаунтов: <b>1</b>', output)
        self.assertIn('Кабинетов: <b>2</b>', output)
        self.assertEqual(output.count('•'), 1)
        self.assertIn('A &lt; B', output)
        self.assertNotIn('без таблицы', output)

    def test_account_without_cabinets(self):
        message = self.invoke(cmd_clients, [1, 1, 0, [(self.user, 0)]])
        self.assertIn('кабинетов: 0', message.answer.call_args.args[0])

    def test_cabinets_show_owner_and_preserve_status(self):
        cabinet = SimpleNamespace(id=5, client_id=7, cabinet_name='Shop', telegram_id=123, spreadsheet_id='sheet')
        message = self.invoke(cmd_cabinets, [1, 1, [(cabinet, self.user, ClientStatus.BACKFILLING)]])
        output = message.answer.call_args.args[0]
        self.assertIn('[backfilling]', output)
        self.assertIn('Владелец: A &lt; B', output)
        self.assertIn('sheet', output)

    def test_export_is_one_row_per_account(self):
        message = self.invoke(cmd_export_clients, [[(self.user, 2)]])
        data = message.answer_document.call_args.args[0].data.decode('utf-8-sig')
        rows = list(csv.DictReader(io.StringIO(data), delimiter=';'))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['telegram_id'], '123')
        self.assertEqual(rows[0]['cabinet_count'], '2')

    def test_query_uses_owner_relation_without_fetching_keys(self):
        sql = str(account_rows_query())
        self.assertIn('user_sheets.telegram_id = users.telegram_id', sql)
        self.assertNotIn('wb_api_key_encrypted', sql)
        self.assertNotIn('client_account', sql)


if __name__ == '__main__':
    unittest.main()
