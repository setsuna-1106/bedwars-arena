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

struct Observer {
    position: [f64; 2],
    near_obstacles: Vec<usize>,
}

fn prepare_observers(
    observers: &[[f64; 2]],
    obstacles: &[[i32; 3]],
    radius_squared: f64,
) -> Vec<Observer> {
    // Every tested sight line ends within the visibility radius. Leave a
    // whole cell of margin for the distance and endpoint rounding checks.
    let reach = radius_squared.sqrt() + 1.0;
    observers
        .iter()
        .map(|&position| {
            let [x, z] = position;
            let near_obstacles = obstacles
                .iter()
                .enumerate()
                .filter_map(|(i, &[a, b, _])| {
                    let a = f64::from(a);
                    let b = f64::from(b);
                    (a <= x + reach
                        && x - reach <= a + 1.0
                        && b <= z + reach
                        && z - reach <= b + 1.0)
                        .then_some(i)
                })
                .collect();
            Observer {
                position,
                near_obstacles,
            }
        })
        .collect()
}

fn point_visible(
    target: [f64; 2],
    observers: &[Observer],
    obstacles: &[[i32; 3]],
    ignore: Option<usize>,
    radius_squared: f64,
    radius_margin: f64,
    work: &mut Work,
) -> Option<bool> {
    for observer in observers {
        work.observer_checks += 1;
        let start = observer.position;
        let delta = [target[0] - start[0], target[1] - start[1]];
        let distance_squared = delta[0] * delta[0] + delta[1] * delta[1];
        if (distance_squared - radius_squared).abs() <= radius_margin {
            return None;
        }
        if distance_squared > radius_squared {
            continue;
        }
        work.rays += 1;
        // The logical visit count includes earlier obstacles rejected by the
        // radius bound. Indices still refer to their original scan order.
        let blocker = observer.near_obstacles.iter().copied().find(|&index| {
            Some(index) != ignore && enters_interior(start, delta, obstacles[index])
        });
        work.obstacle_checks += blocker.map_or(obstacles.len(), |index| index + 1);
        if blocker.is_none() {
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
    let observers = prepare_observers(observers, obstacles, radius_squared);
    for (&cell, flag) in cells.iter().zip(visible.iter_mut()) {
        let (ignore, bed_checks) = ignored.get(&cell).copied().unwrap_or((None, bed_count));
        work.bed_checks += bed_checks;
        let target = [f64::from(cell[0]) + 0.5, f64::from(cell[1]) + 0.5];
        *flag = u8::from(point_visible(
            target,
            &observers,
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
    let observers = prepare_observers(observers, obstacles, radius_squared);
    for (&target, flag) in points.iter().zip(visible) {
        let Some(value) = point_visible(
            target,
            &observers,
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
    ground: impl IntoIterator<Item = [i32; 2]>,
    start: [f64; 2],
    delta: [f64; 2],
    half: [f64; 2],
) -> PathSupport {
    let mut intervals = Vec::new();
    let mut end = 0.0_f64;
    for [x, z] in ground {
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

fn projectile_entry(start: [f64; 2], delta: [f64; 2], low: [f64; 2], high: [f64; 2]) -> Option<f64> {
    let mut enter = 0.0_f64;
    let mut exit = 1.0_f64;
    for axis in 0..2 {
        let low = low[axis];
        let high = high[axis];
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

fn scan_rectangles(
    rectangles: &[[i32; 4]],
    observers: &[[f64; 2]],
    obstacles: &[[i32; 3]],
    bed_count: usize,
    radius_squared: f64,
    mut visible: impl FnMut([i32; 2]),
) -> Option<Work> {
    let mut ordered = [[0; 4]; 3];
    let ordered = &mut ordered[..rectangles.len()];
    ordered.copy_from_slice(rectangles);
    ordered.sort_unstable_by_key(|r| r[2]);
    let Some(left) = ordered.iter().map(|r| r[0]).min() else {
        return Some(Work::default());
    };
    let right = ordered.iter().map(|r| r[1]).max().unwrap();
    let observers = prepare_observers(observers, obstacles, radius_squared);
    let margin = 32.0 * f64::EPSILON * radius_squared.max(1.0);
    let mut result = Work::default();
    let mut cursor = 0;
    for x in left..=right {
        let mut previous_top = i32::MIN;
        for &[l, r, bottom, top] in ordered.iter() {
            if x < l || r < x || top <= previous_top {
                continue;
            }
            for z in bottom.max(previous_top + 1)..=top {
                let cell = [x, z];
                while cursor < obstacles.len() && obstacles[cursor][..2] < cell[..] {
                    cursor += 1;
                }
                let mut ignore = None;
                let mut beds = bed_count;
                while cursor < obstacles.len() && obstacles[cursor][..2] == cell[..] {
                    let visit = obstacles[cursor][2];
                    if ignore.is_none() || visit == 0 {
                        ignore = Some(cursor);
                        beds = visit as usize;
                    }
                    cursor += 1;
                }
                result.queries += 1;
                result.bed_checks += beds;
                let target = [f64::from(x) + 0.5, f64::from(z) + 0.5];
                if point_visible(target, &observers, obstacles, ignore, radius_squared, margin, &mut result)? {
                    visible(cell);
                }
            }
            previous_top = top;
        }
    }
    Some(result)
}

/// Scan the sorted union of clipped observer rectangles and write visible cells.
/// # Safety
/// All pointers refer to disjoint, aligned arrays of their stated sizes. The
/// rectangle input is nonempty and restricted to the bounded map coordinates
/// accepted by the caller. The output has room for the complete union. The
/// obstacles are sorted by coordinate, then by bed order, with a wall last.
/// There are at most three rectangles and three observers.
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
    let observers = unsafe { slice::from_raw_parts(observers, observer_count) };
    let obstacles = unsafe { slice::from_raw_parts(obstacles, obstacle_count) };
    let output = unsafe { slice::from_raw_parts_mut(output, capacity) };
    let mut count = 0;
    match scan_rectangles(rectangles, observers, obstacles, bed_count, radius_squared, |cell| {
        output[count] = cell;
        count += 1;
    }) {
        Some(result) => {
            unsafe { work.write(result) };
            count as i32
        }
        None => -1,
    }
}

/// Scan clipped rectangles directly into coordinate-sorted dense grid offsets.
/// # Safety
/// Inputs obey the requirements of `bedwars_l2_visible_rectangles`. The
/// rectangles lie inside the grid and every grid offset fits in a `u16`.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_visible_rectangles_offsets(
    rectangles: *const [i32; 4],
    rectangle_count: usize,
    observers: *const [f64; 2],
    observer_count: usize,
    obstacles: *const [i32; 3],
    obstacle_count: usize,
    bed_count: usize,
    radius_squared: f64,
    min_x: i32,
    min_z: i32,
    depth: usize,
    output: *mut u16,
    capacity: usize,
    work: *mut Work,
) -> i32 {
    let rectangles = unsafe { slice::from_raw_parts(rectangles, rectangle_count) };
    let observers = unsafe { slice::from_raw_parts(observers, observer_count) };
    let obstacles = unsafe { slice::from_raw_parts(obstacles, obstacle_count) };
    let output = unsafe { slice::from_raw_parts_mut(output, capacity) };
    let mut count = 0;
    match scan_rectangles(rectangles, observers, obstacles, bed_count, radius_squared, |[x, z]| {
        output[count] = ((x - min_x) as usize * depth + (z - min_z) as usize) as u16;
        count += 1;
    }) {
        Some(result) => {
            unsafe { work.write(result) };
            count as i32
        }
        None => -1,
    }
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
    unsafe { output.write(path_support(ground.iter().copied(), [x, z], [dx, dz], [half_x, half_z])) };
    1
}

#[repr(C)]
pub struct ClearMotion {
    support_cells: usize,
    path: PathSupport,
}

/// Compute the common collision-free movement case using a packed support grid.
/// Return zero for starting overlap, an unsupported start, or any swept contact.
///
/// # Safety
/// All pointers are valid and disjoint. Ground has one byte per cell in the
/// bounded grid, obstacles has the stated number of boxes, and both use the
/// exact coordinates of the Python terrain and its four boundary edges.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_clear_motion(
    ground: *const u8,
    bounds: *const [i32; 4],
    ground_count: usize,
    obstacles: *const [f64; 4],
    obstacle_count: usize,
    x: f64,
    z: f64,
    dx: f64,
    dz: f64,
    half_x: f64,
    half_z: f64,
    output: *mut ClearMotion,
) -> i32 {
    let [left, right, bottom, top] = unsafe { *bounds };
    let depth = (top - bottom) as usize;
    let area = (right - left) as usize * depth;
    let grid = unsafe { slice::from_raw_parts(ground, area) };
    let obstacles = unsafe { slice::from_raw_parts(obstacles, obstacle_count) };
    let [min_x, max_x, min_z, max_z] = [x - half_x, x + half_x, z - half_z, z + half_z];
    if min_x >= max_x || min_z >= max_z {
        return 0;
    }
    if obstacles.iter().any(|&[a, b, c, d]| {
        min_x < b && a < max_x && min_z < d && c < max_z
    }) {
        return 0;
    }
    let occupied = |i: i32, j: i32| {
        left <= i
            && i < right
            && bottom <= j
            && j < top
            && grid[(i - left) as usize * depth + (j - bottom) as usize] != 0
    };
    let rows = min_x.floor() as i32..max_x.ceil() as i32;
    let cols = min_z.floor() as i32..max_z.ceil() as i32;
    if rows.len().saturating_mul(cols.len()) > ground_count {
        return 0;
    }
    let Some(support_cells) = rows
        .flat_map(|i| cols.clone().map(move |j| (i, j)))
        .position(|(i, j)| occupied(i, j))
        .map(|index| index + 1)
    else {
        return 0;
    };
    for &[a, b, c, d] in obstacles {
        let Some(ix) = open_axis(x, dx, a - half_x, b + half_x) else {
            continue;
        };
        if ix.0 > 1.0 || ix.1 <= 0.0 {
            continue;
        }
        let Some(iz) = open_axis(z, dz, c - half_z, d + half_z) else {
            continue;
        };
        let entry = ix.0.max(iz.0);
        if entry <= 1.0 && ix.1.min(iz.1) > entry.max(0.0) {
            return 0;
        }
    }
    let end_x = x + dx;
    let end_z = z + dz;
    let row_start = left.max((x.min(end_x) - half_x).floor() as i32 - 1);
    let row_end = right.min((x.max(end_x) + half_x).ceil() as i32 + 1);
    let col_start = bottom.max((z.min(end_z) - half_z).floor() as i32 - 1);
    let col_end = top.min((z.max(end_z) + half_z).ceil() as i32 + 1);
    let cells = (row_start..row_end).flat_map(|i| {
        (col_start..col_end)
            .filter(move |&j| occupied(i, j))
            .map(move |j| [i, j])
    });
    let path = path_support(cells, [x, z], [dx, dz], [half_x, half_z]);
    unsafe { output.write(ClearMotion { support_cells, path }) };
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
        .filter_map(|&[a, b]| {
            let (a, b) = (f64::from(a), f64::from(b));
            projectile_entry([x, z], [dx, dz], [a, b], [a + 1.0, b + 1.0])
        })
        .fold(f64::INFINITY, f64::min)
}

/// Return the first roster-ordered player at the earliest projectile contact.
///
/// # Safety
/// `boxes` points to `count` aligned, finite boxes with positive dimensions
/// and `fraction` is writable, disjoint from the input.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_projectile_target(
    boxes: *const [f64; 4],
    count: usize,
    x: f64,
    z: f64,
    dx: f64,
    dz: f64,
    fraction: *mut f64,
) -> isize {
    let boxes = unsafe { slice::from_raw_parts(boxes, count) };
    let mut earliest = f64::INFINITY;
    let mut first = -1;
    for (index, &[a, b, c, d]) in boxes.iter().enumerate() {
        if let Some(at) = projectile_entry([x, z], [dx, dz], [a, c], [b, d]) {
            if at < earliest {
                first = index as isize;
                earliest = at;
            }
        }
    }
    unsafe { fraction.write(earliest) };
    first
}

/// Return overlapping player/ground-item indices in player-major order.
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
    pairs: *mut u16,
) -> usize {
    if players == 0 || ground == 0 || players.saturating_mul(ground) > 65_536 {
        return 0;
    }
    let boxes = unsafe { std::slice::from_raw_parts(boxes, players) };
    let items = unsafe { std::slice::from_raw_parts(items, ground) };
    let pairs = unsafe { std::slice::from_raw_parts_mut(pairs, players * ground) };
    let mut length = 0;
    for (row, &[min_x, max_x, min_z, max_z]) in boxes.iter().enumerate() {
        for (col, &[x, z]) in items.iter().enumerate() {
            if min_x <= x && x <= max_x && min_z <= z && z <= max_z {
                pairs[length] = (row * ground + col) as u16;
                length += 1;
            }
        }
    }
    length
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clear_motion_keeps_support_and_defers_swept_contact() {
        let ground = [1; 9];
        let bounds = [-1, 2, -1, 2];
        let obstacles = [[1.0, 2.0, 0.0, 1.0]];
        let mut result = std::mem::MaybeUninit::<ClearMotion>::uninit();
        let status = unsafe {
            bedwars_l2_clear_motion(
                ground.as_ptr(), &bounds, ground.len(), obstacles.as_ptr(), obstacles.len(),
                0.2, 0.1, 0.3, 0.0, 0.3, 0.3, result.as_mut_ptr(),
            )
        };
        assert_eq!(status, 1);
        let result = unsafe { result.assume_init() };
        assert_eq!(result.support_cells, 1);
        assert_eq!(result.path.loss, f64::INFINITY);

        let mut result = std::mem::MaybeUninit::<ClearMotion>::uninit();
        let status = unsafe {
            bedwars_l2_clear_motion(
                ground.as_ptr(), &bounds, ground.len(), obstacles.as_ptr(), obstacles.len(),
                0.2, 0.1, 0.9, 0.0, 0.3, 0.3, result.as_mut_ptr(),
            )
        };
        assert_eq!(status, 0);
    }

    #[test]
    fn pickup_pairs_keep_player_and_item_order_with_closed_edges() {
        let boxes = [[0.0, 2.0, 0.0, 2.0], [-2.0, 0.0, -2.0, 0.0]];
        let items = [[0.0, 0.0], [-2.0, -2.0], [2.0, 2.0], [3.0, 3.0]];
        let mut pairs = [0; 8];
        let count = unsafe {
            bedwars_l2_pickup_pairs(
                boxes.as_ptr(),
                boxes.len(),
                items.as_ptr(),
                items.len(),
                pairs.as_mut_ptr(),
            )
        };
        assert_eq!(&pairs[..count], &[0, 2, 4, 5]);
    }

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
    fn rectangle_union_matches_explicit_cells_with_sorted_obstacles() {
        let rectangles = [[6, 7, -2, -1], [-3, 2, -2, 2], [-1, 4, 0, 3]];
        let observers = [[-1.25, -0.75], [3.25, 1.125]];
        let obstacles = [[-3, -2, 2], [-3, -2, 0], [0, 0, 1], [1, 2, 0], [90, 90, 0]];
        let mut cells = vec![];
        for x in -3..=7 {
            for z in -2..=3 {
                if rectangles
                    .iter()
                    .any(|&[l, r, b, t]| l <= x && x <= r && b <= z && z <= t)
                {
                    cells.push([x, z]);
                }
            }
        }
        let mut flags = vec![0; cells.len()];
        let mut output = vec![[0; 2]; cells.len()];
        let squared = 32.0;
        let expected = scan_cells(&cells, &observers, &obstacles, 2, squared, &mut flags).unwrap();
        let mut work = Work::default();
        let count = unsafe {
            bedwars_l2_visible_rectangles(
                rectangles.as_ptr(),
                rectangles.len(),
                observers.as_ptr(),
                observers.len(),
                obstacles.as_ptr(),
                obstacles.len(),
                2,
                squared,
                output.as_mut_ptr(),
                output.len(),
                &mut work,
            )
        };
        let visible: Vec<_> = cells
            .into_iter()
            .zip(flags)
            .filter_map(|(cell, flag)| (flag > 0).then_some(cell))
            .collect();
        assert_eq!(&output[..count as usize], visible);
        assert_eq!(work.queries, expected.queries);
        assert_eq!(work.bed_checks, expected.bed_checks);
        assert_eq!(work.rays, expected.rays);
        assert_eq!(work.observer_checks, expected.observer_checks);
        assert_eq!(work.obstacle_checks, expected.obstacle_checks);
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
        let gap = path_support([[0, 0], [2, 0]], start, delta, half);
        assert_eq!(gap.loss, 0.5);
        assert_eq!((gap.intervals, gap.candidates), (2, 2));
        assert_eq!(
            path_support([[0, 0], [1, 0], [2, 0]], start, delta, half).loss,
            f64::INFINITY
        );
        let edge = path_support([[0, 0]], [-0.5, 0.5], [0.0, 0.0], half);
        assert_eq!((edge.loss, edge.intervals, edge.candidates), (0.0, 0, 0));
    }

    #[test]
    fn projectile_can_hit_at_the_end_or_while_grazing() {
        let cell = |start, delta| projectile_entry(start, delta, [1.0, 1.0], [2.0, 2.0]);
        assert_eq!(cell([0.0, 0.0], [1.0, 1.0]), Some(1.0));
        assert_eq!(cell([0.0, 1.0], [2.0, 0.0]), Some(0.5));
        assert_eq!(cell([1.5, 1.5], [1.0, 0.0]), Some(0.0));
        assert_eq!(cell([1.0, 1.5], [-1.0, 0.0]), None);
    }

    #[test]
    fn projectile_players_keep_roster_order_on_ties() {
        let boxes = [[2.0, 3.0, -1.0, 0.0], [1.0, 2.0, -0.3, 0.3], [1.0, 2.0, 0.0, 1.0]];
        let mut at = f64::NAN;
        let first = unsafe {
            bedwars_l2_projectile_target(boxes.as_ptr(), boxes.len(), 0.0, 0.0, 3.0, 0.0, &mut at)
        };
        assert_eq!(first, 1);
        assert_eq!(at, 1.0 / 3.0);
    }
}


/// Return the first 1-based blocker rank, or zero for a clear ray.
///
/// # Safety
/// `obstacles` points to `count` valid unit coordinates in traversal order.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_los_blocker(
    obstacles: *const [i32; 2],
    count: usize,
    x: f64,
    z: f64,
    dx: f64,
    dz: f64,
    ignore: isize,
) -> usize {
    let obstacles = unsafe { slice::from_raw_parts(obstacles, count) };
    obstacles
        .iter()
        .enumerate()
        .find_map(|(rank, &[bx, bz])| {
            (rank as isize != ignore && enters_interior([x, z], [dx, dz], [bx, bz, 0]))
                .then_some(rank + 1)
        })
        .unwrap_or(0)
}


#[repr(C)]
pub struct ProjectileBatchHit {
    fraction: f64,
    kind: i32,
    player: i32,
}

/// Check terrain, players and map exit in one batch without charging work.
///
/// # Safety
/// Arrays have the given lengths and bounds has four finite values. Each
/// target mask refers to roster-ordered boxes and all outputs are disjoint.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_projectile_batch(
    obstacles: *const [i32; 2],
    obstacle_count: usize,
    boxes: *const [f64; 4],
    player_count: usize,
    bounds: *const [f64; 4],
    rays: *const [f64; 4],
    targets: *const u16,
    count: usize,
    output: *mut ProjectileBatchHit,
) -> i32 {
    if player_count > 16 || obstacle_count > 14_404 || count > 64 {
        return 0;
    }
    let obstacles = unsafe { slice::from_raw_parts(obstacles, obstacle_count) };
    let boxes = unsafe { slice::from_raw_parts(boxes, player_count) };
    let rays = unsafe { slice::from_raw_parts(rays, count) };
    let targets = unsafe { slice::from_raw_parts(targets, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, count) };
    let [x0, x1, z0, z1] = unsafe { *bounds };

    for ((&[x, z, dx, dz], &mask), hit) in rays.iter().zip(targets).zip(output) {
        if ![x, z, dx, dz].iter().all(|value| value.is_finite()) {
            return 0;
        }
        let (start, delta) = ([x, z], [dx, dz]);
        let mut fraction = obstacles
            .iter()
            .filter_map(|&[a, b]| {
                let (a, b) = (f64::from(a), f64::from(b));
                projectile_entry(start, delta, [a, b], [a + 1.0, b + 1.0])
            })
            .fold(f64::INFINITY, f64::min);
        let mut kind = if fraction.is_finite() { 0 } else { -1 };
        let mut player = -1;
        let mut remaining = mask;
        while remaining != 0 {
            let index = remaining.trailing_zeros() as usize;
            remaining &= remaining - 1;
            let Some(&[a, b, c, d]) = boxes.get(index) else {
                return 0;
            };
            if let Some(at) = projectile_entry(start, delta, [a, c], [b, d]) {
                if at < fraction {
                    fraction = at;
                    kind = 1;
                    player = index as i32;
                }
            }
        }
        for (value, step, low, high) in [(x, dx, x0, x1), (z, dz, z0, z1)] {
            let end = value + step;
            if !end.is_finite() {
                return 0;
            }
            let at = if step > 0.0 && end >= high {
                (high - value) / step
            } else if step < 0.0 && end < low {
                (low - value) / step
            } else {
                continue;
            };
            if at < fraction {
                fraction = at;
                kind = 2;
                player = -1;
            }
        }
        *hit = ProjectileBatchHit { fraction, kind, player };
    }
    1
}


#[cfg(test)]
mod projectile_batch_tests {
    use super::*;

    #[test]
    fn projectile_batch_keeps_terrain_and_roster_ties_and_signed_exit_time() {
        let obstacles = [[2, 0]];
        let players = [[2.0, 3.0, 0.0, 1.0], [2.0, 3.0, 0.0, 1.0]];
        let bounds = [0.0, 10.0, 0.0, 10.0];
        let rays = [
            [1.0, 0.5, 2.0, 0.0],
            [1.0, 0.5, 1.5, 0.0],
            [0.0, 5.0, -1.0, 0.0],
        ];
        let masks = [0b11, 0b11, 0];
        for obstacle_count in [0, 1] {
            let mut hits = std::array::from_fn::<_, 3, _>(|_| ProjectileBatchHit {
                fraction: 0.0, kind: -1, player: -1,
            });
            let ok = unsafe {
                bedwars_l2_projectile_batch(
                    obstacles.as_ptr(), obstacle_count,
                    players.as_ptr(), players.len(), &bounds,
                    rays.as_ptr(), masks.as_ptr(), rays.len(),
                    hits.as_mut_ptr(),
                )
            };
            assert_eq!(ok, 1);
            assert_eq!(hits[0].fraction, 0.5);
            assert_eq!(hits[0].kind, if obstacle_count == 1 { 0 } else { 1 });
            assert_eq!(hits[0].player, if obstacle_count == 1 { -1 } else { 0 });
            assert_eq!(hits[1].fraction, 1.0 / 1.5);
            assert_eq!(hits[2].kind, 2);
            assert_eq!(hits[2].fraction.to_bits(), (-0.0_f64).to_bits());
        }
    }
}
