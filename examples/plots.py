"""
Draws stresstify results. Not part of the module: it only returns data.
Needs plotext for the terminal and/or matplotlib for windows and PNG files.
"""

import math


def has_matplotlib():
    try:
        import matplotlib  # noqa: F401
        return True
    except ImportError:
        return False


def panels(result):
    """(title, unit, x label, x values, {line name: values}) for every metric with data."""
    s = result['series']
    runs = result.get('runs') or []
    found = []

    def add(title, unit, x_label, xs, lines):
        lines = {name: v for name, v in lines.items() if v and any(y is not None for y in v)}
        if lines:
            found.append((title, unit, x_label, xs, lines))

    def over_time(title, unit, lines):
        add(title, unit, 'Время (с)', s['time_s'], lines)

    def per_core(key):
        rows = s[key]
        count = max((len(r) for r in rows if r), default=0)
        return {f'CPU {c}': [r[c] if r and c < len(r) else None for r in rows] for c in range(count)}

    add('Скорость', 'МБ/с', 'Прогон', [r['run'] for r in runs],
        {'запись': [r['write_mb_s'] for r in runs], 'чтение': [r['read_mb_s'] for r in runs]})
    over_time('Хешрейт', 'хешей/с', {'': s.get('hashes_per_second')})
    over_time('Скорость проверки RAM', 'МБ/с', {'': s.get('throughput_mb_s')})
    over_time('Нагрузка CPU', '%', {'': s['cpu_load_percent']})
    over_time('Температура', '°C', {'CPU макс.': s['cpu_temp_max_c'], 'CPU средняя': s['cpu_temp_c'],
                                    'диск': s['drive_temp_c']})
    over_time('Вентиляторы', 'об/мин', s['fans_rpm'])
    over_time('Частота CPU', 'МГц', {'': s['cpu_freq_mhz']})
    over_time('Троттлинг', '% времени', {'': s['throttled_percent']})
    over_time('Мощность CPU', 'Вт', {'': s['cpu_power_w']})
    over_time('Занятость RAM', '%', {'': s['ram_percent']})
    over_time('Частота по ядрам', 'МГц', per_core('cpu_freq_per_core'))
    over_time('Нагрузка по ядрам', '%', per_core('cpu_load_per_core'))
    return found


def draw_console(result, title=''):
    try:
        import plotext as plt
    except ImportError:
        print('(plotext не установлен, графиков в консоли не будет)')
        return
    for name, unit, x_label, xs, lines in panels(result):
        if name.endswith('по ядрам'):
            continue   # a dozen lines are unreadable in a terminal
        plt.clf()
        for label, ys in lines.items():
            points = [(x, y) for x, y in zip(xs, ys) if y is not None]
            plt.plot([p[0] for p in points], [p[1] for p in points], label=label or None)
        plt.title(f'{title}: {name}')
        plt.xlabel(x_label)
        plt.ylabel(unit)
        plt.plotsize(None, 18)
        plt.show()


def draw_window(result, title='', save_path=None, show=True):
    from matplotlib.figure import Figure
    import matplotlib.pyplot as mplt
    found = panels(result)
    if not found:
        return
    columns = min(3, len(found))
    rows = math.ceil(len(found) / columns)
    size = (5.5 * columns, 3.2 * rows + 0.5)
    fig = mplt.figure(figsize=size) if show else Figure(figsize=size)
    nan = float('nan')
    for n, (name, unit, x_label, xs, lines) in enumerate(found, 1):
        ax = fig.add_subplot(rows, columns, n)
        ax.set_title(name)
        ax.set_xlabel(x_label)
        data = [[nan if y is None else y for y in ys] for ys in lines.values()]
        if name.endswith('по ядрам'):
            image = ax.imshow(data, aspect='auto', origin='lower', cmap='inferno', vmin=0,
                              vmax=100 if unit == '%' else None, interpolation='nearest',
                              extent=(0, xs[-1] or 1, -0.5, len(data) - 0.5))
            fig.colorbar(image, ax=ax, label=unit)
            ax.set_ylabel('CPU')
            continue
        for label, ys in zip(lines, data):
            ax.plot(xs, ys, label=label, linewidth=1.5, marker='o' if len(xs) < 8 else None)
        ax.set_ylabel(unit)
        top = max(y for ys in lines.values() for y in ys if y is not None)
        ax.set_ylim(0, 105 if unit.startswith('%') else top * 1.1 or 1)
        ax.grid(True, linestyle='--', alpha=0.5)
        if len(lines) > 1:
            ax.legend(fontsize=8, loc='lower right')
    fig.suptitle(title)
    fig.tight_layout()
    if save_path:
        fig.savefig(save_path, dpi=120)
    if show:
        mplt.show()
        mplt.close(fig)
