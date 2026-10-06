"""Cabinet selection and cabinet-scoped key replacement."""
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup

from handlers.key_input import KeyInputStates, wb_key_prompt_text
from keyboards.inline import main_menu_kb, sheet_kb, delete_cabinet_confirmation_kb
from keyboards.reply import cancel_kb
from services.backend_service import BackendService
from utils import safe_edit_callback_text

router = Router(name="sheet")
_backend = BackendService()


class CabinetDeletionStates(StatesGroup):
    confirming = State()
    deleting = State()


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
            [InlineKeyboardButton(text="Удалить этот кабинет", callback_data=f"cabinet_delete:{cabinet_id}")],
            [InlineKeyboardButton(text="Мои кабинеты", callback_data="my_sheet")],
        ]
        await call.message.answer(
            f"<b>{name}</b>\nГотовим таблицу: загружаем историю за 90 дней и заполняем отчёты. Ссылку пришлём по готовности.{note}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML",
        )


@router.callback_query(F.data.startswith("cabinet_delete:"))
async def cb_delete_cabinet(call: CallbackQuery, state: FSMContext):
    await call.answer()
    try:
        cabinet_id = int(call.data.split(":")[1])
    except (ValueError, IndexError):
        return
    await state.clear()
    result = await _backend.get_sheet_status(call.from_user.id, cabinet_id)
    if not result.success:
        await call.message.answer("Кабинет недоступен. Обновите список.", reply_markup=main_menu_kb())
        return
    await state.update_data(delete_cabinet_id=cabinet_id)
    await state.set_state(CabinetDeletionStates.confirming)
    await safe_edit_callback_text(
        call,
        f"<b>Удалить кабинет «{escape(result.cabinet_name or str(cabinet_id))}»?</b>\n\n"
        "Будут безвозвратно удалены его Google Таблица, ключ подключения, загруженные отчёты "
        "и ручные данные. Обновления этого кабинета остановятся.\n\n"
        "Другие кабинеты, профиль и подписка останутся без изменений. "
        "Сначала скачайте таблицу, если нужна копия.",
        reply_markup=delete_cabinet_confirmation_kb(cabinet_id), parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("cabinet_delete_confirm:"))
async def cb_confirm_delete_cabinet(call: CallbackQuery, state: FSMContext):
    try:
        cabinet_id = int(call.data.split(":")[1])
    except (ValueError, IndexError):
        await call.answer()
        return
    data = await state.get_data()
    if (await state.get_state() != CabinetDeletionStates.confirming.state
            or data.get("delete_cabinet_id") != cabinet_id):
        await call.answer("Сначала откройте подтверждение удаления этого кабинета.", show_alert=True)
        return
    await state.set_state(CabinetDeletionStates.deleting)
    await call.answer("Удаляем выбранный кабинет...")
    result = await _backend.delete_cabinet(call.from_user.id, cabinet_id)
    if not result.success or not result.deleted:
        await state.set_state(CabinetDeletionStates.confirming)
        await safe_edit_callback_text(
            call,
            "Удаление не подтверждено. Обновления выбранного кабинета уже могли остановиться. "
            "Проверьте список кабинетов; если он остался, повторите удаление или обратитесь в поддержку.",
            reply_markup=delete_cabinet_confirmation_kb(cabinet_id),
        )
        return
    await state.clear()
    await call.message.answer(
        "Выбранный кабинет и его таблица удалены.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Главное меню", callback_data="back_to_main")],
        ]),
    )
    await _show_cabinets(call.message, call.from_user.id, state, call=call)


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
