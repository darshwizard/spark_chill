#!/usr/bin/env python3
"""Regenerate the README charts (docs/img/*.svg, light + dark) from results/.
No dependencies. Run from the repo root: python3 tools/make_charts.py"""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'docs' / 'img'
THEMES = {
    'light': dict(surface='#ffffff', ink='#191919', ink2='#666666', grid='#e7e7e7', axis='#c2c2c2',
                  chill='#257de0', stock='#f47230'),
    'dark': dict(surface='#191919', ink='#efefef', ink2='#9c9c9c', grid='#303030', axis='#474747',
                 chill='#338ced', stock='#e76624'),
}
FONT = "font-family='-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif'"
W, H = 760, 340
L, R, T, B = 64, 150, 56, 48   # plot margins (right margin holds direct labels)


class Plot:
    def __init__(self, c, title, subtitle, x0, x1, y0, y1):
        self.c, self.x0, self.x1, self.y0, self.y1 = c, x0, x1, y0, y1
        self.parts = [f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {W} {H}' width='{W}' height='{H}' {FONT}>",
                      f"<rect width='{W}' height='{H}' rx='8' fill='{c['surface']}'/>",
                      f"<text x='{L}' y='24' font-size='15' font-weight='600' fill='{c['ink']}'>{title}</text>",
                      f"<text x='{L}' y='42' font-size='12' fill='{c['ink2']}'>{subtitle}</text>"]

    def X(self, v):
        return L + (v - self.x0) / (self.x1 - self.x0) * (W - L - R)

    def Y(self, v):
        return H - B - (v - self.y0) / (self.y1 - self.y0) * (H - T - B)

    def grid(self, xticks, yticks, xfmt, yfmt, xtitle, ytitle):
        c, p = self.c, self.parts
        for v in yticks:
            y = self.Y(v)
            p.append(f"<line x1='{L}' x2='{W - R}' y1='{y:.1f}' y2='{y:.1f}' stroke='{c['grid']}' stroke-width='1'/>")
            p.append(f"<text x='{L - 8}' y='{y + 4:.1f}' font-size='11' text-anchor='end' fill='{c['ink2']}'>{yfmt(v)}</text>")
        p.append(f"<line x1='{L}' x2='{W - R}' y1='{H - B}' y2='{H - B}' stroke='{c['axis']}' stroke-width='1'/>")
        for v in xticks:
            p.append(f"<text x='{self.X(v):.1f}' y='{H - B + 16}' font-size='11' text-anchor='middle' fill='{c['ink2']}'>{xfmt(v)}</text>")
        p.append(f"<text x='{(L + W - R) / 2}' y='{H - 8}' font-size='11' text-anchor='middle' fill='{c['ink2']}'>{xtitle}</text>")
        p.append(f"<text transform='translate(14 {(T + H - B) / 2}) rotate(-90)' font-size='11' text-anchor='middle' fill='{c['ink2']}'>{ytitle}</text>")

    def line(self, pts, color, step=False):
        d, prev = [], None
        for x, y in pts:
            if step and prev is not None:
                d.append(f"L{self.X(x):.1f},{self.Y(prev):.1f}")
            d.append(('M' if not d else 'L') + f"{self.X(x):.1f},{self.Y(y):.1f}")
            prev = y
        self.parts.append(f"<path d='{' '.join(d)}' fill='none' stroke='{color}' stroke-width='2' stroke-linejoin='round' stroke-linecap='round'/>")

    def label(self, x, y, text, color, dy=4, anchor='start'):
        # identity marker in series color, text in ink (never colored text)
        px, py = self.X(x), self.Y(y)
        self.parts.append(f"<circle cx='{px:.1f}' cy='{py:.1f}' r='4' fill='{color}' stroke='{self.c['surface']}' stroke-width='2'/>")
        tx = px + 8 if anchor == 'start' else px - 8
        self.parts.append(f"<text x='{tx:.1f}' y='{py + dy:.1f}' font-size='12' text-anchor='{anchor}' fill='{self.c['ink']}'>{text}</text>")

    def hline(self, v, text):
        y = self.Y(v)
        self.parts.append(f"<line x1='{L}' x2='{W - R}' y1='{y:.1f}' y2='{y:.1f}' stroke='{self.c['ink2']}' stroke-width='1' stroke-dasharray='4 4'/>")
        self.parts.append(f"<text x='{W - R + 6}' y='{y + 4:.1f}' font-size='11' fill='{self.c['ink2']}'>{text}</text>")

    def legend(self, items):
        x = W - R - 10
        for text, color in reversed(items):
            w = 7 * len(text) + 22
            x -= w
            self.parts.append(f"<rect x='{x}' y='{18}' width='12' height='3' rx='1.5' fill='{color}'/>")
            self.parts.append(f"<text x='{x + 17}' y='{24}' font-size='12' fill='{self.c['ink2']}'>{text}</text>")

    def save(self, name):
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / name).write_text('\n'.join(self.parts + ['</svg>']) + '\n')


