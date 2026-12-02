// Port of the bake-off reference.py (lidar_cone_detector core) to Rust, std only.
use std::collections::{HashMap, VecDeque};
use std::io::{BufWriter, Write};
use std::time::Instant;

struct Params {
    car_x_min: f64,
    car_x_max: f64,
    car_half_width: f64,
    ground_z_min: f64,
    ground_z_max: f64,
    min_range: f64,
    max_range: f64,
    stack_window_sec: f64,
    stack_max_frames: usize,
    cluster_radius: f64,
    min_cluster_points: usize,
    max_cluster_points: f64,
    max_cluster_extent: f64,
    dedup_radius: f64,
}

fn load_params(path: &str) -> Params {
    let text = std::fs::read_to_string(path).expect("read params");
    let mut map = HashMap::new();
    for line in text.lines() {
        let mut it = line.split_whitespace();
        if let (Some(k), Some(v)) = (it.next(), it.next()) {
            map.insert(k.to_string(), v.parse::<f64>().expect("param value"));
        }
    }
    let g = |k: &str| *map.get(k).unwrap_or_else(|| panic!("missing param {k}"));
    Params {
        car_x_min: g("car_x_min"),
        car_x_max: g("car_x_max"),
        car_half_width: g("car_half_width"),
        ground_z_min: g("ground_z_min"),
        ground_z_max: g("ground_z_max"),
        min_range: g("min_range"),
        max_range: g("max_range"),
        stack_window_sec: g("stack_window_sec"),
        stack_max_frames: g("stack_max_frames") as usize,
        cluster_radius: g("cluster_radius"),
        min_cluster_points: g("min_cluster_points") as usize,
        max_cluster_points: g("max_cluster_points"),
        max_cluster_extent: g("max_cluster_extent"),
        dedup_radius: g("dedup_radius"),
    }
}

struct Scan {
    stamp: i64,
    offset: usize,
    n: usize,
    s2b: [f64; 16],
    b2m: [f64; 16],
}

fn load_dataset(dir: &str) -> (Vec<Scan>, Vec<f32>) {
    let bytes = std::fs::read(format!("{dir}/points.bin")).expect("read points.bin");
    let pts: Vec<f32> = bytes
        .chunks_exact(4)
        .map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]]))
        .collect();
    let text = std::fs::read_to_string(format!("{dir}/scans.txt")).expect("read scans.txt");
    let mut scans = Vec::new();
    let mut offset = 0usize;
    for line in text.lines() {
        let f: Vec<&str> = line.split_whitespace().collect();
        if f.is_empty() {
            continue;
        }
        let stamp: i64 = f[0].parse().expect("stamp");
        let n: usize = f[1].parse().expect("n");
        let mut s2b = [0.0; 16];
        let mut b2m = [0.0; 16];
        for k in 0..16 {
            s2b[k] = f[2 + k].parse().expect("s2b");
            b2m[k] = f[18 + k].parse().expect("b2m");
        }
        scans.push(Scan { stamp, offset, n, s2b, b2m });
        offset += n;
    }
    assert_eq!(offset * 3, pts.len(), "points.bin size mismatch");
    (scans, pts)
}

fn next_up(v: f64) -> f64 {
    if v < 0.0 {
        -f64::from_bits((-v).to_bits() - 1)
    } else if v == 0.0 {
        f64::from_bits(1)
    } else {
        f64::from_bits(v.to_bits() + 1)
    }
}

fn next_down(v: f64) -> f64 {
    -next_up(-v)
}

/// Largest t with sqrt(t) <= m, so `sqrt(d2) > m` is exactly `d2 > t` (sqrt is correctly
/// rounded and monotone).
fn sq_floor(m: f64) -> f64 {
    if m < 0.0 {
        return f64::NEG_INFINITY;
    }
    let mut t = m * m;
    while t > 0.0 && t.sqrt() > m {
        t = next_down(t);
    }
    while next_up(t).sqrt() <= m {
        t = next_up(t);
    }
    t
}

/// Smallest u with sqrt(u) >= m, so `sqrt(d2) < m` is exactly `d2 < u`.
fn sq_ceil(m: f64) -> f64 {
    if m <= 0.0 {
        return if m == 0.0 { 0.0 } else { f64::NEG_INFINITY };
    }
    let mut u = m * m;
    while u.sqrt() < m {
        u = next_up(u);
    }
    while u > 0.0 && next_down(u).sqrt() >= m {
        u = next_down(u);
    }
    u
}

