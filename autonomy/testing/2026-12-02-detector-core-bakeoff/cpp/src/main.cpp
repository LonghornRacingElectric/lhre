// LiDAR cone detector core, C++ port of kit/reference.py.
//   detector DATASET_DIR PARAMS_TXT OUT_TXT
// Writes OUT_TXT and prints "PROCESS_NS <n>" (processing loop only) to stderr.
#include <algorithm>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <limits>
#include <string>
#include <unordered_map>
#include <vector>

namespace {

[[noreturn]] void die(const std::string& msg) {
    std::fprintf(stderr, "error: %s\n", msg.c_str());
    std::exit(1);
}

std::string read_file(const std::string& path) {
    FILE* f = std::fopen(path.c_str(), "rb");
    if (!f) die("cannot open " + path);
    std::fseek(f, 0, SEEK_END);
    long size = std::ftell(f);
    std::fseek(f, 0, SEEK_SET);
    std::string buf(static_cast<size_t>(size), '\0');
    if (size > 0 && std::fread(&buf[0], 1, buf.size(), f) != buf.size()) die("short read " + path);
    std::fclose(f);
    return buf;
}

struct Params {
    double car_x_min, car_x_max, car_half_width;
    double ground_z_min, ground_z_max;
    double min_range, max_range;
    double stack_window_sec;
    int64_t stack_max_frames;
    double cluster_radius;
    int64_t min_cluster_points, max_cluster_points;
    double max_cluster_extent;
    double dedup_radius;
};

Params load_params(const std::string& path) {
    std::string text = read_file(path);
    std::unordered_map<std::string, double> kv;
    const char* p = text.c_str();
    char key[128];
    double value;
    int consumed;
    while (std::sscanf(p, " %127s %lf%n", key, &value, &consumed) == 2) {
        kv[key] = value;
        p += consumed;
    }
    auto get = [&](const char* k) {
        auto it = kv.find(k);
        if (it == kv.end()) die(std::string("missing param ") + k);
        return it->second;
    };
    Params prm;
    prm.car_x_min = get("car_x_min");
    prm.car_x_max = get("car_x_max");
    prm.car_half_width = get("car_half_width");
    prm.ground_z_min = get("ground_z_min");
    prm.ground_z_max = get("ground_z_max");
    prm.min_range = get("min_range");
    prm.max_range = get("max_range");
    prm.stack_window_sec = get("stack_window_sec");
    prm.stack_max_frames = static_cast<int64_t>(get("stack_max_frames"));
    prm.cluster_radius = get("cluster_radius");
    prm.min_cluster_points = static_cast<int64_t>(get("min_cluster_points"));
    prm.max_cluster_points = static_cast<int64_t>(get("max_cluster_points"));
    prm.max_cluster_extent = get("max_cluster_extent");
    prm.dedup_radius = get("dedup_radius");
    return prm;
}

struct Scan {
    int64_t stamp;
    size_t n;
    size_t offset;  // in points
    double s2b[16];
    double b2m[16];
};

std::vector<Scan> load_scans(const std::string& path) {
    std::string text = read_file(path);
    std::vector<Scan> scans;
    const char* p = text.c_str();
    const char* end = p + text.size();
    size_t offset = 0;
    while (true) {
        while (p < end && (*p == ' ' || *p == '\n' || *p == '\r' || *p == '\t')) ++p;
        if (p >= end) break;
        Scan s;
        char* q;
        s.stamp = std::strtoll(p, &q, 10);
        p = q;
        s.n = static_cast<size_t>(std::strtoll(p, &q, 10));
        p = q;
        for (double& v : s.s2b) { v = std::strtod(p, &q); p = q; }
        for (double& v : s.b2m) { v = std::strtod(p, &q); p = q; }
        s.offset = offset;
        offset += s.n;
        scans.push_back(s);
    }
    return scans;
}

// Largest s with sqrt(s) <= m, so "sqrt(s) > m" is exactly "s > result".
// Lets the range test skip the sqrt without changing a single decision.
double sqrt_le_threshold(double m) {
    if (m < 0) return -std::numeric_limits<double>::infinity();
    const double inf = std::numeric_limits<double>::infinity();
    double s = m * m;
    while (std::sqrt(s) > m) s = std::nextafter(s, -inf);
    while (std::sqrt(std::nextafter(s, inf)) <= m) s = std::nextafter(s, inf);
    return s;
}

// Largest s with sqrt(s) < m, so "sqrt(s) < m" is exactly "s <= result".
double sqrt_lt_threshold(double m) {
    if (m <= 0) return -std::numeric_limits<double>::infinity();
    const double inf = std::numeric_limits<double>::infinity();
    double s = m * m;
    while (s >= 0 && std::sqrt(s) >= m) s = std::nextafter(s, -inf);
    while (std::sqrt(std::nextafter(s, inf)) < m) s = std::nextafter(s, inf);
    return s;
}

// The points of one scan that fall in one grid cell.
struct SubCell {
    int32_t cx, cy;
    int start, count;  // range in Frame::sx/sy
    double x0, x1, y0, y1, sx, sy;
};

// One scan's surviving points in the map frame, grouped by grid cell once so
// every scan that stacks this frame reuses the grouping.
struct Frame {
    int64_t stamp;
    std::vector<double> x, y;    // original point order
    std::vector<double> sx, sy;  // grouped by sub-cell
    std::vector<SubCell> subs;   // in order of each cell's first point
    int32_t cx0 = 0, cx1 = 0, cy0 = 0, cy1 = 0;  // cell bounds, valid when non-empty
    bool gridded = false;
};

struct ConeEntry {
    double x, y;
    int64_t count;
};

struct Candidate {
    double d2;
    int32_t di, ci;
    bool operator<(const Candidate& o) const {
        if (d2 != o.d2) return d2 < o.d2;
        if (di != o.di) return di < o.di;
        return ci < o.ci;
    }
};

constexpr int64_t kMaxGridCells = int64_t(1) << 23;

class Detector {
public:
    explicit Detector(const Params& p) : p_(p) {
        range_lo_ = sqrt_le_threshold(p.min_range);
        range_hi_ = sqrt_lt_threshold(p.max_range);
        // Cell side just under r/sqrt(2): any two points in one cell are
        // linked, so connectivity can be computed between cells.
        cell_ = p.cluster_radius / std::sqrt(2.0) * (1.0 - 1e-9);
        inv_cell_ = cell_ > 0 ? 1.0 / cell_ : 0.0;
    }

