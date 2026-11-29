#!/usr/bin/env python3
"""Regenerate the README charts (docs/img/*.svg, light + dark) from results/.
No dependencies. Run from the repo root: python3 tools/make_charts.py"""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'docs' / 'img'
THEMES = {
    'light': dict(surface='#ffffff', ink='#191919', ink2='#666666', grid='#e7e7e7', axis='#c2c2c2',
                  band='#f0f0f0', chill='#257de0', stock='#f47230'),
    'dark': dict(surface='#191919', ink='#efefef', ink2='#9c9c9c', grid='#303030', axis='#474747',
                 band='#262626', chill='#338ced', stock='#e76624'),
}
FONT = "font-family='-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif'"

# Stock EC fan table ("Profile A"; documented in github.com/Z841973620/dgx-spark-fan-override,
# and matching our own measurements on EC 3.13.7) and the spark_chill policy, as (threshold C, duty %).
STOCK = [(30, 30), (80, 40), (90, 54), (95, 75), (101, 100)]
CHILL = [(30, 30), (50, 40), (60, 54), (68, 75), (75, 100)]
THROTTLE_C, EMERGENCY_C, FULL_THROTTLE_C = 85, 95, 98
POWER_OFF = (95, 98)          # range of hard power-offs users report (results/forum-reports.csv)
RPM_AT_100 = 4390