def policy(theme, c):
    p = Plot(c, 'Fan speed vs. temperature', 'Fan duty requested at each hottest-sensor temperature',
             40, 90, 0, 100)
    p.grid(range(40, 91, 10), range(0, 101, 25), lambda v: f'{v} °C', lambda v: f'{v}%',
           'Hottest sensor temperature', 'Fan duty')
    stock = [(40, 30), (81, 40), (90, 40)]
    chill = [(40, 30), (50, 40), (60, 54), (68, 75), (75, 100), (90, 100)]
    p.line(stock, c['stock'], step=True)
    p.line(chill, c['chill'], step=True)
    p.label(90, 100, 'spark_chill: 100%', c['chill'])
    p.label(90, 40, 'stock firmware: 40%', c['stock'])
    for x, y, t in ((50, 40, '40%'), (60, 54, '54%'), (68, 75, '75%')):
        p.parts.append(f"<text x='{p.X(x) + 4:.1f}' y='{p.Y(y) - 6:.1f}' font-size='11' fill='{c['ink2']}'>{t}</text>")
    p.parts.append(f"<text x='{p.X(41):.1f}' y='{p.Y(30) - 6:.1f}' font-size='11' fill='{c['ink2']}'>both 30%</text>")
    p.legend([('spark_chill', c['chill']), ('stock', c['stock'])])
    p.save(f'fan-policy-{theme}.svg')


def runs():
    stock = [(float(r['t']), float(r['max']) / 10, (int(r['rpm0']) + int(r['rpm1'])) / 2)
             for r in csv.DictReader(open(ROOT / 'results' / 'stock-full-load.csv'))]
    chill = [(float(r['t']), float(r['hottest']) / 10, (int(r['rpm0']) + int(r['rpm1'])) / 2)
             for r in csv.DictReader(open(ROOT / 'results' / 'runs' / 'full-samples.csv')) if r['phase'] == 'load']
    # The load processes exited at ~576 s (they started a few seconds before sampling); drop the tail.
    chill = [row for row in chill if row[0] <= 576]
    return stock, chill


def temp_timeline(theme, c, stock, chill):
    p = Plot(c, 'Full CPU + GPU load: hottest sensor', 'Synthetic full load, room 25.6 °C',
             0, 600, 50, 90)
    p.grid(range(0, 601, 120), range(50, 91, 10), lambda v: f'{v // 60} min', lambda v: f'{v} °C',
           'Time under load', 'Temperature')
    p.hline(85, 'throttle starts')
    p.line([(t, v) for t, v, _ in chill], c['chill'])
    p.line([(t, v) for t, v, _ in stock], c['stock'])
    t, v, _ = stock[-1]
    p.label(t, v, f'stock: {v:.1f} °C at {t:.0f} s, stopped', c['stock'], dy=-8)
    t, v, _ = chill[-1]
    p.label(t, v, f'spark_chill: {v:.1f} °C', c['chill'], dy=18)
    p.legend([('spark_chill', c['chill']), ('stock', c['stock'])])
    p.save(f'full-load-temp-{theme}.svg')


def rpm_timeline(theme, c, stock, chill):
    p = Plot(c, 'Full CPU + GPU load: fan speed', 'Average of both fans, same runs',
             0, 600, 0, 5000)
    p.grid(range(0, 601, 120), range(0, 5001, 1000), lambda v: f'{v // 60} min', lambda v: f'{v:,}',
           'Time under load', 'Fan speed (RPM)')
    p.line([(t, r) for t, _, r in chill], c['chill'])
    p.line([(t, r) for t, _, r in stock], c['stock'])
    t, _, r = chill[-1]
    p.label(t, r, f'spark_chill: {r:,.0f} RPM', c['chill'])
    t, _, r = stock[-1]
    p.label(t, r, f'stock: {r:,.0f} RPM', c['stock'], dy=16)
    p.legend([('spark_chill', c['chill']), ('stock', c['stock'])])
    p.save(f'full-load-rpm-{theme}.svg')


if __name__ == '__main__':
    stock, chill = runs()
    for theme, c in THEMES.items():
        policy(theme, c)
        temp_timeline(theme, c, stock, chill)
        rpm_timeline(theme, c, stock, chill)
    print('wrote', sorted(p.name for p in OUT.glob('*.svg')))
