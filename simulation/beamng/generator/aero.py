import numpy as np


def _bracket(grid, value):
    i = int(np.clip(np.searchsorted(grid, value) - 1, 0, len(grid) - 2))
    f = float(np.clip((value - grid[i]) / (grid[i + 1] - grid[i]), 0.0, 1.0))
    return i, f


def nominal_loads(data):
    front = np.asarray(data["front_ride_height_grid_m"], float)
    rear = np.asarray(data["rear_ride_height_grid_m"], float)
    i, x = _bracket(front, float(data["front_left_ride_height_ref_m"][2]))
    j, y = _bracket(rear, float(data["rear_left_ride_height_ref_m"][2]))
    out = {}
    for key in ("drag_table_n", "downforce_table_n", "mx_table_nm", "my_table_nm", "mz_table_nm"):
        t = np.asarray(data[key], float)
        out[key] = float((1 - x) * (1 - y) * t[i, j] + x * (1 - y) * t[i + 1, j]
                         + (1 - x) * y * t[i, j + 1] + x * y * t[i + 1, j + 1])
    return out


def coefficients(car, nodes, force_nodes, moment_ref_x=None):
    """Per-node drag and lift coefficients that give the map's total loads at the design pose.

    moment_ref_x replaces the x of aero_ref_m as the point that the map's My is about.
    """
    data = car.data["aero"]
    loads = nominal_loads(data)
    v2 = float(data["reference_speed_m_per_s"]) ** 2
    drag, lift, my = loads["drag_table_n"], loads["downforce_table_n"], loads["my_table_nm"]
    ref = np.asarray(data["aero_ref_m"], float)
    if moment_ref_x is not None:
        ref[0] = float(moment_ref_x)
    pos = np.array([nodes[n].pos for n in force_nodes])
    mid = 0.5 * (car.axles["front"].points["wc"][0] + car.axles["rear"].points["wc"][0])
    front = [k for k, n in enumerate(force_nodes) if nodes[n].pos[0] > mid]
    rear = [k for k in range(len(force_nodes)) if k not in front]
    share = 1.0 / len(force_nodes)
    zbar = float(np.mean(pos[:, 2]))
    xf = float(np.mean(pos[front, 0]))
    xr = float(np.mean(pos[rear, 0]))
    a = np.array([[1.0, 1.0], [xf - ref[0], xr - ref[0]]])
    b = np.array([lift, my + drag * (zbar - ref[2])])
    lf, lr = np.linalg.solve(a, b)
    per_node = [(lf / len(front) if k in front else lr / len(rear)) / v2 for k in range(len(force_nodes))]
    x_front = float(car.axles["front"].points["wc"][0])
    x_rear = float(car.axles["rear"].points["wc"][0])
    # The map's moment is about aero_ref at ground level, so drag adds nothing there.
    x_cp = float(ref[0] + my / lift)
    front_axle = lift * (x_cp - x_rear) / (x_front - x_rear)
    return {
        "nodes": list(force_nodes),
        "drag_coef": drag / v2,
        "drag_share": [share] * len(force_nodes),
        "lift_coef": per_node,
        "loads_at_reference": loads,
        "reference_speed": float(data["reference_speed_m_per_s"]),
        "front_downforce": float(lf),
        "rear_downforce": float(lr),
        "centre_of_pressure_x": x_cp,
        "front_axle_downforce": float(front_axle),
        "rear_axle_downforce": float(lift - front_axle),
    }


def blend(a, b, share):
    """The coefficients share of the way from balance a to balance b.

    Each force node's lift blends, so the total downforce and the drag stay those of both balances. The axle loads
    and the centre of pressure blend with it, because the total does not change.
    """
    if a["nodes"] != b["nodes"] or a["drag_coef"] != b["drag_coef"]:
        raise ValueError("a blend needs two balances with the same force nodes and drag")

    def mix(x, y):
        return (1.0 - share) * x + share * y

    out = dict(a)
    out["lift_coef"] = [mix(x, y) for x, y in zip(a["lift_coef"], b["lift_coef"], strict=True)]
    for key in ("front_downforce", "rear_downforce", "centre_of_pressure_x", "front_axle_downforce",
                "rear_axle_downforce"):
        out[key] = mix(a[key], b[key])
    return out