class Plot:
    def __init__(self, c, title, subtitle, x0, x1, y0, y1, w=760, h=380, margins=(64, 40, 92, 48)):
        self.c, self.x0, self.x1, self.y0, self.y1 = c, x0, x1, y0, y1
        self.W, self.H = w, h
        self.L, self.R, self.T, self.B = margins
        self.parts = [f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' width='{w}' height='{h}' {FONT}>",
                      f"<rect width='{w}' height='{h}' rx='8' fill='{c['surface']}'/>",
                      f"<text x='{self.L}' y='24' font-size='15' font-weight='600' fill='{c['ink']}'>{title}</text>",
                      f"<text x='{self.L}' y='42' font-size='12' fill='{c['ink2']}'>{subtitle}</text>"]

    def X(self, v):
        return self.L + (v - self.x0) / (self.x1 - self.x0) * (self.W - self.L - self.R)

    def Y(self, v):
        return self.H - self.B - (v - self.y0) / (self.y1 - self.y0) * (self.H - self.T - self.B)

    @property
    def top(self):
        return self.T

    @property
    def bottom(self):
        return self.H - self.B

    def add(self, s):
        self.parts.append(s)

    def text(self, x, y, s, size=11, ink='ink2', anchor='start', weight='400'):
        self.add(f"<text x='{x:.1f}' y='{y:.1f}' font-size='{size}' font-weight='{weight}' text-anchor='{anchor}' fill='{self.c[ink]}'>{s}</text>")

    def grid(self, xticks, yticks, xfmt, yfmt, xtitle, ytitle):
        c = self.c
        for v in yticks:
            y = self.Y(v)
            self.add(f"<line x1='{self.L}' x2='{self.W - self.R}' y1='{y:.1f}' y2='{y:.1f}' stroke='{c['grid']}' stroke-width='1'/>")
            self.text(self.L - 8, y + 4, yfmt(v), anchor='end')
        self.add(f"<line x1='{self.L}' x2='{self.W - self.R}' y1='{self.bottom}' y2='{self.bottom}' stroke='{c['axis']}' stroke-width='1'/>")
        for v in xticks:
            self.text(self.X(v), self.bottom + 16, xfmt(v), anchor='middle')
        self.text((self.L + self.W - self.R) / 2, self.H - 8, xtitle, anchor='middle')
        self.add(f"<text transform='translate(14 {(self.T + self.bottom) / 2}) rotate(-90)' font-size='11' text-anchor='middle' fill='{c['ink2']}'>{ytitle}</text>")

    def band(self, x_lo, x_hi, label):
        """Shaded vertical region with a label above the plot."""
        a, b = self.X(x_lo), self.X(x_hi)
        self.add(f"<rect x='{a:.1f}' y='{self.top}' width='{b - a:.1f}' height='{self.bottom - self.top}' fill='{self.c['band']}'/>")
        self.text((a + b) / 2, self.bottom - 22, label[0], anchor='middle')
        if len(label) > 1:
            self.text((a + b) / 2, self.bottom - 9, label[1], anchor='middle')

    def throttle_strip(self, start, full, color):
        """Bar above the plot from throttle start to full throttle, darkening as it escalates."""
        a, b, y = self.X(start), self.X(full), self.top - 12
        self.add(f"<defs><linearGradient id='thr' x1='0' x2='1'><stop offset='0' stop-color='{color}' stop-opacity='0.25'/>"
                 f"<stop offset='1' stop-color='{color}' stop-opacity='1'/></linearGradient></defs>")
        self.add(f"<rect x='{a:.1f}' y='{y}' width='{b - a:.1f}' height='7' rx='3.5' fill='url(#thr)'/>")
        self.add(f"<line x1='{a:.1f}' x2='{a:.1f}' y1='{y}' y2='{self.bottom}' stroke='{self.c['ink2']}' stroke-width='1' stroke-dasharray='4 4'/>")
        self.text(a - 6, y + 7, f'spark_chill CPU/GPU throttle: starts {start} °C', anchor='end', ink='ink', size=12)
        self.text(b + 6, y + 7, f'full at {full} °C', anchor='start', ink='ink', size=12)

    def vline(self, x, label_lines, row=0, anchor='end'):
        px = self.X(x)
        self.add(f"<line x1='{px:.1f}' x2='{px:.1f}' y1='{self.top - 4 - row * 30}' y2='{self.bottom}' stroke='{self.c['ink2']}' stroke-width='1' stroke-dasharray='4 4'/>")
        dx = -5 if anchor == 'end' else 5
        for i, s in enumerate(label_lines):
            self.text(px + dx, self.top - 22 + i * 13 - row * 30, s, anchor=anchor)

    def step(self, pts, color, x_end):
        d = []
        for i, (x, y) in enumerate(pts):
            x = max(x, self.x0)
            if i == 0:
                d.append(f"M{self.X(x):.1f},{self.Y(y):.1f}")
            else:
                d.append(f"L{self.X(x):.1f},{self.Y(pts[i - 1][1]):.1f} L{self.X(x):.1f},{self.Y(y):.1f}")
        d.append(f"L{self.X(x_end):.1f},{self.Y(pts[-1][1]):.1f}")
        self.add(f"<path d='{' '.join(d)}' fill='none' stroke='{color}' stroke-width='2.5' stroke-linejoin='round' stroke-linecap='round'/>")

    def line(self, pts, color):
        d = ' '.join(('M' if i == 0 else 'L') + f"{self.X(x):.1f},{self.Y(y):.1f}" for i, (x, y) in enumerate(pts))
        self.add(f"<path d='{d}' fill='none' stroke='{color}' stroke-width='2' stroke-linejoin='round' stroke-linecap='round'/>")

    def dot(self, x, y, color, r=4):
        self.add(f"<circle cx='{self.X(x):.1f}' cy='{self.Y(y):.1f}' r='{r}' fill='{color}' stroke='{self.c['surface']}' stroke-width='2'/>")

    def dots(self, pts, color, r=2.6, opacity=0.55):
        body = ''.join(f"<circle cx='{self.X(x):.1f}' cy='{self.Y(y):.1f}' r='{r}'/>" for x, y in pts)
        self.add(f"<g fill='{color}' fill-opacity='{opacity}'>{body}</g>")

    def diamond(self, x, y, color, s=6):
        px, py = self.X(x), self.Y(y)
        self.add(f"<path d='M{px:.1f},{py - s:.1f} L{px + s:.1f},{py:.1f} L{px:.1f},{py + s:.1f} L{px - s:.1f},{py:.1f} Z' "
                 f"fill='{self.c['surface']}' stroke='{color}' stroke-width='2'/>")

    def legend(self, items, y=None):
        """items: (label, color, kind) with kind in line|dot|diamond; laid out left to right."""
        x, y = self.L, (self.H - 30 if y is None else y)
        for text, color, kind in items:
            if kind == 'line':
                self.add(f"<rect x='{x}' y='{y - 4}' width='14' height='3' rx='1.5' fill='{color}'/>")
            elif kind == 'dot':
                self.add(f"<circle cx='{x + 7}' cy='{y - 3}' r='4' fill='{color}' fill-opacity='0.7'/>")
            else:
                self.add(f"<path d='M{x + 7},{y - 9} L{x + 13},{y - 3} L{x + 7},{y + 3} L{x + 1},{y - 3} Z' fill='{self.c['surface']}' stroke='{color}' stroke-width='2'/>")
            self.text(x + 19, y, text, size=12)
            x += 19 + 6.6 * len(text) + 18

    def save(self, name):
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / name).write_text('\n'.join(self.parts + ['</svg>']) + '\n')


