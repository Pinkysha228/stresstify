"""
Прогоняет все тесты stresstify по очереди и показывает каждый график дважды:
сначала в консоли, потом в окне (закрой окно, чтобы продолжить).
Графики из окон также сохраняются в PNG в папку `results`.

Запуск: python main.py
"""

import importlib.util
import json
import os
import warnings

import stresstify

# Длительность тестов в секундах. Для настоящей проверки стабильности CPU ставь от 10 минут.
CPU_SECONDS = 30
RAM_SECONDS = 30
RAM_MAX_PERCENT = 80.0
BENCHMARK_SECONDS = 15
DISK_RUNS = 5
DISK_SIZE_MB = 128

RESULTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
HAS_MATPLOTLIB = importlib.util.find_spec('matplotlib') is not None


def section(title: str):
    print()
    print('=' * 70)
    print(f'  {title}')
    print('=' * 70)


def show(data: dict, title: str, x_label: str, y_label: str, filename: str):
    """Рисует один график через stresstify.plot: сначала в консоли, потом в окне."""
    if not data:
        print(f'[{title}]: нет данных, график пропущен')
        return
    x = list(data)
    y = list(data.values())
    stresstify.plot(x, y, x_label=x_label, y_label=y_label, title=title, plot_type='console')
    if not HAS_MATPLOTLIB:
        return
    print(f'[{title}]: закрой окно с графиком, чтобы продолжить...')
    stresstify.plot(x, y, x_label=x_label, y_label=y_label, title=title, plot_type='window',
                    save_path=os.path.join(RESULTS_DIR, filename))


def verdict(name: str, stable: bool, errors: int):
    if stable:
        print(f'>>> {name}: СТАБИЛЬНО, ошибок нет')
    else:
        print(f'>>> {name}: НАЙДЕНЫ ОШИБКИ ({errors})')