    // Appends this scan's detections (x, y pairs) to dets.
    void process(const Scan& scan, const float* pts, std::vector<double>& dets) {
        // Retired frames are reused so their buffers keep their capacity.
        Frame frame;
        if (!pool_.empty()) {
            frame = std::move(pool_.back());
            pool_.pop_back();
        }
        frame.stamp = scan.stamp;
        frame.gridded = false;
        filter(scan, pts, frame);
        group(frame);

        if (has_last_ && scan.stamp < last_ns_) {
            while (!history_.empty()) retire_back();
            cone_map_.clear();
        }
        if (has_last_ && scan.stamp == last_ns_) retire_back();
        has_last_ = true;
        last_ns_ = scan.stamp;
        history_.push_back(std::move(frame));
        while (static_cast<int64_t>(history_.size()) > p_.stack_max_frames) retire_front();
        const int64_t oldest = scan.stamp - static_cast<int64_t>(p_.stack_window_sec * 1e9);
        while (history_.size() > 1 && history_.front().stamp <= oldest) retire_front();

        const size_t det_start = dets.size();
        cluster(dets);
        update_cone_map(dets.data() + det_start, (dets.size() - det_start) / 2);
    }

    const std::vector<ConeEntry>& cone_map() const { return cone_map_; }

private:
    void retire_back() {
        pool_.push_back(std::move(history_.back()));
        history_.pop_back();
    }

    void retire_front() {
        pool_.push_back(std::move(history_.front()));
        history_.pop_front();
    }