def policy(theme, c):
    p = Plot(c, 'Fan speed vs. temperature: stock firmware vs. spark_chill',
             'What each one asks the fans for, from idle to 105 °C', 40, 105, 0, 100, h=380, margins=(64, 30, 104, 48))
    p.band(*POWER_OFF, ('power-offs', 'reported'))
    p.throttle_strip(THROTTLE_C, FULL_THROTTLE_C, c['chill'])
    p.grid(range(40, 106, 10), range(0, 101, 25), lambda v: f'{v} °C', lambda v: f'{v}%',
           'Hottest sensor temperature', 'Fan duty')
    p.step(STOCK, c['stock'], 105)
    p.step(CHILL, c['chill'], 105)
    for x, y, t in ((50, 40, '40%'), (60, 54, '54%'), (68, 75, '75%')):
        p.text(p.X(x) + 4, p.Y(y) - 6, t)
    for x, y, t in ((80, 40, '40%'), (90, 54, '54%'), (95, 75, '75%')):
        p.text(p.X(x) + 4, p.Y(y) + 15, t)
    p.text(p.X(41), p.Y(30) - 6, 'both 30% at idle')
    p.dot(75, 100, c['chill'])
    p.text(p.X(75) - 8, p.Y(100) + 18, 'spark_chill: full speed at 75 °C', size=12, ink='ink', anchor='end')
    p.dot(101, 100, c['stock'])
    p.text(p.X(101) - 8, p.Y(100) + 18, 'stock: full speed only at 101 °C', size=12, ink='ink', anchor='end')
    p.legend([('spark_chill', c['chill'], 'line'), ('stock firmware', c['stock'], 'line')], y=66)
    p.save(f'fan-policy-{theme}.svg')


def cells(rows, tstep=0.5, rstep=25):
    return sorted({(round(t / tstep) * tstep, round(r / rstep) * rstep) for t, r in rows})


def measured(theme, c, stock, chill, forum):
    p = Plot(c, 'Measured fan speed vs. temperature under load',
             'Each dot: hottest sensor and average of both fans. spark_chill dots are under load only.', 40, 105, 0, 5000,
             h=400, margins=(64, 30, 104, 48))
    p.band(*POWER_OFF, ('power-offs', 'reported'))
    p.throttle_strip(THROTTLE_C, FULL_THROTTLE_C, c['chill'])
    p.grid(range(40, 106, 10), range(0, 5001, 1000), lambda v: f'{v} °C', lambda v: f'{v:,}',
           'Hottest sensor temperature', 'Fan speed (RPM)')
    y = p.Y(RPM_AT_100)
    p.add(f"<line x1='{p.L}' x2='{p.W - p.R}' y1='{y:.1f}' y2='{y:.1f}' stroke='{c['ink2']}' stroke-width='1' stroke-dasharray='2 4'/>")
    p.text(p.L + 4, y - 6, f'fan maximum ≈ {RPM_AT_100:,} RPM')
    p.dots(stock, c['stock'])
    p.dots(chill, c['chill'])
    for t, r, _ in forum:
        p.diamond(t, r, c['stock'])
    t_max = max(t for t, _ in stock)
    r_max = max(r for t, r in stock if t >= 85)
    p.text(p.X(94), p.Y(1550), f'stock, our runs: reached {t_max:.0f} °C with fans at most ~{round(r_max, -2):,.0f} RPM',
           ink='ink', size=12, anchor='end')
    p.text(p.X(94), p.Y(1150), 'stock, another EC 3.13.7 owner: past 95 °C at ~2,500 RPM', ink='ink', size=12, anchor='end')
    p.text(p.X(56), p.Y(4700), 'spark_chill: full speed from 75 °C', ink='ink', size=12)
    p.legend([('spark_chill (our runs)', c['chill'], 'dot'), ('stock (our runs)', c['stock'], 'dot'),
              ('stock (other users, forum)', c['stock'], 'diamond')], y=66)
    p.save(f'fan-vs-temp-measured-{theme}.svg')