#[inline]
fn find(parent: &mut [u32], mut x: u32) -> u32 {
    loop {
        let p = parent[x as usize];
        if p == x {
            return x;
        }
        let gp = parent[p as usize];
        parent[x as usize] = gp;
        x = gp;
    }
}

const NONE: u32 = u32::MAX;
// Neighbour offsets (forward half of the 5x5 block). The first NEAR are probed in their
// own pass, so most far cell pairs are already joined by then and cost one find.
const NEAR: usize = 4;
const OFFS: [(i64, i64); 12] = [
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
    (0, 2),
    (1, -2),
    (1, 2),
    (2, -2),
    (2, -1),
    (2, 0),
    (2, 1),
    (2, 2),
];
const DENSE_LIMIT: u64 = 1 << 24;

struct LinkCtx<'a> {
    bbox: &'a [BBox],
    cstart: &'a [u32],
    sx: &'a [f64],
    sy: &'a [f64],
    r2: f64,
}

impl LinkCtx<'_> {
    /// Whether any point pair between cells c and o is within r. Rounding is monotone,
    /// so box bounds hold for every computed pair distance.
    #[inline]
    fn linked(&self, c: usize, o: usize) -> bool {
        let r2 = self.r2;
        let a = &self.bbox[c];
        let b = &self.bbox[o];
        let gx = (b[0] - a[1]).max(a[0] - b[1]).max(0.0);
        let gy = (b[2] - a[3]).max(a[2] - b[3]).max(0.0);
        if gx * gx + gy * gy > r2 {
            return false;
        }
        let ex = (b[1] - a[0]).max(a[1] - b[0]);
        let ey = (b[3] - a[2]).max(a[3] - b[2]);
        if ex * ex + ey * ey <= r2 {
            return true;
        }
        let (sx, sy) = (self.sx, self.sy);
        let (os, oe) = (self.cstart[o] as usize, self.cstart[o + 1] as usize);
        for i in self.cstart[c] as usize..self.cstart[c + 1] as usize {
            let (x, y) = (sx[i], sy[i]);
            let gx = (b[0] - x).max(x - b[1]).max(0.0);
            let gy = (b[2] - y).max(y - b[3]).max(0.0);
            if gx * gx + gy * gy > r2 {
                continue;
            }
            for j in os..oe {
                let dx = x - sx[j];
                let dy = y - sy[j];
                if dx * dx + dy * dy <= r2 {
                    return true;
                }
            }
        }
        false
    }
}

/// Union-find over cells; `nb(c, k)` is the cell at offset OFFS[k] from c, or NONE.
/// Roots are always the smallest id in their set, so parent[c] <= c.
fn link_cells<F: Fn(usize, usize) -> u32>(ncell: usize, parent: &mut [u32], ctx: &LinkCtx, nb: F) {
    for (lo, hi) in [(0, NEAR), (NEAR, OFFS.len())] {
        for c in 0..ncell {
            let mut ra = find(parent, c as u32);
            for k in lo..hi {
                let o = nb(c, k);
                if o == NONE {
                    continue;
                }
                let rb = find(parent, o);
                if ra == rb {
                    continue;
                }
                if ctx.linked(c, o as usize) {
                    if ra < rb {
                        parent[rb as usize] = ra;
                    } else {
                        parent[ra as usize] = rb;
                        ra = rb;
                    }
                }
            }
        }
        // Ascending order sees each parent already flattened, so one pass suffices.
        for c in 0..ncell {
            parent[c] = parent[parent[c] as usize];
        }
    }
}

type BBox = [f64; 4]; // min x, max x, min y, max y
const EMPTY_BOX: BBox = [f64::INFINITY, f64::NEG_INFINITY, f64::INFINITY, f64::NEG_INFINITY];

#[inline]
fn grow(b: &mut BBox, x: f64, y: f64) {
    if x < b[0] {
        b[0] = x;
    }
    if x > b[1] {
        b[1] = x;
    }
    if y < b[2] {
        b[2] = y;
    }
    if y > b[3] {
        b[3] = y;
    }
}

#[inline]
fn merge(b: &mut BBox, o: &BBox) {
    if o[0] < b[0] {
        b[0] = o[0];
    }
    if o[1] > b[1] {
        b[1] = o[1];
    }
    if o[2] < b[2] {
        b[2] = o[2];
    }
    if o[3] > b[3] {
        b[3] = o[3];
    }
}