    void filter(const Scan& scan, const float* pts, Frame& f) {
        const double* s = scan.s2b;
        const double* m = scan.b2m;
        const size_t n = scan.n;
        const double tx = s[3], ty = s[7];
        const double zmin = p_.ground_z_min, zmax = p_.ground_z_max;
        const double xmin = p_.car_x_min, xmax = p_.car_x_max;
        const double hw = p_.car_half_width, nhw = -p_.car_half_width;
        const double rlo = range_lo_, rhi = range_hi_;
        f.x.resize(n);
        f.y.resize(n);
        size_t k = 0;
        // The height band rejects most points in no predictable pattern, so
        // test it branch-free per 64-point block and visit only the survivors.
        for (size_t base = 0; base < n; base += 64) {
            const size_t cnt = std::min<size_t>(64, n - base);
            const float* bp = pts + 3 * base;
            double zb[64];
            uint64_t mask = 0;
            for (size_t j = 0; j < cnt; ++j) {
                const double px = bp[3 * j], py = bp[3 * j + 1], pz = bp[3 * j + 2];
                const double z = s[8] * px + s[9] * py + s[10] * pz + s[11];
                zb[j] = z;
                mask |= static_cast<uint64_t>((z > zmin) & (z < zmax)) << j;
            }
            while (mask) {
                const int j = __builtin_ctzll(mask);
                mask &= mask - 1;
                const double px = bp[3 * j], py = bp[3 * j + 1], pz = bp[3 * j + 2];
                const double z = zb[j];
                const double x = s[0] * px + s[1] * py + s[2] * pz + s[3];
                const double y = s[4] * px + s[5] * py + s[6] * pz + s[7];
                if (x > xmin && x < xmax && y > nhw && y < hw) continue;
                const double dx = x - tx, dy = y - ty;
                const double rr = dx * dx + dy * dy;
                if (!(rr > rlo && rr <= rhi)) continue;
                f.x[k] = m[0] * x + m[1] * y + m[2] * z + m[3];
                f.y[k] = m[4] * x + m[5] * y + m[6] * z + m[7];
                ++k;
            }
        }
        f.x.resize(k);
        f.y.resize(k);
    }

    // Groups a frame's points by grid cell (global grid, so frames agree).
    void group(Frame& f) {
        f.subs.clear();  // a pooled frame may still hold an old scan's cells
        const size_t k = f.x.size();
        if (k == 0 || !(cell_ > 0.0)) return;
        cx_.resize(k);
        cy_.resize(k);
        const double inv = inv_cell_;
        const double lim = 1e9;
        int32_t a0 = 0, a1 = 0, b0 = 0, b1 = 0;
        for (size_t i = 0; i < k; ++i) {
            // Clamped so the int conversion is always defined; a clamped frame
            // spans far too many cells and takes the generic path.
            const int32_t cx =
                static_cast<int32_t>(std::floor(std::min(std::max(f.x[i] * inv, -lim), lim)));
            const int32_t cy =
                static_cast<int32_t>(std::floor(std::min(std::max(f.y[i] * inv, -lim), lim)));
            cx_[i] = cx;
            cy_[i] = cy;
            if (i == 0) {
                a0 = a1 = cx;
                b0 = b1 = cy;
            } else {
                a0 = std::min(a0, cx);
                a1 = std::max(a1, cx);
                b0 = std::min(b0, cy);
                b1 = std::max(b1, cy);
            }
        }
        f.cx0 = a0;
        f.cx1 = a1;
        f.cy0 = b0;
        f.cy1 = b1;
        const int64_t w = int64_t(a1) - a0 + 1, h = int64_t(b1) - b0 + 1;
        if (w * h > kMaxGridCells) return;
        // scratch_ stays all -1 between calls; only touched entries are reset.
        if (scratch_.size() < static_cast<size_t>(w * h)) scratch_.resize(w * h, -1);
        int* grid = scratch_.data();
        sub_of_.resize(k);
        std::vector<SubCell>& subs = f.subs;
        subs.reserve(k);
        for (size_t i = 0; i < k; ++i) {
            const int lid = static_cast<int>((cy_[i] - b0) * w + (cx_[i] - a0));
            const double x = f.x[i], y = f.y[i];
            int s = grid[lid];
            if (s < 0) {
                s = static_cast<int>(subs.size());
                grid[lid] = s;
                subs.push_back({cx_[i], cy_[i], 0, 1, x, x, y, y, x, y});
            } else {
                SubCell& c = subs[s];
                ++c.count;
                c.x0 = std::min(c.x0, x);
                c.x1 = std::max(c.x1, x);
                c.y0 = std::min(c.y0, y);
                c.y1 = std::max(c.y1, y);
                c.sx += x;
                c.sy += y;
            }
            sub_of_[i] = s;
        }
        fill_.resize(subs.size());
        int run = 0;
        for (size_t s = 0; s < subs.size(); ++s) {
            subs[s].start = run;
            fill_[s] = run;
            run += subs[s].count;
            grid[(subs[s].cy - b0) * w + (subs[s].cx - a0)] = -1;
        }
        f.sx.resize(k);
        f.sy.resize(k);
        for (size_t i = 0; i < k; ++i) {
            const int pos = fill_[sub_of_[i]]++;
            f.sx[pos] = f.x[i];
            f.sy[pos] = f.y[i];
        }
        f.gridded = true;
    }