def full_load_runs():
    stock = [(float(r['t']), float(r['max']) / 10)
             for r in csv.DictReader(open(ROOT / 'results' / 'stock-full-load.csv'))]
    chill = [(float(r['t']), float(r['hottest']) / 10)
             for r in csv.DictReader(open(ROOT / 'results' / 'runs' / 'full-samples.csv'))
             if r['phase'] == 'load' and float(r['t']) <= 576]   # load processes exited at ~576 s
    return stock, chill


def temp_timeline(theme, c, stock, chill):
    p = Plot(c, 'Full CPU + GPU load: hottest sensor', 'Synthetic full load, room 25.6 °C',
             0, 600, 50, 90, h=340, margins=(64, 150, 56, 48))
    p.grid(range(0, 601, 120), range(50, 91, 10), lambda v: f'{v // 60} min', lambda v: f'{v} °C',
           'Time under load', 'Temperature')
    y = p.Y(THROTTLE_C)
    p.add(f"<line x1='{p.L}' x2='{p.W - p.R}' y1='{y:.1f}' y2='{y:.1f}' stroke='{c['ink2']}' stroke-width='1' stroke-dasharray='4 4'/>")
    p.text(p.W - p.R + 6, y + 4, 'throttle starts')
    p.line(chill, c['chill'])
    p.line(stock, c['stock'])
    t, v = stock[-1]
    p.dot(t, v, c['stock'])
    p.text(p.X(t) + 8, p.Y(v) - 8, f'stock: {v:.1f} °C at {t:.0f} s, stopped', size=12, ink='ink')
    t, v = chill[-1]
    p.dot(t, v, c['chill'])
    p.text(p.X(t) + 8, p.Y(v) + 18, f'spark_chill: {v:.1f} °C', size=12, ink='ink')
    p.legend([('spark_chill', c['chill'], 'line'), ('stock firmware', c['stock'], 'line')], y=22 + 0)
    p.save(f'full-load-temp-{theme}.svg')


def load_measured():
    stock = [(float(r['hottest_c']), float(r['fan_rpm_avg']))
             for r in csv.DictReader(open(ROOT / 'results' / 'stock-fan-observations.csv'))]
    stock += [(float(r['max']) / 10, (int(r['rpm0']) + int(r['rpm1'])) / 2)
              for r in csv.DictReader(open(ROOT / 'results' / 'stock-full-load.csv'))]
    chill = []
    for run in ('gpu', 'full', 'backstop'):
        for r in csv.DictReader(open(ROOT / 'results' / 'runs' / f'{run}-samples.csv')):
            if r['phase'] != 'load':
                continue   # cooldown readings: fans held up while the machine cools
            chill.append((float(r['hottest']) / 10, (int(r['rpm0']) + int(r['rpm1'])) / 2))
    forum = [(float(r['hottest_c_high']), float(r['fan_rpm_avg']), r['who'])
             for r in csv.DictReader(open(ROOT / 'results' / 'forum-reports.csv')) if r['kind'] == 'reading']
    return cells(stock), cells(chill), forum


if __name__ == '__main__':
    for old in ('full-load-rpm-light.svg', 'full-load-rpm-dark.svg'):
        (OUT / old).unlink(missing_ok=True)
    stock_m, chill_m, forum = load_measured()
    stock_t, chill_t = full_load_runs()
    for theme, c in THEMES.items():
        policy(theme, c)
        measured(theme, c, stock_m, chill_m, forum)
        temp_timeline(theme, c, stock_t, chill_t)
    print('wrote', sorted(p.name for p in OUT.glob('*.svg')))
