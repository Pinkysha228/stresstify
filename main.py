"""
Прогоняет все тесты stresstify и показывает графики: в консоли и в окне
(закрой окно, чтобы продолжить). PNG и сырые данные сохраняются в `results`.

Запуск: python main.py. Код выхода: 0 - всё стабильно, 1 - есть ошибки, 2 - что-то не проверено.
"""

import json
import os
import sys

import stresstify
from examples import plots

# Длительность тестов в секундах. Для настоящей проверки стабильности CPU ставь от 10 минут.
CPU_SECONDS = 30
RAM_SECONDS = 30
RAM_MAX_PERCENT = 80.0
BENCHMARK_SECONDS = 15
DISK_RUNS = 20
DISK_SIZE_MB = 128

RESULTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
STATUS_TEXT = {'passed': 'стабильно', 'failed': 'ОШИБКИ', 'inconclusive': 'НЕ ПРОВЕРЕНО'}


def section(title: str):
    print(f"\n{'=' * 70}\n  {title}\n{'=' * 70}")


def report(result: dict, title: str, draw: bool = True):
    s = result['summary']
    fans = ', '.join(f'{name}: {rpm:.0f}' for name, rpm in s['fans_rpm'].items())

    def value(key, unit):
        return 'нет данных' if s[key] is None else f'{s[key]}{unit}'

    print(f"Нагрузка CPU: {value('cpu_load_percent', '%')}, частота: {value('cpu_freq_mhz', ' МГц')}")
    print(f"Температура: {value('cpu_temp_c', ' °C')}, максимум: {value('cpu_temp_max_c', ' °C')}")
    print(f"Вентиляторы (об/мин): {fans or 'нет данных'}")
    print(f"Троттлинг: {value('throttled_percent', '% времени')}, мощность: {value('cpu_power_w', ' Вт')}")
    for text in result['warnings']:
        print(f'Внимание: {text}')
    if result['errors']:
        print('Ошибки:', json.dumps(result['errors'], ensure_ascii=False, indent=4))
    print(f">>> {title}: {STATUS_TEXT[result['status']]}"
          + (f" ({result['inconclusive_reason']})" if result['status'] == 'inconclusive' else ''))

    base = os.path.join(RESULTS_DIR, result['test'])
    with open(base + '.json', 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    if not draw:
        return
    plots.draw_console(result, title)
    if plots.has_matplotlib():
        print(f'[{title}]: закрой окно с графиками, чтобы продолжить...')
        plots.draw_window(result, title, save_path=base + '.png')


def main() -> int:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    if not plots.has_matplotlib():
        print('matplotlib не установлен, окон и PNG не будет (pip install -e ".[plots]")')

    section('1. ИНФОРМАЦИЯ О СИСТЕМЕ')
    print('CPU:', json.dumps(stresstify.cpu_info(), indent=4))
    print('RAM:', json.dumps(stresstify.memory_info(), indent=4))
    print('Диски:', json.dumps(stresstify.disk_info(), indent=4, ensure_ascii=False))

    def cpu_test():
        section(f'2. СТРЕСС-ТЕСТ CPU ({CPU_SECONDS} с)')
        r = stresstify.cpu_hash_test(duration_sec=CPU_SECONDS)
        print(f"Хешей в секунду: {r['hashes_per_second']:,.0f} на {len(r['workers'])} потоках")
        return r

    def ram_test():
        section(f'3. СТРЕСС-ТЕСТ RAM ({RAM_SECONDS} с, до {RAM_MAX_PERCENT}% памяти)')
        r = stresstify.ram_test(duration_sec=RAM_SECONDS, max_ram_percent=RAM_MAX_PERCENT)
        print(f"Проверено {r['allocated_mb']} МБ, проходов: {r['passes']}, "
              f"закреплено в RAM: {r['locked_mb']} МБ")
        return r

    def print_speed(r):
        if r['runs']:
            print(f"Запись: {r['write_mb_s']:,.0f} МБ/с, чтение: {r['read_mb_s']:,.0f} МБ/с")
        return r

    def ram_benchmark():
        section(f'4. СКОРОСТЬ RAM ({BENCHMARK_SECONDS} с)')
        return print_speed(stresstify.ram_benchmark(duration_sec=BENCHMARK_SECONDS))

    def disk_test():
        section(f'5. ТЕСТ ДИСКА ({DISK_RUNS} прогонов по {DISK_SIZE_MB} МБ)')
        return print_speed(stresstify.disk_test(size=DISK_SIZE_MB * 1024 * 1024, iterations=DISK_RUNS))

    results = []
    for name, test in (('CPU', cpu_test), ('RAM', ram_test),
                       ('Скорость RAM', ram_benchmark), ('Диск', disk_test)):
        result = test()
        results.append((name, result))
        report(result, name, draw=not result['interrupted'])
        if result['interrupted']:
            print('\nПрервано, остальные тесты не запускались.')
            break

    section('ГОТОВО')
    statuses = [result['status'] for _, result in results]
    for name, result in results:
        print(f"{name}: {STATUS_TEXT[result['status']]}")
    print(f'Графики и данные: {RESULTS_DIR}')
    return 1 if 'failed' in statuses else 2 if 'inconclusive' in statuses else 0


if __name__ == '__main__':
    sys.exit(main())