def main():
    os.makedirs(RESULTS_DIR, exist_ok=True)
    if not HAS_MATPLOTLIB:
        print('matplotlib не установлен, графики будут только в консоли '
              '(для окон: pip install stresstify[gui])')
    tester = stresstify.StressTest(debug=True)

    # ------------------------------------------------------------------
    section('1. ИНФОРМАЦИЯ О СИСТЕМЕ')
    print('CPU:', json.dumps(stresstify.cpu_info(), indent=4, default=str))
    print('RAM:', json.dumps(stresstify.memory_info(), indent=4, default=str))
    print('Диски:', json.dumps(stresstify.disk_info(), indent=4, default=str))

    # ------------------------------------------------------------------
    section(f'2. СТРЕСС-ТЕСТ CPU ХЕШИРОВАНИЕМ ({CPU_SECONDS} с)')
    cpu = tester.cpu_hash_test(duration_sec=CPU_SECONDS)
    print(f"Хешей в секунду: {cpu['hashes_per_second']:,.0f} на {cpu['cores_used']} потоках")
    print(f"Средняя нагрузка: {cpu['average_cpu_load']}%, частота: {cpu['average_cpu_freq']} МГц, "
          f"температура: {cpu['average_temperature']} °C")
    print(f"Ошибки по ядрам: {cpu['errors_per_core']}")
    if cpu['failed_cores']:
        print(f"Сбойные ядра: {cpu['failed_cores']}")
    verdict('CPU', cpu['stable'], cpu['errors'] + cpu['crashed_workers'])

    show(cpu['cpu_load_dict'], 'Нагрузка CPU', 'Время (с)', 'Нагрузка (%)', 'cpu_load.png')
    show(cpu['hash_rate_dict'], 'Скорость хеширования (падение = троттлинг)', 'Время (с)', 'Хешей/с',
         'cpu_hash_rate.png')
    show(cpu['cpu_freq_dict'], 'Частота CPU', 'Время (с)', 'МГц', 'cpu_freq.png')
    show(cpu['temperature_dict'], 'Температура CPU', 'Время (с)', '°C', 'cpu_temp.png')

    # ------------------------------------------------------------------
    section(f'3. СТРЕСС-ТЕСТ RAM ({RAM_SECONDS} с, до {RAM_MAX_PERCENT}% памяти)')
    ram = tester.ram_test(duration_sec=RAM_SECONDS, max_ram_percent=RAM_MAX_PERCENT)
    print(f"Проверено {ram['allocated_mb']} МБ, полных проходов: {ram['passes']}")
    if ram['error_details']:
        print('Ошибки:', ram['error_details'])
    verdict('RAM', ram['stable'], ram['errors'])

    ram_percent = {t: float(v.rstrip('%')) for t, v in ram['ram_used'].items()}
    show(ram_percent, 'Занятость RAM', 'Время (с)', 'RAM (%)', 'ram_usage.png')
    show(ram['cpu_load_dict'], 'Нагрузка CPU во время теста RAM', 'Время (с)', 'Нагрузка (%)',
         'ram_cpu_load.png')

    # ------------------------------------------------------------------
    section(f'4. СКОРОСТЬ RAM ({BENCHMARK_SECONDS} с)')
    bench = tester.ram_benchmark(duration_sec=BENCHMARK_SECONDS)
    print(f"Запись: {bench['average_write_speed_mb']:,.0f} МБ/с, "
          f"чтение: {bench['average_read_speed_mb']:,.0f} МБ/с")

    show(bench['write_speed_dict'], 'Скорость записи RAM', 'Итерация', 'МБ/с', 'ram_write.png')
    show(bench['read_speed_dict'], 'Скорость чтения RAM', 'Итерация', 'МБ/с', 'ram_read.png')

    # ------------------------------------------------------------------
    section(f'5. ТЕСТ ДИСКА ({DISK_RUNS} прогонов по {DISK_SIZE_MB} МБ)')
    disk = tester.disk_test(size=DISK_SIZE_MB * 1024 * 1024, iterations=DISK_RUNS)
    print(f"Запись: {disk['average_write_speed_mb']:,.0f} МБ/с, "
          f"чтение: {disk['average_read_speed_mb']:,.0f} МБ/с")
    if not disk['read_cache_bypassed']:
        print('(на этой системе скорость чтения может быть завышена кешем ОС)')
    verdict('Диск', disk['errors'] == 0, disk['errors'])

    show(disk['write_dict'], 'Скорость записи диска', 'Прогон', 'МБ/с', 'disk_write.png')
    show(disk['read_dict'], 'Скорость чтения диска', 'Прогон', 'МБ/с', 'disk_read.png')

    # ------------------------------------------------------------------
    section('6. СТАРЫЕ МЕТОДЫ (из 0.1.x)')
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', DeprecationWarning)

        old_disk = tester.memory_test(debug=False, size=32 * 1024 * 1024)
        print(f'memory_test() (старое имя теста диска): запись {old_disk[0]} МБ/с, '
              f'чтение {old_disk[1]} МБ/с')

        try:
            old_cpu = tester.cpu_test(size=2000, iterations=4)
        except ImportError as exc:
            print(f'cpu_test() пропущен: {exc}')
        else:
            print(f"cpu_test() (умножение матриц): в среднем {old_cpu['average_time']} с на матрицу, "
                  f"нагрузка {old_cpu['average_cpu_load']}%")
            show(old_cpu['time_dict'], 'cpu_test: время на матрицу', 'Матрица', 'Секунды',
                 'cpu_test_legacy.png')

    # ------------------------------------------------------------------
    section('ГОТОВО')
    print(f'CPU:  {"стабильно" if cpu["stable"] else "ОШИБКИ"}')
    print(f'RAM:  {"стабильно" if ram["stable"] else "ОШИБКИ"}')
    print(f'Диск: {"данные целы" if disk["errors"] == 0 else "ДАННЫЕ НЕ СОВПАЛИ"}')
    print(f'Графики сохранены в: {RESULTS_DIR}')


if __name__ == '__main__':
    main()