    // A frame's sub-cell, as seen from a stacked cell.
    struct Ref {
        const double* x;
        const double* y;
        int count, next;
        double x0, x1, y0, y1;
    };

    // A stacked cell: the union of the frames' sub-cells at one grid position.
    struct Cell {
        int gid, count, head, tail;
        double x0, x1, y0, y1, sx, sy;
    };

    int find(int a) {
        while (par_[a] != a) {
            par_[a] = par_[par_[a]];
            a = par_[a];
        }
        return a;
    }

    // True if any point of a is within r of any point of b. The bounding-box
    // shortcuts are exact: rounding is monotonic, so no pair's computed
    // distance can beat the box bound.
    static bool refs_linked(const Ref& a, const Ref& b, double r2) {
        const double gx = std::max(b.x0 - a.x1, a.x0 - b.x1);
        const double gy = std::max(b.y0 - a.y1, a.y0 - b.y1);
        const double gx2 = gx > 0 ? gx * gx : 0.0, gy2 = gy > 0 ? gy * gy : 0.0;
        if (gx2 + gy2 > r2) return false;
        const double fx = std::max(b.x1 - a.x0, a.x1 - b.x0);
        const double fy = std::max(b.y1 - a.y0, a.y1 - b.y0);
        if (fx * fx + fy * fy <= r2) return true;
        for (int p = 0; p < a.count; ++p) {
            const double px = a.x[p], py = a.y[p];
            for (int q = 0; q < b.count; ++q) {
                const double dx = px - b.x[q], dy = py - b.y[q];
                if (dx * dx + dy * dy <= r2) return true;
            }
        }
        return false;
    }

