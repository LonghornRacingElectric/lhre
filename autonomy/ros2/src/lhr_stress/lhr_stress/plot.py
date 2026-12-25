"""A picture of one run: the course, the driven line, and the last seconds close up."""

import math

from lhr_stress.faults import describe
import numpy as np

COLORS = {'blue': '#1f6fd0', 'yellow': '#e0a800', 'orange_large': '#e8590c',
          'orange_small': '#ff922b'}


def _draw(axes, trace, size):
    truth = np.array(trace['truth'])
    for side in ('left', 'right'):
        line = np.array(trace[side] + trace[side][:1] * trace['closed'])
        axes.plot(line[:, 0], line[:, 1], color='#d0d0d0', lw=1, zorder=1)
    cones = np.array(trace['cones'])
    for kind, color in COLORS.items():
        chosen = [i for i, name in enumerate(trace['kinds'])
                  if name == kind and i not in trace['missing']]
        axes.scatter(*cones[chosen].T, s=size, color=color, zorder=3)
    for i in trace['missing']:
        axes.scatter(*cones[i], s=5 * size, marker='x', color='#d6336c', zorder=6,
                     label='cone that the LiDAR does not see')
    for i in trace['wrong']:
        axes.scatter(*cones[i], s=6 * size, facecolors='none', edgecolors='#d6336c', zorder=6,
                     label='cone with the wrong color')
    spare = np.array(trace['spare']).reshape(-1, 2)
    if len(spare):
        axes.scatter(*spare.T, s=2 * size, marker='s', color='#ae3ec9', zorder=5,
                     label='cone that is not part of the lane')
    all_cones = np.vstack([cones, spare])
    if trace['hits']:
        axes.scatter(*all_cones[trace['hits']].T, s=8 * size, facecolors='none',
                     edgecolors='black', zorder=7, label='cone that the car hit')
    axes.plot(truth[:, 0], truth[:, 1], color='#2b8a3e', lw=2, zorder=4, label='driven line')
    axes.set_aspect('equal')


def draw(result, path):
    """Write a PNG of a result that has a trace."""
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot as plt
    trace = result['trace']
    truth = np.array(trace['truth'])
    figure = plt.figure(figsize=(15, 8.5), layout='constrained')
    grid = figure.add_gridspec(3, 2)
    whole, close = figure.add_subplot(grid[:2, 0]), figure.add_subplot(grid[:2, 1])
    speed = figure.add_subplot(grid[2, :])
    _draw(whole, trace, 6)
    x, y, yaw = truth[-1]
    whole.plot(0, 0, marker='>', color='black', ms=9, zorder=8, label='start')
    whole.plot(x, y, marker='*', color='#c92a2a', ms=15, zorder=8, label='end')
    whole.set_title('Whole course')
    _draw(close, trace, 26)
    marks = np.array([point[1:] for point in trace['map']]).reshape(-1, 2)
    if len(marks):
        close.scatter(*marks.T, s=90, marker='+', color='#495057', zorder=5,
                      label='cone in the map of the car')
    recent = [points for _, points in trace['paths'][-60:] if points][::4]
    for k, points in enumerate(recent):
        points = np.array(points)
        close.plot(points[:, 0], points[:, 1], color='#7048e8', zorder=4,
                   alpha=0.15 + 0.6 * (k + 1) / len(recent), lw=1.2,
                   label='paths of the last 12 s' if k + 1 == len(recent) else None)
    c, s = math.cos(yaw), math.sin(yaw)
    body = np.array([(-0.6, -0.7), (2.4, -0.7), (2.4, 0.7), (-0.6, 0.7), (-0.6, -0.7)])
    body = body @ np.array([[c, s], [-s, c]]) + (x, y)
    close.plot(body[:, 0], body[:, 1], color='black', lw=1.5, zorder=8)
    close.set_xlim(x - 14, x + 14)
    close.set_ylim(y - 14, y + 14)
    close.set_title('The last seconds')
    rows = np.array(trace['speed'])
    speed.plot(rows[:, 0], rows[:, 2], color='#7048e8', lw=1, label='speed command, m/s')
    speed.plot(rows[:, 0], rows[:, 1], color='#2b8a3e', lw=1.5, label='speed, m/s')
    speed.plot(rows[:, 0], rows[:, 3], color='#c92a2a', lw=1, label='cross-track error, m')
    speed.set_xlabel('time, s')
    speed.set_ylim(-3, 6)
    speed.grid(alpha=0.3)
    for axes in (whole, close, speed):
        handles = dict(zip(*reversed(axes.get_legend_handles_labels())))
        axes.legend(handles.values(), handles.keys(), fontsize=8, loc='best')
    figure.suptitle(
        f'Seed {result["seed"]}, {result["course"]}: {result["outcome"]} ({result["why"]}) '
        f'after {result["progress_m"]:.0f} m of {result["length_m"]:.0f} m\n'
        f'{describe(result["faults"])}')
    figure.savefig(path, dpi=90)
    plt.close(figure)