/// Connected components of the radius graph. Cells have side just under r/sqrt(2), so
/// every pair inside a cell is linked and components are built over cells: a union-find
/// over the 5x5 neighbourhood, decided by bounding boxes where possible.
#[derive(Default)]
struct Clusterer {
    grid: Vec<u32>,
    hm: HashMap<(i64, i64), u32>,
    cell_of: Vec<u32>,
    cpos: Vec<(i64, i64)>,
    gidx: Vec<u32>,
    cnt: Vec<u32>,
    bbox: Vec<BBox>,
    cstart: Vec<u32>,
    fill: Vec<u32>,
    sx: Vec<f64>,
    sy: Vec<f64>,
    parent: Vec<u32>,
    acc: Vec<u32>,
    sums: Vec<[f64; 3]>,
}

impl Clusterer {
    fn detect(&mut self, xy: &[[f64; 2]], all: &BBox, p: &Params, dets: &mut Vec<[f64; 2]>) {
        dets.clear();
        let n = xy.len();
        let min_pts = p.min_cluster_points;
        if n < min_pts || n == 0 {
            return;
        }
        let r = p.cluster_radius;
        let r2 = r * r;
        let (minx, miny) = (all[0], all[2]);
        // Margin keeps the cell diagonal strictly below r despite rounding.
        let side = r * std::f64::consts::FRAC_1_SQRT_2 * (1.0 - 1e-9);
        let inv = 1.0 / side;
        let nx = ((all[1] - minx) * inv) as i64 + 1;
        let ny = ((all[3] - miny) * inv) as i64 + 1;
        // Dense grid with a 2-cell empty border, so neighbour probes need no bounds checks.
        let w = ny + 4;
        let dense = ((nx + 4) as u64) * (w as u64) <= DENSE_LIMIT;
        if dense && self.grid.len() < ((nx + 4) * w) as usize {
            self.grid.resize(((nx + 4) * w) as usize, NONE);
        }
        self.hm.clear();
        self.cpos.clear();
        self.gidx.clear();
        self.cnt.clear();
        self.cell_of.resize(n, 0);
        // Cell ids are handed out in order of each cell's smallest point index.
        for (i, q) in xy.iter().enumerate() {
            let (x, y) = (q[0], q[1]);
            let ix = (((x - minx) * inv) as i64).min(nx - 1);
            let iy = (((y - miny) * inv) as i64).min(ny - 1);
            let id = if dense {
                let g = ((ix + 2) * w + iy + 2) as usize;
                let v = self.grid[g];
                if v == NONE {
                    let v = self.cnt.len() as u32;
                    self.grid[g] = v;
                    self.gidx.push(g as u32);
                    self.cnt.push(0);
                    v
                } else {
                    v
                }
            } else {
                let next = self.cnt.len() as u32;
                let v = *self.hm.entry((ix, iy)).or_insert(next);
                if v == next {
                    self.cpos.push((ix, iy));
                    self.cnt.push(0);
                }
                v
            };
            self.cell_of[i] = id;
            self.cnt[id as usize] += 1;
        }
        let ncell = self.cnt.len();

        // Counting sort of the points by cell, for the point-pair checks.
        self.cstart.clear();
        self.cstart.push(0);
        let mut acc = 0u32;
        for &c in &self.cnt {
            acc += c;
            self.cstart.push(acc);
        }
        self.fill.clear();
        self.fill.extend_from_slice(&self.cstart[..ncell]);
        self.sx.resize(n, 0.0);
        self.sy.resize(n, 0.0);
        for (i, q) in xy.iter().enumerate() {
            let c = self.cell_of[i] as usize;
            let pos = self.fill[c] as usize;
            self.fill[c] += 1;
            self.sx[pos] = q[0];
            self.sy[pos] = q[1];
        }
        self.bbox.clear();
        for c in 0..ncell {
            let (s, e) = (self.cstart[c] as usize, self.cstart[c + 1] as usize);
            let (xs, ys) = (&self.sx[s..e], &self.sy[s..e]);
            let (mut x0, mut x1, mut y0, mut y1) = (xs[0], xs[0], ys[0], ys[0]);
            for (&x, &y) in xs.iter().zip(ys) {
                x0 = if x < x0 { x } else { x0 };
                x1 = if x > x1 { x } else { x1 };
                y0 = if y < y0 { y } else { y0 };
                y1 = if y > y1 { y } else { y1 };
            }
            self.bbox.push([x0, x1, y0, y1]);
        }

        self.parent.clear();
        self.parent.extend(0..ncell as u32);
        let ctx = LinkCtx { bbox: &self.bbox, cstart: &self.cstart, sx: &self.sx, sy: &self.sy, r2 };
        if dense {
            let grid = &self.grid;
            let gidx = &self.gidx;
            let offs: [isize; 12] = OFFS.map(|(dx, dy)| (dx * w + dy) as isize);
            link_cells(ncell, &mut self.parent, &ctx, |c, k| {
                grid[(gidx[c] as isize + offs[k]) as usize]
            });
            for &g in &self.gidx {
                self.grid[g as usize] = NONE;
            }
        } else {
            let hm = &self.hm;
            let cpos = &self.cpos;
            link_cells(ncell, &mut self.parent, &ctx, |c, k| {
                let (ix, iy) = cpos[c];
                let (dx, dy) = OFFS[k];
                *hm.get(&(ix + dx, iy + dy)).unwrap_or(&NONE)
            });
        }

        // Roots are each component's smallest cell id, i.e. its smallest point index, so
        // walking roots in id order gives the reference's component order. Size and
        // extent come exactly from the cells; only accepted components need the points.
        for c in 0..ncell {
            let root = find(&mut self.parent, c as u32) as usize;
            self.parent[c] = root as u32;
            if root != c {
                self.cnt[root] += self.cnt[c];
                let b = self.bbox[c];
                merge(&mut self.bbox[root], &b);
            }
        }
        self.acc.clear();
        self.acc.resize(ncell, NONE);
        self.sums.clear();
        for c in 0..ncell {
            let root = self.parent[c] as usize;
            if root == c {
                let k = self.cnt[c];
                let b = &self.bbox[c];
                if k as usize >= min_pts
                    && !(k as f64 > p.max_cluster_points)
                    && !(b[1] - b[0] > p.max_cluster_extent || b[3] - b[2] > p.max_cluster_extent)
                {
                    self.acc[c] = self.sums.len() as u32;
                    self.sums.push([0.0, 0.0, k as f64]);
                }
            } else {
                self.acc[c] = self.acc[root];
            }
        }
        if !self.sums.is_empty() {
            for (i, q) in xy.iter().enumerate() {
                let d = self.acc[self.cell_of[i] as usize];
                if d != NONE {
                    let s = &mut self.sums[d as usize];
                    s[0] += q[0];
                    s[1] += q[1];
                }
            }
            for s in &self.sums {
                dets.push([s[0] / s[2], s[1] / s[2]]);
            }
        }
    }
}

