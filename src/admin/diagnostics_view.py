"""Связь с ПК, длительные операции и экспорт диагностического отчёта."""
import json
import time

from src.common import dashboard, diagnostics, network, state, ui, widgets
from src.common.widgets import lbl, make_button, plain
from src.common.config import DIAGNOSTICS_SCREEN as SCREEN, MUTED

_job = None
_checking = False


def show_page():
    global _job
    content = dashboard.page(SCREEN, SCREEN, 'Время ответа, состояние соединений и последние ошибки.')
    bar = plain(content)
    bar.pack(fill='x', pady=(0, 12))
    make_button(bar, 'Проверить связь' if not _checking else 'Проверка...', check,
                small=True, state='disabled' if _checking else 'normal').pack(side='left')
    make_button(bar, 'Обновить', show_page, 'secondary', small=True).pack(side='left', padx=8)
    make_button(bar, 'Сохранить отчёт', export_report, 'secondary', small=True).pack(side='right')
    data = diagnostics.snapshot()
    now = time.time()
    peers = []
    for item in sorted(data['peers'], key=lambda value: value.get('name', value['ip'])):
        connection = 'защищено' if item.get('secure') else 'старая версия: требуется обновление'
        reply = item.get('response_ms', item.get('ms'))
        text = f"{item.get('name', item['ip'])} · {item['ip']} · {connection}"
        if reply is not None:
            text += f' · ответ {reply:.0f} мс'
        if 'fps' in item:
            text += f" · {item['fps']:.1f} FPS"
        if item.get('error'):
            text += '\nПоследняя ошибка: ' + item['error']
        if item.get('device_id'):
            text += '\nID: ' + item['device_id']
        peers.append((item.get('last_time', now), text))
    lbl(content, 'Компьютеры', 12, bold=True).pack(anchor='w', pady=(0, 6))
    if peers:
        ui.JournalView(content, peers).pack(fill='both', expand=True)
    else:
        lbl(content, 'Данные появятся после поиска компьютеров или проверки связи.', 10, MUTED).pack(anchor='w')
    lbl(content, 'Последние ошибки и длительные операции', 12, bold=True).pack(anchor='w', pady=(12, 6))
    events = [(item['time'], f"{item['operation']} · {item['ms']:.0f} мс"
               + (f" · {item['peer']}" if item.get('peer') else '')
               + ('\n' + item['error'] if item['error'] else ''))
              for item in reversed(data['events']) if item['error'] or item['ms'] >= 50][:80]
    if events:
        ui.JournalView(content, events).pack(fill='both', expand=True)
    else:
        lbl(content, 'Ошибок и длительных операций пока не зарегистрировано.', 10, MUTED).pack(anchor='w')
    if _job is None:
        _job = state.root.after(5000, _refresh)


def _refresh():
    global _job
    _job = None
    if widgets.screen_name == SCREEN:
        show_page()


def check():
    global _checking
    from src.admin import classroom
    if _checking:
        return
    ips = classroom.compatible(classroom.others(), 'status')
    _checking = True
    def done(result):
        global _checking
        _checking = False
        if widgets.screen_name == SCREEN:
            show_page()
    network.run_async(lambda: network.send_many(ips, 'status', timeout=5), done)
    show_page()


def export_report():
    path = ui.filedialog.asksaveasfilename(title='Диагностический отчёт',
        initialfile='PCROOMGUARD-diagnostics.json', defaultextension='.json',
        filetypes=[('JSON', '*.json')])
    if path:
        with open(path, 'w', encoding='utf-8') as output:
            json.dump(diagnostics.snapshot(), output, ensure_ascii=False, indent=2)