    void cluster(std::vector<double>& dets) {
        size_t n = 0;
        int64_t cx0 = 0, cx1 = 0, cy0 = 0, cy1 = 0;
        bool first = true, gridded = true;
        for (const Frame& f : history_) {
            if (f.x.empty()) continue;
            n += f.x.size();
            gridded = gridded && f.gridded;
            if (first) {
                cx0 = f.cx0; cx1 = f.cx1; cy0 = f.cy0; cy1 = f.cy1;
                first = false;
            } else {
                cx0 = std::min<int64_t>(cx0, f.cx0);
                cx1 = std::max<int64_t>(cx1, f.cx1);
                cy0 = std::min<int64_t>(cy0, f.cy0);
                cy1 = std::max<int64_t>(cy1, f.cy1);
            }
        }
        if (n == 0 || static_cast<int64_t>(n) < p_.min_cluster_points) return;
        // Two empty cells of padding on every side remove bounds checks.
        const int64_t W = cx1 - cx0 + 5, H = cy1 - cy0 + 5;
        if (!gridded || W * H > kMaxGridCells) {
            cluster_generic(dets);
            return;
        }
        // grid_ stays all -1 between calls; only touched entries are reset.
        if (grid_.size() < static_cast<size_t>(W * H)) grid_.resize(W * H, -1);
        int* grid = grid_.data();

        // Stacked cells are numbered by first appearance in point-index order
        // (frames oldest first, each frame's sub-cells in first-point order),
        // so cell order is the order of each cell's smallest point index.
        cells_.clear();
        refs_.clear();
        for (const Frame& f : history_) {
            if (f.x.empty()) continue;
            for (const SubCell& s : f.subs) {
                const int gid = static_cast<int>((s.cy - cy0 + 2) * W + (s.cx - cx0 + 2));
                const int r = static_cast<int>(refs_.size());
                refs_.push_back({f.sx.data() + s.start, f.sy.data() + s.start, s.count, -1, s.x0,
                                 s.x1, s.y0, s.y1});
                int k = grid[gid];
                if (k < 0) {
                    grid[gid] = static_cast<int>(cells_.size());
                    cells_.push_back({gid, s.count, r, r, s.x0, s.x1, s.y0, s.y1, s.sx, s.sy});
                } else {
                    Cell& c = cells_[k];
                    c.count += s.count;
                    c.x0 = std::min(c.x0, s.x0);
                    c.x1 = std::max(c.x1, s.x1);
                    c.y0 = std::min(c.y0, s.y0);
                    c.y1 = std::max(c.y1, s.y1);
                    c.sx += s.sx;
                    c.sy += s.sy;
                    refs_[c.tail].next = r;
                    c.tail = r;
                }
            }
        }
        const int nc = static_cast<int>(cells_.size());
        par_.resize(nc);
        for (int k = 0; k < nc; ++k) par_[k] = k;

        // Forward half of the 5x5 neighbourhood, adjacent ring first so most
        // ring-2 pairs are already joined when they are visited.
        const double r2 = p_.cluster_radius * p_.cluster_radius;
        const int w = static_cast<int>(W);
        const int offs[12] = {1,         w - 1,     w,         w + 1,
                              2,         w - 2,     w + 2,     2 * w - 2,
                              2 * w - 1, 2 * w,     2 * w + 1, 2 * w + 2};
        for (int pass = 0; pass < 2; ++pass) {
            const int o0 = pass == 0 ? 0 : 4, o1 = pass == 0 ? 4 : 12;
            for (int k = 0; k < nc; ++k) {
                const Cell& a = cells_[k];
                // Gather occupied neighbours first: about half are empty, and
                // skipping them branch-free is measurably faster.
                int nbr[12];
                int nn = 0;
                for (int o = o0; o < o1; ++o) {
                    const int nk = grid[a.gid + offs[o]];
                    nbr[nn] = nk;
                    nn += nk >= 0;
                }
                int ra = -1;  // root of k, found lazily; only our unions move it
                for (int t = 0; t < nn; ++t) {
                    const int nk = nbr[t];
                    if (ra < 0) ra = find(k);
                    const int rb = find(nk);
                    if (ra == rb) continue;
                    const Cell& b = cells_[nk];
                    const double gx = std::max(b.x0 - a.x1, a.x0 - b.x1);
                    const double gy = std::max(b.y0 - a.y1, a.y0 - b.y1);
                    const double gx2 = gx > 0 ? gx * gx : 0.0, gy2 = gy > 0 ? gy * gy : 0.0;
                    if (gx2 + gy2 > r2) continue;
                    const double fx = std::max(b.x1 - a.x0, a.x1 - b.x0);
                    const double fy = std::max(b.y1 - a.y0, a.y1 - b.y0);
                    bool link = fx * fx + fy * fy <= r2;
                    for (int i = a.head; i >= 0 && !link; i = refs_[i].next)
                        for (int j = b.head; j >= 0 && !link; j = refs_[j].next)
                            link = refs_linked(refs_[i], refs_[j], r2);
                    if (link) {
                        // Smaller cell number stays root: a root is its
                        // component's first cell.
                        if (ra < rb) {
                            par_[rb] = ra;
                        } else {
                            par_[ra] = rb;
                            ra = rb;
                        }
                    }
                }
            }
        }

        // Fold every cell into its root (roots precede their members).
        for (int k = 0; k < nc; ++k) {
            const int root = find(k);
            if (root == k) continue;
            Cell& g = cells_[root];
            const Cell& c = cells_[k];
            g.count += c.count;
            g.x0 = std::min(g.x0, c.x0);
            g.x1 = std::max(g.x1, c.x1);
            g.y0 = std::min(g.y0, c.y0);
            g.y1 = std::max(g.y1, c.y1);
            g.sx += c.sx;
            g.sy += c.sy;
        }
        // Roots in cell order are components in smallest-member order.
        for (int k = 0; k < nc; ++k) {
            const Cell& g = cells_[k];
            grid[g.gid] = -1;
            if (par_[k] != k) continue;
            if (g.count < p_.min_cluster_points || g.count > p_.max_cluster_points) continue;
            if (g.x1 - g.x0 > p_.max_cluster_extent || g.y1 - g.y0 > p_.max_cluster_extent)
                continue;
            dets.push_back(g.sx / static_cast<double>(g.count));
            dets.push_back(g.sy / static_cast<double>(g.count));
        }
    }

