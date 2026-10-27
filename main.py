import datetime
import json
import logging
import os
import sys
import matplotlib.pyplot as mplt
import stresstify

# -------------------------------------------------------------
# Настройка логирования (файл с датой/временем + вывод в консоль)
# -------------------------------------------------------------
LOGS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
os.makedirs(LOGS_DIR, exist_ok=True)

timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
log_filename = os.path.join(LOGS_DIR, f"stress_test_{timestamp}.log")

logger = logging.getLogger("stresstify")
logger.setLevel(logging.INFO)

formatter = logging.Formatter(
    fmt="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)

file_handler = logging.FileHandler(log_filename, encoding="utf-8")
file_handler.setLevel(logging.INFO)
file_handler.setFormatter(formatter)

stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setLevel(logging.INFO)
stream_handler.setFormatter(formatter)

logger.addHandler(file_handler)
logger.addHandler(stream_handler)


def log_section(title: str):
    logger.info("=" * 70)
    logger.info("  %s", title)
    logger.info("=" * 70)


def format_dict(d: dict) -> str:
    return json.dumps(d, indent=4, default=str)


def save_plot_figure(fig, filename: str, title: str):
    """
    Сохраняет график в PNG с высоким разрешением.
    """
    filepath = os.path.abspath(filename)
    fig.savefig(filepath, dpi=150, bbox_inches='tight')
    logger.info("📈 [График %s]: Сохранён в файл '%s'", title, filepath)


def plot_cpu_hash_analysis(result: dict):
    """Строит многопанельный график стресс-теста CPU хешированием."""
    loads = result.get('cpu_load_dict', {})
    freqs = result.get('cpu_freq_dict', {})
    temps = result.get('temperature_dict', {})
    per_core = result.get('cpu_load_per_core_dict', {})

    if not loads:
        logger.warning("[График CPU Hash]: Недостаточно данных для построения.")
        return None

    seconds = list(loads.keys())
    avg_loads = list(loads.values())

    fig, axes = mplt.subplots(3, 1, figsize=(12, 10), sharex=True)
    fig.canvas.manager.set_window_title("1. CPU Hash Stress Test")
    title = f"CPU Hash Stress Test (60 s) — {result.get('hashes_per_second', 0):,} H/s"
    fig.suptitle(title, fontsize=15, fontweight='bold')

    # 1. Нагрузка по ядрам и средняя нагрузка
    axes[0].plot(seconds, avg_loads, color='black', linewidth=3, label=f'Средняя нагрузка ({result.get("average_cpu_load")}%)')
    if per_core:
        num_cores = len(next(iter(per_core.values())))
        for core_idx in range(num_cores):
            core_vals = [per_core[s][core_idx] for s in seconds if s in per_core and len(per_core[s]) > core_idx]
            axes[0].plot(seconds, core_vals, linestyle='--', alpha=0.5, label=f'Поток {core_idx}' if core_idx < 6 else None)

    axes[0].set_ylabel('Загрузка (%)', fontsize=11)
    axes[0].set_title('Загрузка процессора по логическим потокам', fontsize=12)
    axes[0].set_ylim(0, 105)
    axes[0].grid(True, linestyle=':', alpha=0.6)
    axes[0].legend(loc='lower right')

    # 2. Тактовая частота
    if freqs:
        freq_vals = list(freqs.values())
        axes[1].plot(seconds, freq_vals, color='#ff7f0e', marker='o', linewidth=2, markersize=3,
                     label=f'Частота (ср: {result.get("average_cpu_freq")} MHz)')
        axes[1].set_ylabel('Частота (MHz)', color='#ff7f0e', fontsize=11)
        axes[1].set_title('Тактовая частота ядер процессора', fontsize=12)
        axes[1].grid(True, linestyle=':', alpha=0.6)
        axes[1].legend(loc='upper right')

    # 3. Температура процессора
    if temps:
        temp_vals = list(temps.values())
        axes[2].plot(seconds, temp_vals, color='#d62728', marker='^', linewidth=2, markersize=3,
                     label=f'Температура CPU (ср: {result.get("average_temperature")} °C)')
        axes[2].set_ylabel('Температура (°C)', fontsize=11)
        axes[2].set_title('Температурный режим процессора', fontsize=12)
        axes[2].grid(True, linestyle=':', alpha=0.6)
        axes[2].legend(loc='upper right')
    else:
        axes[2].text(0.5, 0.5, 'Датчики температуры недоступны на данной платформе',
                     horizontalalignment='center', verticalalignment='center', transform=axes[2].transAxes)

    axes[2].set_xlabel('Время (секунды)', fontsize=12)
    fig.tight_layout()
    save_plot_figure(fig, 'cpu_hash_stress_test.png', 'CPU Hash Test')
    return fig


def plot_ram_analysis(result: dict):
    """Строит многопанельный график стресс-теста RAM."""
    ram_stats = result.get('ram_used', {})
    cpu_loads = result.get('cpu_load_dict', {})
    cpu_freqs = result.get('cpu_freq_dict', {})
    temp_stats = result.get('temperature_dict', {})

    if not ram_stats:
        logger.warning("[График RAM]: Недостаточно данных для построения.")
        return None

    x_times = list(ram_stats.keys())
    y_ram = [float(v.rstrip('%')) for v in ram_stats.values()]

    fig, axes = mplt.subplots(3, 1, figsize=(12, 9), sharex=True)
    fig.canvas.manager.set_window_title("2. RAM Stress Test")
    fig.suptitle("RAM Stress Test (60 s)", fontsize=15, fontweight='bold')

    # 1. Загрузка RAM (%)
    axes[0].plot(x_times, y_ram, color='#d62728', marker='o', linewidth=2, markersize=3, label='RAM Used (%)')
    axes[0].axhline(y=90.0, color='gray', linestyle='--', alpha=0.7, label='Safety Threshold (90%)')
    axes[0].set_ylabel('RAM (%)', fontsize=11)
    axes[0].set_title('Использование оперативной памяти', fontsize=12)
    axes[0].grid(True, linestyle=':', alpha=0.6)
    axes[0].legend(loc='upper left')

    # 2. Нагрузка CPU и Частота
    if cpu_loads:
        times_cpu = list(cpu_loads.keys())
        loads_cpu = list(cpu_loads.values())
        axes[1].plot(times_cpu, loads_cpu, color='#1f77b4', marker='s', linewidth=2, markersize=3, label='CPU Load (%)')
        axes[1].set_ylabel('CPU Load (%)', color='#1f77b4', fontsize=11)
        axes[1].set_ylim(0, 105)
        axes[1].tick_params(axis='y', labelcolor='#1f77b4')
        axes[1].grid(True, linestyle=':', alpha=0.6)

        if cpu_freqs:
            ax2 = axes[1].twinx()
            freq_vals = list(cpu_freqs.values())
            ax2.plot(times_cpu, freq_vals, color='#ff7f0e', linestyle='-.', label='CPU Freq (MHz)')
            ax2.set_ylabel('Частота (MHz)', color='#ff7f0e', fontsize=11)
            ax2.tick_params(axis='y', labelcolor='#ff7f0e')

        axes[1].set_title('Нагрузка на процессор и тактовая частота при тестировании памяти', fontsize=12)
        axes[1].legend(loc='lower left')

    # 3. Температура CPU (°C)
    if temp_stats:
        times_temp = list(temp_stats.keys())
        vals_temp = list(temp_stats.values())
        axes[2].plot(times_temp, vals_temp, color='#2ca02c', marker='^', linewidth=2, markersize=3, label='Температура CPU (°C)')
        axes[2].set_ylabel('Температура (°C)', fontsize=11)
        axes[2].set_title('Температура процессора', fontsize=12)
        axes[2].grid(True, linestyle=':', alpha=0.6)
        axes[2].legend(loc='upper left')
    else:
        axes[2].text(0.5, 0.5, 'Датчики температуры недоступны на данной системе',
                     horizontalalignment='center', verticalalignment='center', transform=axes[2].transAxes)

    axes[2].set_xlabel('Время (секунды)', fontsize=12)
    fig.tight_layout()
    save_plot_figure(fig, 'ram_stress_test.png', 'RAM Test')
    return fig


def plot_memory_benchmark_analysis(result: dict):
    """Строит график скорости чтения/записи RAM и нагрузки системы."""
    write_speeds = result.get('write_speed_dict', {})
    read_speeds = result.get('read_speed_dict', {})
    cpu_loads = result.get('cpu_load_dict', {})

    if not write_speeds or not read_speeds:
        logger.warning("[График Benchmark]: Недостаточно данных для построения.")
        return None

    iters = list(write_speeds.keys())
    writes = list(write_speeds.values())
    reads = list(read_speeds.values())

    fig, (ax1, ax2) = mplt.subplots(2, 1, figsize=(11, 7), sharex=True)
    fig.canvas.manager.set_window_title("3. RAM Benchmark")
    fig.suptitle("RAM Benchmark (60 s) — Скорость чтения и записи", fontsize=15, fontweight='bold')

    # 1. Скорость RAM (МБ/с)
    ax1.plot(iters, reads, color='#2ca02c', marker='o', linewidth=2, label=f'Чтение (ср: {result.get("average_read_speed_mb")} МБ/с)')
    ax1.plot(iters, writes, color='#1f77b4', marker='s', linewidth=2, label=f'Запись (ср: {result.get("average_write_speed_mb")} МБ/с)')
    ax1.set_ylabel('Скорость (МБ/с)', fontsize=11)
    ax1.set_title('Пропускная способность оперативной памяти', fontsize=12)
    ax1.grid(True, linestyle='--', alpha=0.6)
    ax1.legend(loc='upper right')

    # 2. Нагрузка процессора (%)
    if cpu_loads:
        loads = [cpu_loads.get(i, 0.0) for i in iters]
        ax2.plot(iters, loads, color='#e377c2', marker='^', linewidth=2, label='CPU Load (%)')
        ax2.set_ylabel('CPU Load (%)', fontsize=11)
        ax2.set_title('Нагрузка CPU во время теста памяти', fontsize=12)
        ax2.grid(True, linestyle='--', alpha=0.6)
        ax2.legend(loc='upper right')

    ax2.set_xlabel('Номер итерации', fontsize=12)
    fig.tight_layout()
    save_plot_figure(fig, 'ram_benchmark.png', 'RAM Benchmark')
    return fig


def plot_disk_analysis(result: dict):
    """Строит график скорости чтения/записи диска."""
    write_speeds = result.get('write_dict', {})
    read_speeds = result.get('read_dict', {})

    if not write_speeds or not read_speeds:
        logger.warning("[График Disk]: Недостаточно данных для построения.")
        return None

    iters = list(write_speeds.keys())
    writes = list(write_speeds.values())
    reads = list(read_speeds.values())

    fig, ax = mplt.subplots(figsize=(10, 5))
    fig.canvas.manager.set_window_title("4. Disk Speed Test")
    fig.suptitle("Disk Speed Test (60 s) — Скорость накопителя", fontsize=14, fontweight='bold')

    ax.plot(iters, reads, color='#2ca02c', marker='o', linewidth=2, label=f'Чтение (ср: {result.get("average_read_speed_mb")} МБ/с)')
    ax.plot(iters, writes, color='#1f77b4', marker='s', linewidth=2, label=f'Запись (ср: {result.get("average_write_speed_mb")} МБ/с)')
    ax.set_xlabel('Итерация', fontsize=11)
    ax.set_ylabel('Скорость (МБ/с)', fontsize=11)
    ax.grid(True, linestyle='--', alpha=0.6)
    ax.legend(loc='upper right')

    fig.tight_layout()
    save_plot_figure(fig, 'disk_speed_test.png', 'Disk Speed Test')
    return fig


def main():
    logger.info("Запуск стресс-тестирования. Лог-файл: %s", log_filename)

    log_section("1. СБОР ИНФОРМАЦИИ О СИСТЕМЕ")

    cpu_details = stresstify.cpu_info()
    logger.info("[CPU Info]:\n%s", format_dict(cpu_details))

    mem_details = stresstify.memory_info()
    logger.info("[Memory Info]:\n%s", format_dict(mem_details))

    disk_details = stresstify.disk_info()
    logger.info("[Disk Info]:\n%s", format_dict(disk_details))

    tester = stresstify.StressTest(debug=True)

    # -------------------------------------------------------------
    # 2. СТРЕСС-ТЕСТ CPU ХЕШИРОВАНИЕМ
    # -------------------------------------------------------------
    log_section("2. СТРЕСС-ТЕСТ CPU (ХЕШИРОВАНИЕ, 60 СЕКУНД)")
    logger.info("Запуск стресс-теста вычислением SHA-256 на всех доступных потоках процессора...")
    cpu_hash_result = tester.cpu_hash_test(
        duration_sec=60,
        hash_algo='sha256',
        visualize=False
    )
    logger.info("Результаты CPU Hash теста:\n%s", format_dict(cpu_hash_result))
    logger.info("CPU стабилен: %s (ошибок: %s, сбойные ядра: %s)",
                cpu_hash_result['stable'], cpu_hash_result['errors'], cpu_hash_result['failed_cores'])
    plot_cpu_hash_analysis(cpu_hash_result)

    # -------------------------------------------------------------
    # 3. СТРЕСС-ТЕСТ RAM
    # -------------------------------------------------------------
    log_section("3. СТРЕСС-ТЕСТ RAM (60 СЕКУНД)")
    logger.info("Запуск стресс-теста оперативной памяти (порог: 90%%, размер блока: 32 MB)...")
    ram_result = tester.ram_test(
        size_mb=32,
        duration_sec=60,
        max_ram_percent=90.0,
        visualize=False
    )
    logger.info("Результаты RAM теста:\n%s", format_dict(ram_result))
    logger.info("RAM стабильна: %s (ошибок: %s, проверено %s MB, проходов: %s)",
                ram_result['stable'], ram_result['errors'], ram_result['allocated_mb'], ram_result['passes'])
    plot_ram_analysis(ram_result)

    # -------------------------------------------------------------
    # 4. ТЕСТ СКОРОСТИ ОПЕРАТИВНОЙ ПАМЯТИ
    # -------------------------------------------------------------
    log_section("4. ТЕСТ СКОРОСТИ ОПЕРАТИВНОЙ ПАМЯТИ (60 СЕКУНД)")
    logger.info("Замер скорости последовательного чтения/записи RAM (блоки по 128 MB)...")
    mem_result = tester.ram_benchmark(
        size=128 * 1024 * 1024,
        duration_sec=60
    )
    logger.info("Результаты теста памяти:\n%s", format_dict(mem_result))
    plot_memory_benchmark_analysis(mem_result)

    # -------------------------------------------------------------
    # 5. ТЕСТ СКОРОСТИ ДИСКА
    # -------------------------------------------------------------
    log_section("5. ТЕСТ СКОРОСТИ ДИСКА (60 СЕКУНД)")
    s = 4
    logger.info("Тестирование скорости последовательной записи и чтения диска (блоки по %s MB)...", s)
    disk_result = tester.disk_test(
        size=s * 1024 * 1024,
        duration_sec=60
    )
    logger.info("Результаты дискового теста:\n%s", format_dict(disk_result))
    logger.info("Данные на диске совпали: %s", disk_result['errors'] == 0)
    plot_disk_analysis(disk_result)

    log_section("ТЕСТИРОВАНИЕ ЗАВЕРШЕНО")
    logger.info("Графики сохранены в файлы PNG:\n - cpu_hash_stress_test.png\n - ram_stress_test.png\n - ram_benchmark.png\n - disk_speed_test.png")
    logger.info("Отображение графиков...")
    mplt.show()


if __name__ == '__main__':
    main()
