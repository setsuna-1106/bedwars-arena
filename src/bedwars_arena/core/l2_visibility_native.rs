//! Batched L2 visibility and swept geometry.

mod l2_data_native;

use std::collections::HashMap;
use std::ffi::c_char;
use std::slice;

#[derive(Default)]
#[repr(C)]
pub struct Work {
    bed_checks: usize,
    observer_checks: usize,
    rays: usize,
    obstacle_checks: usize,
    queries: usize,
}

fn axis_times(start: f64, delta: f64, low: f64, high: f64) -> (f64, f64) {
    let a = (low - start) / delta;
    let b = (high - start) / delta;
    (a.min(b), a.max(b))
}

fn open_axis(start: f64, delta: f64, low: f64, high: f64) -> Option<(f64, f64)> {
    if delta == 0.0 {
        return (low < start && start < high).then_some((f64::NEG_INFINITY, f64::INFINITY));
    }
    Some(axis_times(start, delta, low, high))
}

fn enters_interior(start: [f64; 2], delta: [f64; 2], block: [i32; 3]) -> bool {
    let [x, z] = [f64::from(block[0]), f64::from(block[1])];
    let Some(x) = open_axis(start[0], delta[0], x, x + 1.0) else {
        return false;
    };
    let enter = 0.0_f64.max(x.0);
    let exit = 1.0_f64.min(x.1);
    if enter >= exit {
        return false;
    }
    open_axis(start[1], delta[1], z, z + 1.0).is_some_and(|z| enter.max(z.0) < exit.min(z.1))
}

fn point_visible(
    target: [f64; 2],
    observers: &[[f64; 2]],
    obstacles: &[[i32; 3]],
    ignore: Option<usize>,
    radius_squared: f64,
    radius_margin: f64,
    work: &mut Work,
) -> Option<bool> {
    for &start in observers {
        work.observer_checks += 1;
        let delta = [target[0] - start[0], target[1] - start[1]];
        let distance_squared = delta[0] * delta[0] + delta[1] * delta[1];
        if (distance_squared - radius_squared).abs() <= radius_margin {
            return None;
        }
        if distance_squared > radius_squared {
            continue;
        }
        work.rays += 1;
        let occluded = obstacles.iter().enumerate().any(|(index, &block)| {
            work.obstacle_checks += 1;
            Some(index) != ignore && enters_interior(start, delta, block)
        });
        if !occluded {
            return Some(true);
        }
    }
    Some(false)
}

fn scan_cells(
    cells: &[[i32; 2]],
    observers: &[[f64; 2]],
    obstacles: &[[i32; 3]],
    bed_count: usize,
    radius_squared: f64,
    visible: &mut [u8],
) -> Option<Work> {
    let mut ignored = HashMap::with_capacity(obstacles.len());
    for (index, &[x, z, bed_visit]) in obstacles.iter().enumerate() {
        if bed_visit == 0 {
            ignored.insert([x, z], (Some(index), 0));
        } else {
            ignored
                .entry([x, z])
                .or_insert((Some(index), bed_visit as usize));
        }
    }
    let mut work = Work {
        queries: cells.len(),
        ..Work::default()
    };
    // CPython's float power can round differently from multiplication.
    // Let Python handle pairs close enough to the radius for that to matter.
    let radius_margin = 32.0 * f64::EPSILON * radius_squared.max(1.0);
    for (&cell, flag) in cells.iter().zip(visible.iter_mut()) {
        let (ignore, bed_checks) = ignored.get(&cell).copied().unwrap_or((None, bed_count));
        work.bed_checks += bed_checks;
        let target = [f64::from(cell[0]) + 0.5, f64::from(cell[1]) + 0.5];
        *flag = u8::from(point_visible(
            target,
            observers,
            obstacles,
            ignore,
            radius_squared,
            radius_margin,
            &mut work,
        )?);
    }
    Some(work)
}