fn update_cone_map(
    dets: &[[f64; 2]],
    cone_map: &mut Vec<[f64; 3]>,
    radius: f64,
    cands: &mut Vec<(f64, u32, u32)>,
    md: &mut Vec<bool>,
    mc: &mut Vec<bool>,
) {
    let r2 = radius * radius;
    cands.clear();
    for (di, d) in dets.iter().enumerate() {
        for (ci, e) in cone_map.iter().enumerate() {
            let dx = d[0] - e[0];
            let dy = d[1] - e[1];
            let d2 = dx * dx + dy * dy;
            if d2 < r2 {
                cands.push((d2, di as u32, ci as u32));
            }
        }
    }
    cands.sort_unstable_by(|a, b| {
        a.0.partial_cmp(&b.0)
            .unwrap()
            .then(a.1.cmp(&b.1))
            .then(a.2.cmp(&b.2))
    });
    md.clear();
    md.resize(dets.len(), false);
    mc.clear();
    mc.resize(cone_map.len(), false);
    for &(_, di, ci) in cands.iter() {
        let (di, ci) = (di as usize, ci as usize);
        if md[di] || mc[ci] {
            continue;
        }
        let d = dets[di];
        let e = &mut cone_map[ci];
        let count = e[2];
        e[0] = (e[0] * count + d[0]) / (count + 1.0);
        e[1] = (e[1] * count + d[1]) / (count + 1.0);
        e[2] = count + 1.0;
        md[di] = true;
        mc[ci] = true;
    }
    for (di, d) in dets.iter().enumerate() {
        if !md[di] {
            cone_map.push([d[0], d[1], 1.0]);
        }
    }
}

struct Frame {
    stamp: i64,
    pts: Vec<[f64; 2]>,
    bbox: BBox,
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 4 {
        eprintln!("usage: conedet DATASET_DIR PARAMS_TXT OUT_TXT");
        std::process::exit(2);
    }
    let (scans, pts) = load_dataset(&args[1]);
    let p = load_params(&args[2]);

