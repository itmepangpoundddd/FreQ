// native_uirender.cpp — C++ rasterisers for FreQ's heaviest canvas widgets.
//
// The spectrum visualizer, both VU meters and both waveforms used to build
// dozens to hundreds of Tk canvas items on every repaint tick (one
// create_rectangle / create_line per bar, segment or pixel column). These
// functions paint the same widgets pixel-for-pixel into ONE RGBA frame, so
// Python can blit it as a single canvas image item. Pure-Tk drawing stays as
// the fallback when this module or Pillow is missing.
//
// Every function returns a `bytes` object of width*height*4 bytes (RGBA,
// alpha 255) or raises ValueError for bad sizes. Colours are 0xRRGGBB ints.
//
// Build with build_native_meter.py (MSVC, see README).

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace {

struct Frame {
    int w, h;
    std::vector<uint8_t> px;

    Frame(int width, int height, uint32_t bg)
        : w(std::max(0, width)), h(std::max(0, height)),
          px((size_t)std::max(0, width) * (size_t)std::max(0, height) * 4) {
        fill_all(bg);
    }

    void fill_all(uint32_t c) {
        uint8_t r = (c >> 16) & 0xFF, g = (c >> 8) & 0xFF, b = c & 0xFF;
        for (size_t i = 0; i < px.size(); i += 4) {
            px[i] = r;
            px[i + 1] = g;
            px[i + 2] = b;
            px[i + 3] = 255;
        }
    }

    // Half-open rectangle [x0, x1) x [y0, y1), clipped to the frame.
    void fill_rect(int x0, int y0, int x1, int y1, uint32_t c) {
        x0 = std::max(0, x0);
        y0 = std::max(0, y0);
        x1 = std::min(w, x1);
        y1 = std::min(h, y1);
        if (x0 >= x1 || y0 >= y1) return;
        uint8_t r = (c >> 16) & 0xFF, g = (c >> 8) & 0xFF, b = c & 0xFF;
        for (int y = y0; y < y1; ++y) {
            uint8_t* row = &px[((size_t)y * w + x0) * 4];
            for (int x = x0; x < x1; ++x, row += 4) {
                row[0] = r;
                row[1] = g;
                row[2] = b;
                row[3] = 255;
            }
        }
    }

    PyObject* to_bytes() const {
        return PyBytes_FromStringAndSize(
            reinterpret_cast<const char*>(px.data()), (Py_ssize_t)px.size());
    }
};

inline double clamp01(double v) {
    return v < 0.0 ? 0.0 : (v > 1.0 ? 1.0 : v);
}

// dB-ramp thresholds shared with the Tk widgets: <0.6 ok, <0.85 warn, else err.
inline uint32_t level_color(double frac, uint32_t ok, uint32_t warn, uint32_t err) {
    return frac < 0.6 ? ok : (frac < 0.85 ? warn : err);
}

inline uint32_t peak_color(double frac, uint32_t ok, uint32_t warn, uint32_t err) {
    return frac <= 0.6 ? ok : (frac <= 0.85 ? warn : err);
}

bool read_doubles(PyObject* obj, std::vector<double>& out) {
    PyObject* seq = PySequence_Fast(obj, "expected a sequence of numbers");
    if (!seq) return false;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    out.resize((size_t)n);
    for (Py_ssize_t i = 0; i < n; ++i) {
        out[(size_t)i] = PyFloat_AsDouble(PySequence_Fast_GET_ITEM(seq, i));
        if (PyErr_Occurred()) {
            Py_DECREF(seq);
            return false;
        }
    }
    Py_DECREF(seq);
    return true;
}

bool read_colors(PyObject* obj, std::vector<uint32_t>& out) {
    PyObject* seq = PySequence_Fast(obj, "expected a sequence of colours");
    if (!seq) return false;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    out.resize((size_t)n);
    for (Py_ssize_t i = 0; i < n; ++i) {
        long v = PyLong_AsLong(PySequence_Fast_GET_ITEM(seq, i));
        if (v == -1 && PyErr_Occurred()) {
            Py_DECREF(seq);
            return false;
        }
        out[(size_t)i] = (uint32_t)v & 0xFFFFFFu;
    }
    Py_DECREF(seq);
    return true;
}

// ── Spectrum visualizer ────────────────────────────────────────────────
// spectrum(width, height, values, peaks, colors, peak_color, bg_color)
// Mirrors VisualizerWidget._draw (visualizer.py): gradient bars rising from
// a 10 px base line with a 2 px peak marker above each bar.
static PyObject* spectrum(PyObject*, PyObject* args) {
    int w, h;
    PyObject *values_o, *peaks_o, *colors_o;
    unsigned long peak_c, bg_c;
    if (!PyArg_ParseTuple(args, "iiOOOkk", &w, &h,
                          &values_o, &peaks_o, &colors_o, &peak_c, &bg_c))
        return nullptr;
    std::vector<double> values, peaks;
    std::vector<uint32_t> colors;
    if (!read_doubles(values_o, values) || !read_doubles(peaks_o, peaks)
        || !read_colors(colors_o, colors))
        return nullptr;
    int n = (int)values.size();
    if (w <= 0 || h <= 0 || n <= 0) {
        PyErr_SetString(PyExc_ValueError, "bad frame size");
        return nullptr;
    }
    if ((int)peaks.size() < n || (int)colors.size() < n) {
        PyErr_SetString(PyExc_ValueError, "values/peaks/colors differ in length");
        return nullptr;
    }
    Frame f(w, h, (uint32_t)bg_c);
    const int gap = 2;
    int bar_w = std::max(1, (w - (n + 1) * gap) / n);
    int max_bar_h = std::max(0, h - 20);
    int bottom = h - 10;
    for (int i = 0; i < n; ++i) {
        int x = i * (bar_w + gap) + gap;
        int bh = (int)(clamp01(values[(size_t)i]) * max_bar_h);
        if (bh > 0)
            f.fill_rect(x, bottom - bh, x + bar_w + 1, bottom + 1, colors[(size_t)i]);
        int ph = (int)(clamp01(peaks[(size_t)i]) * max_bar_h);
        if (ph > 0) {
            int py = bottom - ph;
            f.fill_rect(x, py - 2, x + bar_w + 1, py + 1, (uint32_t)peak_c);
        }
    }
    return f.to_bytes();
}

// ── VU meters ──────────────────────────────────────────────────────────
// Both take the same 9-colour palette:
//   [ok, warn, err, peak_ok, peak_warn, peak_err, off, hold, bg]

// vu_meter(width, height, rms_l, rms_r, peak_l, peak_r, hold_l, hold_r, palette)
// Mirrors VumeterWidget._draw (gui.py): two labelled horizontal bar groups.
static PyObject* vu_meter(PyObject*, PyObject* args) {
    int w, h;
    double rms_l, rms_r, peak_l, peak_r, hold_l, hold_r;
    PyObject* pal_o;
    if (!PyArg_ParseTuple(args, "iiddddddO", &w, &h, &rms_l, &rms_r,
                          &peak_l, &peak_r, &hold_l, &hold_r, &pal_o))
        return nullptr;
    std::vector<uint32_t> c;
    if (!read_colors(pal_o, c)) return nullptr;
    if (c.size() < 9) {
        PyErr_SetString(PyExc_ValueError, "palette needs 9 colours");
        return nullptr;
    }
    Frame f(w, h, c[8]);
    const int label_w = 14, gap = 8, bar_h = 20, seg_w = 5, seg_gap = 1;
    int total_bar_w = (w - label_w * 2 - gap) / 2;
    int n_segs = std::max(4, total_bar_w / (seg_w + seg_gap));
    int bar_area_w = n_segs * (seg_w + seg_gap);
    int y_bar = 12;  // y_top (4) + 8
    const double rms[2] = {rms_l, rms_r};
    const double peak[2] = {peak_l, peak_r};
    const double hold[2] = {hold_l, hold_r};
    for (int ch = 0; ch < 2; ++ch) {
        int x_start = ch == 0 ? 0 : bar_area_w + label_w + gap;
        int bx = x_start + label_w;
        for (int i = 0; i < n_segs; ++i) {
            double frac = (double)(i + 1) / n_segs;
            int sx = bx + i * (seg_w + seg_gap);
            uint32_t col;
            if (frac <= rms[ch])
                col = level_color(frac, c[0], c[1], c[2]);
            else if (frac <= peak[ch])
                col = peak_color(frac, c[3], c[4], c[5]);
            else
                col = c[6];
            f.fill_rect(sx, y_bar, sx + seg_w + 1, y_bar + bar_h + 1, col);
        }
        if (hold[ch] > 0.02) {
            int hx = bx + (int)(hold[ch] * n_segs) * (seg_w + seg_gap);
            f.fill_rect(hx, y_bar - 1, hx + seg_w + 1, y_bar + 1, c[7]);
        }
    }
    return f.to_bytes();
}

// strip_meter(width, height, rms_l, rms_r, peak_l, peak_r, hold_l, hold_r, palette)
// Mirrors MixerChannelWidget._draw_meter (gui.py): two compact rows.
static PyObject* strip_meter(PyObject*, PyObject* args) {
    int w, h;
    double rms_l, rms_r, peak_l, peak_r, hold_l, hold_r;
    PyObject* pal_o;
    if (!PyArg_ParseTuple(args, "iiddddddO", &w, &h, &rms_l, &rms_r,
                          &peak_l, &peak_r, &hold_l, &hold_r, &pal_o))
        return nullptr;
    std::vector<uint32_t> c;
    if (!read_colors(pal_o, c)) return nullptr;
    if (c.size() < 9) {
        PyErr_SetString(PyExc_ValueError, "palette needs 9 colours");
        return nullptr;
    }
    Frame f(w, h, c[8]);
    const int seg_w = 3, seg_gap = 1, ch_h = 10, row_gap = 2;
    int n_segs = std::max(2, w / (seg_w + seg_gap));
    const double rms[2] = {rms_l, rms_r};
    const double peak[2] = {peak_l, peak_r};
    const double hold[2] = {hold_l, hold_r};
    for (int ch = 0; ch < 2; ++ch) {
        int sy = ch == 0 ? 0 : ch_h + row_gap;
        for (int i = 0; i < n_segs; ++i) {
            double frac = (double)(i + 1) / n_segs;
            int sx = i * (seg_w + seg_gap);
            uint32_t col;
            if (frac <= rms[ch])
                col = level_color(frac, c[0], c[1], c[2]);
            else if (frac <= peak[ch])
                col = peak_color(frac, c[3], c[4], c[5]);
            else
                col = c[6];
            f.fill_rect(sx, sy, sx + seg_w + 1, sy + ch_h + 1, col);
        }
        if (hold[ch] > 0.02) {
            int hx = (int)(hold[ch] * n_segs) * (seg_w + seg_gap);
            f.fill_rect(hx, sy, hx + seg_w + 1, sy + ch_h + 1, c[7]);
        }
    }
    return f.to_bytes();
}

// ── Waveforms ──────────────────────────────────────────────────────────

// editor_wave(width, height, peaks, wave_color, grid_color, bg_color, mid, amp)
// Mirrors EditorWindow._redraw_all (editor_window.py): one min/max column
// per pixel of the canvas, with the centre grid line across the middle.
static PyObject* editor_wave(PyObject*, PyObject* args) {
    int w, h;
    PyObject* peaks_o;
    unsigned long wave_c, grid_c, bg_c;
    double mid, amp;
    if (!PyArg_ParseTuple(args, "iiOkkkdd", &w, &h, &peaks_o,
                          &wave_c, &grid_c, &bg_c, &mid, &amp))
        return nullptr;
    std::vector<double> peaks;
    if (!read_doubles(peaks_o, peaks)) return nullptr;
    Frame f(w, h, (uint32_t)bg_c);
    int cols = std::min(w, (int)(peaks.size() / 2));
    for (int x = 0; x < cols; ++x) {
        double lo = peaks[(size_t)(2 * x)];
        double hi = peaks[(size_t)(2 * x + 1)];
        if (lo == 0.0 && hi == 0.0) continue;
        int y0 = (int)std::lround(mid - hi * amp);
        int y1 = (int)std::lround(mid - lo * amp);
        if (y1 < y0) std::swap(y0, y1);
        if (y1 == y0) y1 = y0 + 1;  // a thin line must stay visible
        f.fill_rect(x, y0, x + 1, y1 + 1, (uint32_t)wave_c);
    }
    int gy = (int)std::lround(mid);
    f.fill_rect(0, gy, w, gy + 1, (uint32_t)grid_c);
    return f.to_bytes();
}

// wave_bars(width, height, samples, position, bar_w, gap, wave, played, bg)
// Mirrors WaveformWidget._draw (gui.py): centre bars coloured by position.
static PyObject* wave_bars(PyObject*, PyObject* args) {
    int w, h, bar_w, gap;
    double position;
    PyObject* samples_o;
    unsigned long wave_c, played_c, bg_c;
    if (!PyArg_ParseTuple(args, "iiOdiikkk", &w, &h, &samples_o, &position,
                          &bar_w, &gap, &wave_c, &played_c, &bg_c))
        return nullptr;
    std::vector<double> samples;
    if (!read_doubles(samples_o, samples)) return nullptr;
    Frame f(w, h, (uint32_t)bg_c);
    if (samples.empty() || w <= 0 || h <= 0) return f.to_bytes();
    bar_w = std::max(1, bar_w);
    int step = bar_w + gap;
    int n_bars = std::max(1, w / step);
    int n = (int)samples.size();
    int chunk = std::max(1, n / n_bars);
    double mid = h / 2.0;
    int pos_idx = (int)(clamp01(position) * n_bars);
    for (int i = 0; i < n_bars; ++i) {
        int start = i * chunk;
        double amp = 0.0;
        if (start < n) {
            int end = std::min(start + chunk, n);
            amp = samples[(size_t)start];
            for (int k = start + 1; k < end; ++k)
                amp = std::max(amp, samples[(size_t)k]);
        }
        int bh = std::max(2, (int)(amp * (h - 4) / 2.0));
        int x = i * step;
        uint32_t col = i < pos_idx ? (uint32_t)played_c : (uint32_t)wave_c;
        int y0 = (int)std::floor(mid - bh);
        int y1 = (int)std::ceil(mid + bh);
        f.fill_rect(x, y0, x + bar_w + 1, y1 + 1, col);
    }
    return f.to_bytes();
}

PyMethodDef methods[] = {
    {"spectrum", spectrum, METH_VARARGS,
     "spectrum(width, height, values, peaks, colors, peak_color, bg_color)\n"
     "-> RGBA bytes for the spectrum visualizer."},
    {"vu_meter", vu_meter, METH_VARARGS,
     "vu_meter(width, height, rms_l, rms_r, peak_l, peak_r, hold_l, hold_r, palette)\n"
     "-> RGBA bytes for the main VU meter."},
    {"strip_meter", strip_meter, METH_VARARGS,
     "strip_meter(width, height, rms_l, rms_r, peak_l, peak_r, hold_l, hold_r, palette)\n"
     "-> RGBA bytes for a compact mixer-channel meter."},
    {"editor_wave", editor_wave, METH_VARARGS,
     "editor_wave(width, height, peaks, wave, grid, bg, mid, amp)\n"
     "-> RGBA bytes for the clip-editor waveform."},
    {"wave_bars", wave_bars, METH_VARARGS,
     "wave_bars(width, height, samples, position, bar_w, gap, wave, played, bg)\n"
     "-> RGBA bytes for the queue waveform widget."},
    {nullptr, nullptr, 0, nullptr},
};

PyModuleDef module_def = {
    PyModuleDef_HEAD_INIT,
    "native_uirender",
    "C++ rasterisers for FreQ's heavy canvas widgets (one RGBA frame per repaint).",
    -1,
    methods, nullptr, nullptr, nullptr, nullptr,
};

}  // namespace

PyMODINIT_FUNC PyInit_native_uirender(void) {
    return PyModule_Create(&module_def);
}