/// Test entity positions in insertion order, without ignoring any obstacle.
/// # Safety
/// The pointers are valid for the given lengths and the two outputs do not
/// alias each other or any input. All positions are finite and map-bounded.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_visible_points(
    points: *const [f64; 2],
    count: usize,
    observers: *const [f64; 2],
    observer_count: usize,
    obstacles: *const [i32; 3],
    obstacle_count: usize,
    radius_squared: f64,
    visible: *mut u8,
    output: *mut Work,
) -> i32 {
    let points = unsafe { slice::from_raw_parts(points, count) };
    let observers = unsafe { slice::from_raw_parts(observers, observer_count) };
    let obstacles = unsafe { slice::from_raw_parts(obstacles, obstacle_count) };
    let visible = unsafe { slice::from_raw_parts_mut(visible, count) };
    let margin = 32.0 * f64::EPSILON * radius_squared.max(1.0);
    let mut work = Work {
        queries: count,
        ..Work::default()
    };
    for (&target, flag) in points.iter().zip(visible) {
        let Some(value) = point_visible(
            target,
            observers,
            obstacles,
            None,
            radius_squared,
            margin,
            &mut work,
        ) else {
            return 0;
        };
        *flag = u8::from(value);
    }
    unsafe { output.write(work) };
    1
}

#[repr(C)]
pub struct PathSupport {
    loss: f64,
    intervals: usize,
    candidates: usize,
}

fn path_support(
    ground: &[[i32; 2]],
    start: [f64; 2],
    delta: [f64; 2],
    half: [f64; 2],
) -> PathSupport {
    let mut intervals = Vec::new();
    let mut end = 0.0_f64;
    for &[x, z] in ground {
        let x = f64::from(x);
        let z = f64::from(z);
        let Some((x0, x1)) = open_axis(start[0], delta[0], x - half[0], x + 1.0 + half[0]) else {
            continue;
        };
        let Some((z0, z1)) = open_axis(start[1], delta[1], z - half[1], z + 1.0 + half[1]) else {
            continue;
        };
        let lo = x0.max(z0);
        let hi = x1.min(z1);
        if lo < hi && hi >= 0.0 && lo <= 1.0 {
            intervals.push((lo, hi));
            if lo < 0.0 {
                end = end.max(hi);
            }
        }
    }
    let mut result = PathSupport {
        loss: 0.0,
        intervals: intervals.len(),
        candidates: 0,
    };
    if end > 0.0 {
        // All endpoints are finite or infinite, so comparisons are defined.
        intervals.sort_unstable_by(|a, b| a.partial_cmp(b).unwrap());
        for (lo, hi) in intervals {
            result.candidates += 1;
            if lo >= end {
                break;
            }
            end = end.max(hi);
        }
        result.loss = if end > 1.0 { f64::INFINITY } else { end };
    }
    result
}

fn projectile_entry(start: [f64; 2], delta: [f64; 2], cell: [i32; 2]) -> Option<f64> {
    let mut enter = 0.0_f64;
    let mut exit = 1.0_f64;
    for axis in 0..2 {
        let low = f64::from(cell[axis]);
        let high = low + 1.0;
        if delta[axis] == 0.0 {
            if start[axis] < low || start[axis] > high {
                return None;
            }
        } else {
            let (first, last) = axis_times(start[axis], delta[axis], low, high);
            if first > enter {
                enter = first;
            }
            exit = exit.min(last);
            if enter > exit {
                return None;
            }
        }
    }
    (exit > 0.0).then_some(enter)
}

#[no_mangle]
pub extern "C" fn bedwars_l2_visibility_source() -> *const c_char {
    concat!(env!("BEDWARS_L2_VISIBILITY_SOURCE_SHA256"), "\0")
        .as_ptr()
        .cast()
}