    let mut history: VecDeque<Frame> = VecDeque::new();
    let mut spare: Vec<Vec<[f64; 2]>> = Vec::new();
    let mut last_ns: Option<i64> = None;
    let mut cone_map: Vec<[f64; 3]> = Vec::new();
    let mut clusterer = Clusterer::default();
    let mut stacked: Vec<[f64; 2]> = Vec::new();
    let mut dets: Vec<[f64; 2]> = Vec::new();
    let mut cands = Vec::new();
    let (mut md, mut mc) = (Vec::new(), Vec::new());
    let mut out_dets: Vec<[f64; 2]> = Vec::new();
    let mut out_map: Vec<[f64; 3]> = Vec::new();
    let mut counts: Vec<(usize, usize)> = Vec::with_capacity(scans.len());
    let window_ns = (p.stack_window_sec * 1e9) as i64;
    let range_lo = sq_floor(p.min_range);
    let range_hi = sq_ceil(p.max_range);

    let t0 = Instant::now();
    for scan in &scans {
        let s = &scan.s2b;
        let b = &scan.b2m;
        let raw = &pts[scan.offset * 3..(scan.offset + scan.n) * 3];
        let mut mapped = spare.pop().unwrap_or_default();
        mapped.clear();
        let mut fb = EMPTY_BOX;
        for q in raw.chunks_exact(3) {
            let (px, py, pz) = (q[0] as f64, q[1] as f64, q[2] as f64);
            let z = s[8] * px + s[9] * py + s[10] * pz + s[11];
            if !(z > p.ground_z_min && z < p.ground_z_max) {
                continue;
            }
            let x = s[0] * px + s[1] * py + s[2] * pz + s[3];
            let y = s[4] * px + s[5] * py + s[6] * pz + s[7];
            if x > p.car_x_min && x < p.car_x_max && y > -p.car_half_width && y < p.car_half_width {
                continue;
            }
            let dx = x - s[3];
            let dy = y - s[7];
            let d2 = dx * dx + dy * dy;
            if !(d2 > range_lo && d2 < range_hi) {
                continue;
            }
            let mx = b[0] * x + b[1] * y + b[2] * z + b[3];
            let my = b[4] * x + b[5] * y + b[6] * z + b[7];
            grow(&mut fb, mx, my);
            mapped.push([mx, my]);
        }

        if let Some(last) = last_ns {
            if scan.stamp < last {
                spare.extend(history.drain(..).map(|f| f.pts));
                cone_map.clear();
            }
        }
        if last_ns == Some(scan.stamp) {
            if let Some(f) = history.pop_back() {
                spare.push(f.pts);
            }
        }
        last_ns = Some(scan.stamp);
        history.push_back(Frame { stamp: scan.stamp, pts: mapped, bbox: fb });
        if history.len() > p.stack_max_frames {
            spare.push(history.pop_front().unwrap().pts);
        }
        let oldest = scan.stamp - window_ns;
        while history.len() > 1 && history.front().unwrap().stamp <= oldest {
            spare.push(history.pop_front().unwrap().pts);
        }
        stacked.clear();
        let mut all = EMPTY_BOX;
        for f in &history {
            stacked.extend_from_slice(&f.pts);
            merge(&mut all, &f.bbox);
        }

        clusterer.detect(&stacked, &all, &p, &mut dets);
        update_cone_map(&dets, &mut cone_map, p.dedup_radius, &mut cands, &mut md, &mut mc);
        out_dets.extend_from_slice(&dets);
        out_map.extend_from_slice(&cone_map);
        counts.push((dets.len(), cone_map.len()));
    }
    let elapsed = t0.elapsed().as_nanos();

    let f = std::fs::File::create(&args[3]).expect("create output");
    let mut w = BufWriter::with_capacity(1 << 20, f);
    let (mut di, mut mi) = (0usize, 0usize);
    for (i, &(nd, nm)) in counts.iter().enumerate() {
        writeln!(w, "scan {i} {nd} {nm}").unwrap();
        for d in &out_dets[di..di + nd] {
            writeln!(w, "d {:?} {:?}", d[0], d[1]).unwrap();
        }
        for m in &out_map[mi..mi + nm] {
            writeln!(w, "m {:?} {:?} {}", m[0], m[1], m[2] as i64).unwrap();
        }
        di += nd;
        mi += nm;
    }
    w.flush().unwrap();
    eprintln!("PROCESS_NS {elapsed}");
}