    // Fallback for clouds too spread out for a dense grid: point-level union
    // find over a coarsened grid (any cell side >= r is correct).
    void cluster_generic(std::vector<double>& dets) {
        xs_.clear();
        ys_.clear();
        for (const Frame& f : history_) {
            xs_.insert(xs_.end(), f.x.begin(), f.x.end());
            ys_.insert(ys_.end(), f.y.begin(), f.y.end());
        }
        const size_t n = xs_.size();
        double minx = xs_[0], maxx = xs_[0], miny = ys_[0], maxy = ys_[0];
        for (size_t i = 1; i < n; ++i) {
            minx = std::min(minx, xs_[i]);
            maxx = std::max(maxx, xs_[i]);
            miny = std::min(miny, ys_[i]);
            maxy = std::max(maxy, ys_[i]);
        }
        const double r = p_.cluster_radius;
        const double r2 = r * r;
        // Cells a hair wider than r so rounding in the cell index never splits a
        // linked pair across non-adjacent cells; the exact test decides.
        double cell = std::max(r, 1e-300) * (1.0 + 1e-9);
        int64_t w, h;
        const int64_t cap = std::max<int64_t>(4 * static_cast<int64_t>(n), 4096);
        while (true) {
            const double fw = (maxx - minx) / cell, fh = (maxy - miny) / cell;
            if (fw < cap && fh < cap) {
                w = static_cast<int64_t>(fw) + 1;
                h = static_cast<int64_t>(fh) + 1;
                if (w * h <= cap) break;
            }
            cell *= 2.0;
        }
        const double inv = 1.0 / cell;
        std::vector<int> cell_of(n), start(static_cast<size_t>(w * h + 1), 0), sorted(n),
            parent(n);
        std::vector<double> sx(n), sy(n);
        for (size_t i = 0; i < n; ++i) {
            int64_t cx = static_cast<int64_t>((xs_[i] - minx) * inv);
            int64_t cy = static_cast<int64_t>((ys_[i] - miny) * inv);
            if (cx >= w) cx = w - 1;
            if (cy >= h) cy = h - 1;
            const int c = static_cast<int>(cy * w + cx);
            cell_of[i] = c;
            ++start[c + 1];
        }
        for (size_t c = 0; c < static_cast<size_t>(w * h); ++c) start[c + 1] += start[c];
        std::vector<int> fill(start.begin(), start.end() - 1);
        for (size_t i = 0; i < n; ++i) {
            const int pos = fill[cell_of[i]]++;
            sorted[pos] = static_cast<int>(i);
            sx[pos] = xs_[i];
            sy[pos] = ys_[i];
        }
        for (size_t i = 0; i < n; ++i) parent[i] = static_cast<int>(i);
        auto pfind = [&](int a) {
            while (parent[a] != a) {
                parent[a] = parent[parent[a]];
                a = parent[a];
            }
            return a;
        };
        auto unite = [&](int a, int b) {
            a = pfind(a);
            b = pfind(b);
            if (a == b) return;
            if (a < b) parent[b] = a; else parent[a] = b;
        };
        static const int offs[4][2] = {{1, -1}, {1, 0}, {1, 1}, {0, 1}};
        for (int64_t cy = 0; cy < h; ++cy) {
            for (int64_t cx = 0; cx < w; ++cx) {
                const int64_t c = cy * w + cx;
                const int b0 = start[c], e0 = start[c + 1];
                if (b0 == e0) continue;
                for (int a = b0; a < e0; ++a)
                    for (int b = a + 1; b < e0; ++b) {
                        const double dx = sx[a] - sx[b], dy = sy[a] - sy[b];
                        if (dx * dx + dy * dy <= r2) unite(sorted[a], sorted[b]);
                    }
                for (const auto& o : offs) {
                    const int64_t nx = cx + o[0], ny = cy + o[1];
                    if (nx < 0 || nx >= w || ny < 0 || ny >= h) continue;
                    const int64_t nc = ny * w + nx;
                    for (int a = b0; a < e0; ++a)
                        for (int b = start[nc]; b < start[nc + 1]; ++b) {
                            const double dx = sx[a] - sx[b], dy = sy[a] - sy[b];
                            if (dx * dx + dy * dy <= r2) unite(sorted[a], sorted[b]);
                        }
                }
            }
        }
        std::vector<int64_t> cnt(n, 0);
        std::vector<double> sumx(n, 0.0), sumy(n, 0.0), x0(n), x1(n), y0(n), y1(n);
        for (size_t i = 0; i < n; ++i) {
            const int root = pfind(static_cast<int>(i));
            const double x = xs_[i], y = ys_[i];
            if (cnt[root] == 0) {
                x0[root] = x1[root] = x;
                y0[root] = y1[root] = y;
            } else {
                x0[root] = std::min(x0[root], x);
                x1[root] = std::max(x1[root], x);
                y0[root] = std::min(y0[root], y);
                y1[root] = std::max(y1[root], y);
            }
            ++cnt[root];
            sumx[root] += x;
            sumy[root] += y;
        }
        // The smaller index stays root, so roots in index order are components
        // in smallest-member order.
        for (size_t i = 0; i < n; ++i) {
            if (parent[i] != static_cast<int>(i)) continue;
            const int64_t c = cnt[i];
            if (c < p_.min_cluster_points || c > p_.max_cluster_points) continue;
            if (x1[i] - x0[i] > p_.max_cluster_extent || y1[i] - y0[i] > p_.max_cluster_extent)
                continue;
            dets.push_back(sumx[i] / static_cast<double>(c));
            dets.push_back(sumy[i] / static_cast<double>(c));
        }
    }

