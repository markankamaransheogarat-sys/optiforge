use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use std::collections::HashMap;

/// Sparse N-dimensional hypercube storing only non-zero cells in RAM.
#[pyclass]
#[derive(Clone)]
pub struct SparseHypercube {
    dims: Vec<usize>,
    strides: Vec<u128>,
    logical_size: u128,
    cells: HashMap<u128, f64>,
}

impl SparseHypercube {
    fn encode(&self, coords: &[usize]) -> PyResult<u128> {
        if coords.len() != self.dims.len() {
            return Err(PyValueError::new_err(format!(
                "Expected {} coordinates, got {}",
                self.dims.len(),
                coords.len()
            )));
        }
        let mut idx: u128 = 0;
        for (i, (&c, &dim)) in coords.iter().zip(self.dims.iter()).enumerate() {
            if c >= dim {
                return Err(PyValueError::new_err(format!(
                    "Coordinate {} out of bounds for axis {} (dim={})",
                    c, i, dim
                )));
            }
            idx += (c as u128) * self.strides[i];
        }
        Ok(idx)
    }

    #[inline]
    fn coord_at(&self, flat_idx: u128, axis: usize) -> usize {
        ((flat_idx / self.strides[axis]) % (self.dims[axis] as u128)) as usize
    }
}

#[pymethods]
impl SparseHypercube {
    #[new]
    pub fn new(dims: Vec<usize>) -> PyResult<Self> {
        if dims.is_empty() || dims.iter().any(|&d| d == 0) {
            return Err(PyValueError::new_err("All cube dimensions must be > 0"));
        }
        let mut strides = vec![1u128; dims.len()];
        let mut acc: u128 = 1;
        for i in (0..dims.len()).rev() {
            strides[i] = acc;
            acc = acc
                .checked_mul(dims[i] as u128)
                .ok_or_else(|| PyValueError::new_err("Hypercube logical size overflow u128"))?;
        }
        Ok(Self {
            dims,
            strides,
            logical_size: acc,
            cells: HashMap::new(),
        })
    }

    pub fn logical_cells(&self) -> u128 {
        self.logical_size
    }

    pub fn nnz(&self) -> usize {
        self.cells.len()
    }

    pub fn density(&self) -> f64 {
        if self.logical_size == 0 {
            return 0.0;
        }
        (self.cells.len() as f64) / (self.logical_size as f64)
    }

    pub fn set_cell(&mut self, coords: Vec<usize>, value: f64) -> PyResult<()> {
        let idx = self.encode(&coords)?;
        if value.abs() < 1e-12 {
            self.cells.remove(&idx);
        } else {
            self.cells.insert(idx, value);
        }
        Ok(())
    }

    pub fn get_cell(&self, coords: Vec<usize>) -> PyResult<f64> {
        let idx = self.encode(&coords)?;
        Ok(*self.cells.get(&idx).unwrap_or(&0.0))
    }

    pub fn bulk_set(&mut self, items: Vec<(Vec<usize>, f64)>) -> PyResult<usize> {
        for (coords, val) in items {
            self.set_cell(coords, val)?;
        }
        Ok(self.cells.len())
    }

    pub fn sum_by_axis(&self, py: Python<'_>, axis: usize) -> PyResult<Vec<f64>> {
        if axis >= self.dims.len() {
            return Err(PyValueError::new_err("Axis out of range"));
        }
        let dim = self.dims[axis];
        let stride = self.strides[axis];
        let out = py.allow_threads(|| {
            let mut sums = vec![0.0f64; dim];
            for (&flat_idx, &val) in &self.cells {
                let c = ((flat_idx / stride) % (dim as u128)) as usize;
                sums[c] += val;
            }
            sums
        });
        Ok(out)
    }

    pub fn slice_window(
        &self,
        py: Python<'_>,
        fixed_axes: Vec<(usize, usize)>,
        row_axis: usize,
        col_axis: usize,
        row_offset: usize,
        row_limit: usize,
        col_offset: usize,
        col_limit: usize,
    ) -> PyResult<Vec<Vec<f64>>> {
        if row_axis >= self.dims.len() || col_axis >= self.dims.len() || row_axis == col_axis {
            return Err(PyValueError::new_err("Invalid row_axis or col_axis"));
        }
        for &(ax, val) in &fixed_axes {
            if ax >= self.dims.len() || val >= self.dims[ax] {
                return Err(PyValueError::new_err("Invalid fixed_axes entry"));
            }
        }
        let r_end = (row_offset + row_limit).min(self.dims[row_axis]);
        let c_end = (col_offset + col_limit).min(self.dims[col_axis]);
        let r_cnt = r_end.saturating_sub(row_offset);
        let c_cnt = c_end.saturating_sub(col_offset);

        let grid = py.allow_threads(|| {
            let mut mat = vec![vec![0.0f64; c_cnt]; r_cnt];
            'outer: for (&flat_idx, &val) in &self.cells {
                for &(ax, target) in &fixed_axes {
                    if self.coord_at(flat_idx, ax) != target {
                        continue 'outer;
                    }
                }
                let r = self.coord_at(flat_idx, row_axis);
                if r < row_offset || r >= r_end {
                    continue;
                }
                let c = self.coord_at(flat_idx, col_axis);
                if c < col_offset || c >= c_end {
                    continue;
                }
                mat[r - row_offset][c - col_offset] += val;
            }
            mat
        });
        Ok(grid)
    }

    pub fn linear_combine(
        &self,
        py: Python<'_>,
        other: &SparseHypercube,
        alpha: f64,
        beta: f64,
    ) -> PyResult<Self> {
        if self.dims != other.dims {
            return Err(PyValueError::new_err("Hypercube dimensions must match"));
        }
        let merged = py.allow_threads(|| {
            let mut out = HashMap::with_capacity(self.cells.len().max(other.cells.len()));
            for (&k, &v) in &self.cells {
                let s = alpha * v;
                if s.abs() >= 1e-12 {
                    out.insert(k, s);
                }
            }
            for (&k, &v) in &other.cells {
                let next = out.get(&k).copied().unwrap_or(0.0) + beta * v;
                if next.abs() < 1e-12 {
                    out.remove(&k);
                } else {
                    out.insert(k, next);
                }
            }
            out
        });
        Ok(Self {
            dims: self.dims.clone(),
            strides: self.strides.clone(),
            logical_size: self.logical_size,
            cells: merged,
        })
    }
}

