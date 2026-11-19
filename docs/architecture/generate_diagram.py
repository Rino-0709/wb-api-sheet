"""Generate course-paper architecture assets; not a runtime dependency.

Requires matplotlib and python-docx. Run from any working directory.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
from matplotlib.path import Path as PlotPath
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt


OUTPUT = Path(__file__).resolve().parent
INK = "#213347"
BLUE = "#315c81"
GRAY = "#657180"
plt.rcParams.update({"font.family": "DejaVu Sans", "svg.fonttype": "path"})
fig, ax = plt.subplots(figsize=(18, 10.6))
fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
ax.set(xlim=(0, 18), ylim=(0, 10.6))
ax.axis("off")


def text(x, y, value, size=11, weight="normal", color=INK, ha="center"):
    ax.text(x, y, value, fontsize=size, fontweight=weight, color=color,
            ha=ha, va="center", linespacing=1.5, zorder=5)


def box(x, y, width, height, title, body, pilot=False):
    ax.add_patch(FancyBboxPatch(
        (x, y), width, height, boxstyle="round,pad=0.015,rounding_size=0.08",
        facecolor="white", edgecolor=GRAY if pilot else BLUE, linewidth=1.35,
        linestyle=(0, (5, 3)) if pilot else "solid", zorder=3,
    ))
    text(x + width / 2, y + height - 0.31, title, 12, "bold")
    text(x + width / 2, y + (height - 0.40) / 2 - 0.08, body, 10.5)


def arrow(points, label=None, label_at=None, pilot=False, both=False):
    path = PlotPath(points, [PlotPath.MOVETO] + [PlotPath.LINETO] * (len(points) - 1))
    ax.add_patch(FancyArrowPatch(
        path=path, arrowstyle="<->" if both else "-|>", mutation_scale=13,
        linewidth=1.3, color=GRAY if pilot else BLUE,
        linestyle=(0, (5, 3)) if pilot else "solid", zorder=2,
    ))
    if label:
        ax.text(*label_at, label, ha="center", va="center", fontsize=9,
                color=INK, bbox={"facecolor": "white", "edgecolor": "none", "pad": 2},
                zorder=6)


text(9, 10.22, "Архитектура информационно-аналитического сервиса Prime Seller", 18, "bold")
text(9, 9.83, "Основной контур: аналитика Wildberries в Google Sheets • Расширение: тестовый Web API", 11, color=GRAY)

# The worker is one service with internal modules, not a set of microservices.
ax.add_patch(FancyBboxPatch((5.35, 0.78), 7.35, 8.73,
    boxstyle="round,pad=0.02,rounding_size=0.12", facecolor="#f0f5f9",
    edgecolor="#a4b8c9", linewidth=1.2, zorder=0))
text(9.025, 9.19, "СЕРВЕР ПРИЛОЖЕНИЯ И ДАННЫХ", 11, "bold")

box(0.55, 6.9, 3.95, 2.45, "Telegram-боты · aiogram",
    "Продавец: подключение кабинета,\nподписка, получение ссылки\nАдминистратор: управление сервисом\nОтдельный сервер ботов")
box(0.55, 3.65, 3.95, 1.9, "Google Sheets + Apps Script",
    "Отчёты, планы и ручные данные\nВыбор периода, товара, склейки\nИнтерфейс продавца")
box(0.55, 1.0, 3.95, 1.35, "ЮKassa",
    "Оплата и проверка статуса платежа")

box(5.75, 7.45, 6.55, 1.35, "Backend API · FastAPI / Uvicorn",
    "Кабинеты, доступ, ручные данные, запуск обновлений\nHTTPS / Nginx для Apps Script; приватный API для ботов")
box(5.75, 5.15, 6.55, 1.35, "Планировщик и координатор загрузки",
    "APScheduler + asyncio: первичная загрузка и обновления\nЛимиты запросов, повторы, прогресс и контроль готовности")
box(5.75, 3.25, 6.55, 1.20, "Сбор и обработка данных WB",
    "Асинхронные API-клиенты · aiohttp\nНормализация ответов и сохранение фактов")
box(5.75, 1.10, 3.05, 1.40, "Конструкторы отчётов",
    "Расчёты и формулы\nGoogle Sheets / Drive API")
box(9.25, 1.10, 3.05, 1.40, "PostgreSQL",
    "Факты WB, ручные данные,\nкабинеты, состояние задач")

box(13.9, 8.05, 3.6, 1.30, "Прототип веб-кабинета",
    "Просмотр аналитики через API", pilot=True)
box(13.9, 6.10, 3.6, 1.30, "Web API · FastAPI",
    "Отдельный процесс\nПилот: чтение общей БД", pilot=True)
box(13.9, 3.25, 3.6, 1.20, "Wildberries API",
    "Товары, заказы, реклама,\nостатки, финансовые отчёты")
box(13.9, 1.10, 3.6, 1.40, "Мониторинг",
    "Prometheus + Grafana\nМетрики сервисов и журналирование")

arrow([(4.5, 8.13), (5.75, 8.13)], "API", (5.12, 8.36), both=True)
arrow([(0.55, 7.30), (0.20, 7.30), (0.20, 1.67), (0.55, 1.67)], both=True)
arrow([(4.5, 5.05), (4.89, 5.05), (4.89, 7.72), (5.75, 7.72)])
text(4.13, 5.98, "Ручной ввод → API", 9, color=GRAY)
arrow([(9.02, 7.45), (9.02, 6.5)], "Задания", (9.02, 6.97))
arrow([(9.02, 5.15), (9.02, 4.45)])
arrow([(12.3, 3.85), (13.9, 3.85)], "HTTPS", (13.1, 4.10), both=True)
arrow([(10.77, 3.25), (10.77, 2.5)], "Запись", (11.3, 2.88))
arrow([(9.25, 1.80), (8.8, 1.80)])
arrow([(5.75, 1.80), (5.10, 1.80), (5.10, 4.05), (4.5, 4.05)])
text(3.0, 3.15, "Заполнение и обновление отчётов", 9, color=GRAY)
arrow([(15.7, 8.05), (15.7, 7.40)], "HTTPS / JSON", (15.7, 7.72), pilot=True, both=True)
arrow([(12.3, 1.55), (13.15, 1.55), (13.15, 6.75), (13.9, 6.75)], pilot=True)
text(13.17, 5.18, "Чтение\nданных", 9, color=GRAY)

text(9, 0.39, "Сплошные связи: основной поток данных. Пунктир: пилотный веб-контур. Внутренние служебные связи упрощены.", 10, color=GRAY)

for extension in ("png", "svg", "pdf"):
    fig.savefig(OUTPUT / f"primeseller_architecture.{extension}", dpi=300,
                facecolor="white", metadata={"Creator": "Prime Seller architecture documentation"}
                if extension == "pdf" else None)
plt.close(fig)

# Matplotlib emits trailing spaces in SVG path data; normalize generated output.
svg_path = OUTPUT / "primeseller_architecture.svg"
svg_path.write_text("\n".join(line.rstrip() for line in svg_path.read_text(
    encoding="utf-8").splitlines()) + "\n", encoding="utf-8")

document = Document()
section = document.sections[0]
section.orientation = WD_ORIENT.LANDSCAPE
section.page_width, section.page_height = Cm(29.7), Cm(21)
section.top_margin = section.bottom_margin = Cm(1.5)
section.left_margin = section.right_margin = Cm(1.5)
normal = document.styles["Normal"]
normal.font.name = "Times New Roman"
normal.font.size = Pt(12)
paragraph = document.add_paragraph()
paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
paragraph.add_run().add_picture(str(OUTPUT / "primeseller_architecture.png"), width=Cm(26.7))
caption = document.add_paragraph("Рисунок 1 – Архитектура информационно-аналитического сервиса Prime Seller")
caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
document.save(OUTPUT / "primeseller_architecture.docx")
print("Generated PNG, SVG, PDF and DOCX in", OUTPUT)