    void update_cone_map(const double* det, size_t nd) {
        const double radius_sq = p_.dedup_radius * p_.dedup_radius;
        cands_.clear();
        const size_t nm = cone_map_.size();
        for (size_t di = 0; di < nd; ++di) {
            const double mx = det[2 * di], my = det[2 * di + 1];
            for (size_t ci = 0; ci < nm; ++ci) {
                const double ex = mx - cone_map_[ci].x, ey = my - cone_map_[ci].y;
                const double d2 = ex * ex + ey * ey;
                if (d2 < radius_sq)
                    cands_.push_back({d2, static_cast<int32_t>(di), static_cast<int32_t>(ci)});
            }
        }
        std::sort(cands_.begin(), cands_.end());
        matched_d_.assign(nd, 0);
        matched_c_.assign(nm, 0);
        for (const Candidate& c : cands_) {
            if (matched_d_[c.di] || matched_c_[c.ci]) continue;
            ConeEntry& e = cone_map_[c.ci];
            const double cnt = static_cast<double>(e.count);
            e.x = (e.x * cnt + det[2 * c.di]) / (cnt + 1.0);
            e.y = (e.y * cnt + det[2 * c.di + 1]) / (cnt + 1.0);
            e.count += 1;
            matched_d_[c.di] = 1;
            matched_c_[c.ci] = 1;
        }
        for (size_t di = 0; di < nd; ++di)
            if (!matched_d_[di]) cone_map_.push_back({det[2 * di], det[2 * di + 1], 1});
    }

