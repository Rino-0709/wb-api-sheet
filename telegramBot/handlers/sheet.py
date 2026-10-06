"""Cabinet selection and cabinet-scoped key replacement."""
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup

from handlers.key_input import KeyInputStates, wb_key_prompt_text
from keyboards.inline import main_menu_kb, sheet_kb
from keyboards.reply import cancel_kb
from services.backend_service import BackendService
from utils import safe_edit_callback_text

router = Router(name="sheet")
_backend = BackendService()


async def _show_cabinets(target: Message, owner_id: int, state: FSMContext, page: int = 0, *, call: CallbackQuery | None = None):
    async def render(text: str, reply_markup: InlineKeyboardMarkup):
        if call is not None:
            await safe_edit_callback_text(call, text, reply_markup=reply_markup)
        else:
            await target.answer(text, reply_markup=reply_markup)

    await state.clear()
    cabinets = await _backend.list_cabinets(owner_id)
    if cabinets is None:
        await render("Сервер временно недоступен. Попробуйте позже.", reply_markup=main_menu_kb())
        return
    page = max(0, min(page, max(0, (len(cabinets) - 1) // 20)))
    rows = [
        [InlineKeyboardButton(text=c["cabinet_name"] or str(c["cabinet_id"]), callback_data=f"cabinet:{c['cabinet_id']}")]
        for c in cabinets[page * 20:(page + 1) * 20]
    ]
    navigation = []
    if page:
        navigation.append(InlineKeyboardButton(text="Предыдущие", callback_data=f"cabinet_page:{page - 1}"))
    if (page + 1) * 20 < len(cabinets):
        navigation.append(InlineKeyboardButton(text="Следующие", callback_data=f"cabinet_page:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows += [[InlineKeyboardButton(text="Добавить кабинет", callback_data="add_cabinet")],
             [InlineKeyboardButton(text="Главное меню", callback_data="back_to_main")]]
    await render(
        "Выберите кабинет:" if cabinets else "Кабинетов пока нет. Добавьте первый кабинет.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(Command("my_sheet", "change_key"))
async def cmd_my_sheet(message: Message, state: FSMContext):
    await _show_cabinets(message, message.from_user.id, state)


@router.callback_query(F.data.in_({"my_sheet", "change_wb_key"}))
async def cb_my_sheet(call: CallbackQuery, state: FSMContext):
    await _show_cabinets(call.message, call.from_user.id, state, call=call)


@router.callback_query(F.data.startswith("cabinet_page:"))
async def cb_cabinet_page(call: CallbackQuery, state: FSMContext):
    try:
        page = int(call.data.split(":")[1])
    except (ValueError, IndexError):
        await call.answer()
        return
    await _show_cabinets(call.message, call.from_user.id, state, page, call=call)


@router.callback_query(F.data == "add_cabinet")
async def cb_add_cabinet(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.clear()
    await state.set_state(KeyInputStates.waiting_for_name)
    await call.message.answer("Введите название кабинета (до 100 символов). Так будет называться его таблица.", reply_markup=cancel_kb())


@router.callback_query(F.data.startswith("cabinet:"))
async def cb_cabinet(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.clear()
    try:
        cabinet_id = int(call.data.split(":")[1])
    except (ValueError, IndexError):
        return
    result = await _backend.get_sheet_status(call.from_user.id, cabinet_id)
    if not result.success:
        await call.message.answer("Не удалось открыть кабинет. Обновите список кабинетов.", reply_markup=main_menu_kb())
        return
    name = escape(result.cabinet_name or str(cabinet_id))
    note = "\nКлюч требует замены. Обновления временно остановлены." if result.needs_key_refresh else ""
    if result.share_ready and result.sheet_url:
        await call.message.answer(f"<b>{name}</b>{note}", reply_markup=sheet_kb(result.sheet_url, cabinet_id=cabinet_id), parse_mode="HTML")
    else:
        rows = [
            [InlineKeyboardButton(text="Ежедневная сводка", callback_data=f"digest_settings:{cabinet_id}")],
            [InlineKeyboardButton(text="Сменить API-ключ", callback_data=f"cabinet_key:{cabinet_id}")],
            [InlineKeyboardButton(text="Мои кабинеты", callback_data="my_sheet")],
        ]
        await call.message.answer(
            f"<b>{name}</b>\nГотовим таблицу: загружаем историю за 90 дней и заполняем отчёты. Ссылку пришлём по готовности.{note}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML",
        )


@router.callback_query(F.data.startswith("cabinet_key:"))
async def cb_cabinet_key(call: CallbackQuery, state: FSMContext):
    await call.answer()
    try:
        cabinet_id = int(call.data.split(":")[1])
    except (ValueError, IndexError):
        return
    result = await _backend.get_sheet_status(call.from_user.id, cabinet_id)
    if not result.success:
        await call.message.answer("Кабинет недоступен. Обновите список.", reply_markup=main_menu_kb())
        return
    await state.clear()
    await state.update_data(cabinet_id=cabinet_id, cabinet_name=result.cabinet_name)
    await state.set_state(KeyInputStates.waiting_for_key)
    await call.message.answer(
        f"<b>{escape(result.cabinet_name or '')}</b>\n\n" + wb_key_prompt_text(replacing=True),
        reply_markup=cancel_kb(), parse_mode="HTML",
    )