/// Return 1 on success or 0 when the caller should use Python.
///
/// # Safety
/// Pointers must refer to aligned arrays with the given lengths for the call.
/// The output array and work counters must not alias any input or each other.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_visible_cells(
    cells: *const [i32; 2],
    cell_count: usize,
    observers: *const [f64; 2],
    observer_count: usize,
    obstacles: *const [i32; 3],
    obstacle_count: usize,
    bed_count: usize,
    radius_squared: f64,
    visible: *mut u8,
    work: *mut Work,
) -> i32 {
    if cell_count > 14_400
        || observer_count > 3
        || obstacle_count > 14_404
        || bed_count > obstacle_count
        || !radius_squared.is_finite()
        || radius_squared <= 0.0
        || cells.is_null()
        || observers.is_null()
        || obstacles.is_null()
        || visible.is_null()
        || work.is_null()
    {
        return 0;
    }
    let result = scan_cells(
        unsafe { slice::from_raw_parts(cells, cell_count) },
        unsafe { slice::from_raw_parts(observers, observer_count) },
        unsafe { slice::from_raw_parts(obstacles, obstacle_count) },
        bed_count,
        radius_squared,
        unsafe { slice::from_raw_parts_mut(visible, cell_count) },
    );
    if let Some(result) = result {
        unsafe { work.write(result) };
        return 1;
    }
    0
}

/// Scan the sorted union of clipped observer rectangles and write visible cells.
/// # Safety
/// All pointers refer to disjoint, aligned arrays of their stated sizes. The
/// rectangle input is nonempty, in map bounds, and the output has `capacity`
/// cells. There are at most three observers.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_visible_rectangles(
    rectangles: *const [i32; 4],
    rectangle_count: usize,
    observers: *const [f64; 2],
    observer_count: usize,
    obstacles: *const [i32; 3],
    obstacle_count: usize,
    bed_count: usize,
    radius_squared: f64,
    output: *mut [i32; 2],
    capacity: usize,
    work: *mut Work,
) -> i32 {
    let rectangles = unsafe { slice::from_raw_parts(rectangles, rectangle_count) };
    let Some(left) = rectangles.iter().map(|r| r[0]).min() else {
        return 0;
    };
    let right = rectangles.iter().map(|r| r[1]).max().unwrap();
    let bottom = rectangles.iter().map(|r| r[2]).min().unwrap();
    let top = rectangles.iter().map(|r| r[3]).max().unwrap();
    let mut cells = Vec::with_capacity(capacity);
    for x in left..=right {
        for z in bottom..=top {
            if rectangles
                .iter()
                .any(|r| r[0] <= x && x <= r[1] && r[2] <= z && z <= r[3])
            {
                cells.push([x, z]);
            }
        }
    }
    let mut flags = vec![0; cells.len()];
    let Some(result) = scan_cells(
        &cells,
        unsafe { slice::from_raw_parts(observers, observer_count) },
        unsafe { slice::from_raw_parts(obstacles, obstacle_count) },
        bed_count,
        radius_squared,
        &mut flags,
    ) else {
        return -1;
    };
    let output = unsafe { slice::from_raw_parts_mut(output, capacity) };
    let mut count = 0;
    for (cell, flag) in cells.into_iter().zip(flags) {
        if flag == 1 {
            output[count] = cell;
            count += 1;
        }
    }
    unsafe { work.write(result) };
    count as i32
}

/// Return 1 on success. An infinite loss means the full path is supported.
///
/// # Safety
/// `ground` must point to an aligned array of `count` cells and `output` to
/// a writable, disjoint `PathSupport` for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_path_support(
    ground: *const [i32; 2],
    count: usize,
    x: f64,
    z: f64,
    dx: f64,
    dz: f64,
    half_x: f64,
    half_z: f64,
    output: *mut PathSupport,
) -> i32 {
    if ground.is_null()
        || output.is_null()
        || count > 14_400
        || ![x, z, dx, dz, half_x, half_z].iter().all(|n| n.is_finite())
        || half_x <= 0.0
        || half_z <= 0.0
    {
        return 0;
    }
    let ground = unsafe { slice::from_raw_parts(ground, count) };
    unsafe { output.write(path_support(ground, [x, z], [dx, dz], [half_x, half_z])) };
    1
}