    Params p_;
    double range_lo_, range_hi_, cell_, inv_cell_;
    std::deque<Frame> history_;
    std::vector<Frame> pool_;
    bool has_last_ = false;
    int64_t last_ns_ = 0;
    std::vector<ConeEntry> cone_map_;

    std::vector<int32_t> cx_, cy_;
    std::vector<int> scratch_, sub_of_, fill_, grid_, par_;
    std::vector<Cell> cells_;
    std::vector<Ref> refs_;
    std::vector<double> xs_, ys_;
    std::vector<Candidate> cands_;
    std::vector<char> matched_d_, matched_c_;
};

void append_double(std::string& out, double v) {
    char buf[64];
    auto res = std::to_chars(buf, buf + sizeof(buf), v);  // shortest round-trip
    out.append(buf, res.ptr);
}

void append_int(std::string& out, int64_t v) {
    char buf[32];
    auto res = std::to_chars(buf, buf + sizeof(buf), v);
    out.append(buf, res.ptr);
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 4) die("usage: detector DATASET_DIR PARAMS_TXT OUT_TXT");
    const std::string dir = argv[1];
    const Params prm = load_params(argv[2]);
    const std::vector<Scan> scans = load_scans(dir + "/scans.txt");
    const std::string blob = read_file(dir + "/points.bin");
    size_t total = 0;
    for (const Scan& s : scans) total += s.n;
    if (total * 12 != blob.size()) die("points.bin size does not match scans.txt");
    std::vector<float> points(total * 3);
    if (!blob.empty()) std::memcpy(points.data(), blob.data(), blob.size());

    Detector det(prm);
    std::vector<double> dets;
    std::vector<size_t> det_off(scans.size() + 1, 0);
    std::vector<ConeEntry> maps;
    std::vector<size_t> map_off(scans.size() + 1, 0);

    const auto t0 = std::chrono::steady_clock::now();
    for (size_t i = 0; i < scans.size(); ++i) {
        det.process(scans[i], points.data() + 3 * scans[i].offset, dets);
        det_off[i + 1] = dets.size() / 2;
        const auto& cm = det.cone_map();
        maps.insert(maps.end(), cm.begin(), cm.end());
        map_off[i + 1] = maps.size();
    }
    const auto t1 = std::chrono::steady_clock::now();
    const long long ns =
        std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count();

    std::string out;
    out.reserve(1 << 20);
    for (size_t i = 0; i < scans.size(); ++i) {
        out += "scan ";
        append_int(out, static_cast<int64_t>(i));
        out += ' ';
        append_int(out, static_cast<int64_t>(det_off[i + 1] - det_off[i]));
        out += ' ';
        append_int(out, static_cast<int64_t>(map_off[i + 1] - map_off[i]));
        out += '\n';
        for (size_t k = det_off[i]; k < det_off[i + 1]; ++k) {
            out += "d ";
            append_double(out, dets[2 * k]);
            out += ' ';
            append_double(out, dets[2 * k + 1]);
            out += '\n';
        }
        for (size_t k = map_off[i]; k < map_off[i + 1]; ++k) {
            out += "m ";
            append_double(out, maps[k].x);
            out += ' ';
            append_double(out, maps[k].y);
            out += ' ';
            append_int(out, maps[k].count);
            out += '\n';
        }
    }
    FILE* f = std::fopen(argv[3], "wb");
    if (!f) die(std::string("cannot open ") + argv[3]);
    std::fwrite(out.data(), 1, out.size(), f);
    std::fclose(f);
    std::fprintf(stderr, "PROCESS_NS %lld\n", ns);
    return 0;
}