#[inline]
fn eval_single_machine_seq(
    seq: &[usize],
    avail_from: f64,
    init_fam: usize,
    hourly_cost: f64,
    ot_thresh: f64,
    ot_cost_hr: f64,
    n_fam: usize,
    setup_min: &[f64],
    setup_cost: &[f64],
    job_fam: &[usize],
    job_rel: &[f64],
    job_due: &[f64],
    job_wt: &[f64],
    job_proc: &[f64],
) -> f64 {
    let mut cur_t = avail_from;
    let mut prev_fam = init_fam;
    let mut total_cost = 0.0f64;
    let mut busy = 0.0f64;

    for &j in seq {
        let fam = job_fam[j];
        let s_idx = prev_fam * n_fam + fam;
        let s_min = setup_min[s_idx];
        let s_cost = setup_cost[s_idx];
        let start = (cur_t + s_min).max(job_rel[j]);
        let end = start + job_proc[j];
        let tard = (end - job_due[j]).max(0.0);
        total_cost += s_cost + (job_proc[j] / 60.0) * hourly_cost + (tard / 60.0) * job_wt[j];
        busy += s_min + job_proc[j];
        cur_t = end;
        prev_fam = fam;
    }
    if busy > ot_thresh {
        total_cost += ((busy - ot_thresh) / 60.0) * ot_cost_hr;
    }
    total_cost
}

/// High-speed native Simulated Annealing swap optimizer for single-machine sequencing (GIL-free).
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn fast_annealing_sequence(
    py: Python<'_>,
    init_seq: Vec<usize>,
    avail_from: f64,
    init_fam: usize,
    hourly_cost: f64,
    ot_thresh: f64,
    ot_cost_hr: f64,
    n_fam: usize,
    setup_min: Vec<f64>,
    setup_cost: Vec<f64>,
    job_fam: Vec<usize>,
    job_rel: Vec<f64>,
    job_due: Vec<f64>,
    job_wt: Vec<f64>,
    job_proc: Vec<f64>,
    iterations: usize,
    seed: u64,
) -> PyResult<(Vec<usize>, f64)> {
    let n = init_seq.len();
    if n <= 1 {
        let c = eval_single_machine_seq(
            &init_seq,
            avail_from,
            init_fam,
            hourly_cost,
            ot_thresh,
            ot_cost_hr,
            n_fam,
            &setup_min,
            &setup_cost,
            &job_fam,
            &job_rel,
            &job_due,
            &job_wt,
            &job_proc,
        );
        return Ok((init_seq, c));
    }

    let result = py.allow_threads(|| {
        let mut cur = init_seq;
        let mut cur_cost = eval_single_machine_seq(
            &cur,
            avail_from,
            init_fam,
            hourly_cost,
            ot_thresh,
            ot_cost_hr,
            n_fam,
            &setup_min,
            &setup_cost,
            &job_fam,
            &job_rel,
            &job_due,
            &job_wt,
            &job_proc,
        );
        let mut best = cur.clone();
        let mut best_cost = cur_cost;

        let mut rng_state = seed ^ 0x9E37_79B9_7F4A_7C15;
        let mut next_u64 = || -> u64 {
            rng_state ^= rng_state << 13;
            rng_state ^= rng_state >> 7;
            rng_state ^= rng_state << 17;
            rng_state
        };

        let mut temp = (cur_cost * 0.05).max(500.0);
        let cooling = 0.995f64;

        for _ in 0..iterations {
            let i = (next_u64() as usize) % n;
            let j = (next_u64() as usize) % n;
            if i == j {
                continue;
            }
            cur.swap(i, j);
            let cand_cost = eval_single_machine_seq(
                &cur,
                avail_from,
                init_fam,
                hourly_cost,
                ot_thresh,
                ot_cost_hr,
                n_fam,
                &setup_min,
                &setup_cost,
                &job_fam,
                &job_rel,
                &job_due,
                &job_wt,
                &job_proc,
            );
            let delta = cand_cost - cur_cost;
            let u = ((next_u64() >> 11) as f64) / ((1u64 << 53) as f64);
            if delta <= 0.0 || (-delta / temp).exp() > u {
                cur_cost = cand_cost;
                if cand_cost < best_cost {
                    best_cost = cand_cost;
                    best = cur.clone();
                }
            } else {
                cur.swap(i, j);
            }
            temp = (temp * cooling).max(0.5);
        }
        (best, best_cost)
    });

    Ok(result)
}

#[pyfunction]
pub fn core_info() -> String {
    "optiforge_core 0.1.0 (Rust PyO3 abi3, SparseHypercube + Native SA)".to_string()
}

#[pymodule]
fn optiforge_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<SparseHypercube>()?;
    m.add_function(wrap_pyfunction!(fast_annealing_sequence, m)?)?;
    m.add_function(wrap_pyfunction!(core_info, m)?)?;
    Ok(())
}