/// Return the first terrain hit, infinity on a miss or NaN for invalid input.
///
/// # Safety
/// `obstacles` must point to an aligned array of `count` cells for the call.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_projectile_sweep(
    obstacles: *const [i32; 2],
    count: usize,
    x: f64,
    z: f64,
    dx: f64,
    dz: f64,
) -> f64 {
    if obstacles.is_null() || count > 14_404 || ![x, z, dx, dz].iter().all(|n| n.is_finite()) {
        return f64::NAN;
    }
    let obstacles = unsafe { slice::from_raw_parts(obstacles, count) };
    obstacles
        .iter()
        .filter_map(|&cell| projectile_entry([x, z], [dx, dz], cell))
        .fold(f64::INFINITY, f64::min)
}

/// Mark overlapping player/ground-item pairs in player-major order.
///
/// # Safety
/// `boxes`, `items` and `pairs` are nonoverlapping arrays with respectively
/// `players`, `ground` and `players * ground` elements. Dimensions are bounded
/// by the caller and positions lie in the validated map.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_pickup_pairs(
    boxes: *const [f64; 4],
    players: usize,
    items: *const [f64; 2],
    ground: usize,
    pairs: *mut u8,
) {
    if players == 0 || ground == 0 {
        return;
    }
    let boxes = unsafe { std::slice::from_raw_parts(boxes, players) };
    let items = unsafe { std::slice::from_raw_parts(items, ground) };
    let pairs = unsafe { std::slice::from_raw_parts_mut(pairs, players * ground) };
    for (&[min_x, max_x, min_z, max_z], row) in boxes.iter().zip(pairs.chunks_exact_mut(ground)) {
        for (&[x, z], visible) in items.iter().zip(row) {
            *visible = u8::from(min_x <= x && x <= max_x && min_z <= z && z <= max_z);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wall_cell_is_visible_and_blocks_cells_behind_it() {
        let mut flags = [0; 3];
        let work = scan_cells(
            &[[1, 0], [2, 0], [2, 1]],
            &[[0.5, 0.5]],
            &[[1, 0, 0], [3, 0, 1]],
            1,
            144.0,
            &mut flags,
        )
        .unwrap();
        assert_eq!(flags, [1, 0, 0]);
        assert_eq!(work.bed_checks, 2);
        assert_eq!(work.observer_checks, 3);
        assert_eq!(work.rays, 3);
        assert_eq!(work.obstacle_checks, 4);
    }

    #[test]
    fn rays_along_edges_and_into_corners_do_not_enter_the_block() {
        let block = [1, 1, 0];
        assert!(!enters_interior([0.0, 1.0], [3.0, 0.0], block));
        assert!(!enters_interior([0.0, 0.0], [1.0, 1.0], block));
        assert!(enters_interior([0.0, 0.0], [1.5, 1.5], block));
    }

    #[test]
    fn rounded_radius_boundary_is_checked_by_python() {
        assert!(scan_cells(&[[0, 0]], &[[12.5, 0.5]], &[], 0, 144.0, &mut [0]).is_none());
    }

    #[test]
    fn support_intervals_must_overlap_to_cross_a_gap() {
        let start = [0.5, 0.5];
        let delta = [2.0, 0.0];
        let half = [0.5, 0.5];
        let gap = path_support(&[[0, 0], [2, 0]], start, delta, half);
        assert_eq!(gap.loss, 0.5);
        assert_eq!((gap.intervals, gap.candidates), (2, 2));
        assert_eq!(
            path_support(&[[0, 0], [1, 0], [2, 0]], start, delta, half).loss,
            f64::INFINITY
        );
        let edge = path_support(&[[0, 0]], [-0.5, 0.5], [0.0, 0.0], half);
        assert_eq!((edge.loss, edge.intervals, edge.candidates), (0.0, 0, 0));
    }

    #[test]
    fn projectile_can_hit_at_the_end_or_while_grazing() {
        assert_eq!(projectile_entry([0.0, 0.0], [1.0, 1.0], [1, 1]), Some(1.0));
        assert_eq!(projectile_entry([0.0, 1.0], [2.0, 0.0], [1, 1]), Some(0.5));
        assert_eq!(projectile_entry([1.5, 1.5], [1.0, 0.0], [1, 1]), Some(0.0));
        assert_eq!(projectile_entry([1.0, 1.5], [-1.0, 0.0], [1, 1]), None);
    }
}
