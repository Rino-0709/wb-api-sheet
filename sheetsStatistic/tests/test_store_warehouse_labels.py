"""Execute the actual warehouse block without importing or calling external APIs."""
import ast
import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest


@pytest.mark.parametrize('fast', [False, True])
@pytest.mark.parametrize('existing', [[], ['Казань', 'Электросталь', 'Старый склад']])
def test_warehouse_labels_are_aligned_in_fast_and_full_refresh(fast, existing):
    source = ast.parse((Path(__file__).parents[1] / 'services/sheets/master_builder.py').read_text('utf-8'))
    builder = next(node for node in ast.walk(source) if isinstance(node, ast.AsyncFunctionDef)
                   and node.name == '_create_rnp_store_sheet')
    start = next(i for i, node in enumerate(builder.body) if isinstance(node, ast.If)
                 and isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name)
                 and node.test.left.id == 'warehouse_names_override')
    end = next(i for i, node in enumerate(builder.body) if isinstance(node, ast.Assign)
               and isinstance(node.targets[0], ast.Name) and node.targets[0].id == 'date_formulas')
    helpers = [n for n in source.body if isinstance(n, ast.FunctionDef)
               and n.name in {'_normalize_rnp_store_warehouse_name', '_is_rnp_store_excluded_warehouse'}]

    class WarehouseDb:
        async def get_unique_warehouse_names(self, sid):
            return ['Всего находится на складах', 'Казань', 'Электросталь', 'Тула', 'FBS (свой склад)']

        async def get_rows(self, *args, **kwargs):
            return [{'warehouseName': 'Электросталь', 'quantity': 226},
                    {'warehouseName': 'Казань', 'quantity': 4},
                    {'warehouseName': 'Тула', 'quantity': 9}]

    scope = {'Any': Any, 'WarehousesDbService': WarehouseDb, 'warehouse_names_override': None,
             'existing_warehouse_labels': list(existing), 'sid': 'test', 'date_to': date(2026, 10, 5),
             'fast_values_only': fast, 'value_updates': [], 'logger': SimpleNamespace(debug=lambda *_: None)}
    fn = ast.AsyncFunctionDef(name='run', args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[],
        kw_defaults=[], defaults=[]), body=builder.body[start:end] + [ast.Return(value=ast.Name(id='warehouse_names', ctx=ast.Load()))],
        decorator_list=[])
    tree = ast.fix_missing_locations(ast.Module(body=helpers + [fn], type_ignores=[]))
    exec(compile(tree, 'warehouse_labels', 'exec'), scope)
    names = asyncio.run(scope['run']())
    assert names[:3] == ['Электросталь', 'Тула', 'Казань']
    if existing:
        assert names[-1] == 'Старый склад'
    assert len(scope['value_updates']) == 1
    update = scope['value_updates'][0]
    assert update['range'] == "'РНП по кабинету'!A58:A77"
    assert len(update['values']) == 20
    assert [row[0] for row in update['values'] if row[0]] == names
    assert all(row[0] != 'FBS (свой склад)' for row in update['values'])
