//! CPython object kernels. Python supplies stable C-API function pointers and
//! holds the GIL throughout each call. No Python object layout is assumed.

use std::collections::HashMap;
use std::ffi::c_void;
use std::hash::{BuildHasherDefault, Hasher};
use std::io::Write;
use std::sync::OnceLock;
use std::ptr::{null_mut, NonNull};

type Object = *mut c_void;
type ObjectType = unsafe extern "C" fn(Object) -> Object;
static BORROWED_TYPE: OnceLock<ObjectType> = OnceLock::new();

/// Use CPython's borrowed type query when exported by the active interpreter.
///
/// # Safety
/// The pointer is CPython's Py_TYPE and remains live while the library is loaded.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_bind_borrowed_type(query: ObjectType) {
    let _ = BORROWED_TYPE.set(query);
}

#[repr(C)]
pub struct PythonApi {
    object_type: unsafe extern "C" fn(Object) -> Object,
    inc_ref: unsafe extern "C" fn(Object),
    dec_ref: unsafe extern "C" fn(Object),
    dict_copy: unsafe extern "C" fn(Object) -> Object,
    dict_next: unsafe extern "C" fn(Object, *mut isize, *mut Object, *mut Object) -> i32,
    dict_set: unsafe extern "C" fn(Object, Object, Object) -> i32,
    dict_size: unsafe extern "C" fn(Object) -> isize,
    list_slice: unsafe extern "C" fn(Object, isize, isize) -> Object,
    list_size: unsafe extern "C" fn(Object) -> isize,
    list_get: unsafe extern "C" fn(Object, isize) -> Object,
    list_set: unsafe extern "C" fn(Object, isize, Object) -> i32,
    str_len: unsafe extern "C" fn(Object) -> isize,
    long_value: unsafe extern "C" fn(Object, *mut i32) -> i64,
    dict_get: unsafe extern "C" fn(Object, Object) -> Object,
    bytes_new: unsafe extern "C" fn(*const u8, isize) -> Object,
    float_value: unsafe extern "C" fn(Object) -> f64,
    str_utf8: unsafe extern "C" fn(Object, *mut isize) -> *const u8,
    clear_error: unsafe extern "C" fn(),
    object_repr: unsafe extern "C" fn(Object) -> Object,
    set_add: unsafe extern "C" fn(Object, Object) -> i32,
    dict_type: Object,
    list_type: Object,
    str_type: Object,
    int_type: Object,
    float_type: Object,
    bool_type: Object,
    none: Object,
}

// Own a newly returned or explicitly retained reference, including across
// recursive calls. Incomplete output is discarded when a kernel declines.
struct Owned<'a> {
    api: &'a PythonApi,
    ptr: NonNull<c_void>,
}

impl<'a> Owned<'a> {
    fn new(api: &'a PythonApi, pointer: Object) -> Option<Self> {
        Some(Self {
            api,
            ptr: NonNull::new(pointer)?,
        })
    }

    fn retain(api: &'a PythonApi, pointer: Object) -> Option<Self> {
        let owned = Self::new(api, pointer)?;
        unsafe { (api.inc_ref)(pointer) };
        Some(owned)
    }

    fn as_ptr(&self) -> Object {
        self.ptr.as_ptr()
    }

    fn into_ptr(self) -> Object {
        let pointer = self.as_ptr();
        std::mem::forget(self);
        pointer
    }
}

impl Drop for Owned<'_> {
    fn drop(&mut self) {
        unsafe { (self.api.dec_ref)(self.as_ptr()) };
    }
}

enum Kind {
    Dict,
    List,
    Str,
    Int,
    Float,
    Singleton,
}

impl PythonApi {
    // The caller keeps the exact string alive for the lifetime of the view.
    unsafe fn utf8(&self, value: Object) -> Option<&[u8]> {
        let mut size = 0;
        let bytes = unsafe { (self.str_utf8)(value, &mut size) };
        if bytes.is_null() {
            // A lone surrogate cannot be exposed as UTF-8. Leave canonical
            // encoding and its original error ordering to the Python caller.
            unsafe { (self.clear_error)() };
            return None;
        }
        Some(unsafe { std::slice::from_raw_parts(bytes, size as usize) })
    }

    fn kind(&self, value: Object) -> Option<Kind> {
        if value.is_null() {
            return None;
        }
        if value == self.none {
            return Some(Kind::Singleton);
        }
        let owned;
        let ptr = if let Some(query) = BORROWED_TYPE.get() {
            unsafe { query(value) }
        } else {
            owned = Owned::new(self, unsafe { (self.object_type)(value) })?;
            owned.as_ptr()
        };
        if ptr == self.dict_type {
            Some(Kind::Dict)
        } else if ptr == self.list_type {
            Some(Kind::List)
        } else if ptr == self.str_type {
            Some(Kind::Str)
        } else if ptr == self.int_type {
            Some(Kind::Int)
        } else if ptr == self.float_type {
            Some(Kind::Float)
        } else if ptr == self.bool_type {
            Some(Kind::Singleton)
        } else {
            None
        }
    }
}

const MAX_DEPTH: usize = 128;
const MAX_SAFE_INTEGER: i64 = (1 << 53) - 1;

fn plain_state_json(api: &PythonApi, value: Object, previous: Object, depth: usize) -> bool {
    if value == previous {
        return true;
    }
    match api.kind(value) {
        Some(Kind::Str | Kind::Singleton) => true,
        Some(Kind::Int) => {
            let mut overflow = 0;
            let number = unsafe { (api.long_value)(value, &mut overflow) };
            overflow == 0 && (-MAX_SAFE_INTEGER..=MAX_SAFE_INTEGER).contains(&number)
        }
        Some(Kind::Float) => unsafe { (api.float_value)(value) }.is_finite(),
        Some(Kind::List) if depth < MAX_DEPTH => {
            let len = unsafe { (api.list_size)(value) };
            (0..len).all(|index| {
                let child = unsafe { (api.list_get)(value, index) };
                plain_state_json(api, child, null_mut(), depth + 1)
            })
        }
        Some(Kind::Dict) if depth < MAX_DEPTH => {
            let compare = matches!(api.kind(previous), Some(Kind::Dict));
            let (mut pos, mut key, mut child) = (0, null_mut(), null_mut());
            while unsafe { (api.dict_next)(value, &mut pos, &mut key, &mut child) } != 0 {
                if !matches!(api.kind(key), Some(Kind::Str)) {
                    return false;
                }
                let prior = if compare {
                    unsafe { (api.dict_get)(previous, key) }
                } else {
                    null_mut()
                };
                if !plain_state_json(api, child, prior, depth + 1) {
                    return false;
                }
            }
            true
        }
        _ => false,
    }
}

/// Recognize exact JSON scalars and containers within the state validator's
/// safe range. False leaves canonical validation and error reporting to Python.
///
/// # Safety
/// The GIL is held, the API and object pointers are valid, and a non-None
/// previous tree is validated, engine-owned plain JSON at the same depth.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_plain_state_json(
    api: *const PythonApi,
    value: Object,
    previous: Object,
) -> i32 {
    let api = unsafe { &*api };
    i32::from(plain_state_json(api, value, previous, 0))
}

#[repr(C)]
pub struct CellKeys {
    cells: Object,
    x: Object,
    z: Object,
    ground: Object,
    wall: Object,
    bed: Object,
    material: Object,
    original: Object,
    bed_codes: Object,
    reference: Object,
}

fn copy_value<'a, const REUSE: bool>(
    api: &'a PythonApi,
    value: Object,
    prior: Object,
    depth: usize,
    memo: &mut HashMap<Object, Option<Owned<'a>>>,
    fast_cells: Option<(Object, &CellKeys)>,
) -> Option<Owned<'a>> {
    let kind = api.kind(value)?;
    if !matches!(kind, Kind::Dict | Kind::List) {
        return Owned::retain(api, value);
    }
    if let Some(previous) = memo.get(&value) {
        // An unfinished node signals a cycle. Python handles deepcopy's
        // cycle semantics. Completed nodes preserve repeated references.
        return Owned::retain(api, previous.as_ref()?.as_ptr());
    }
    if REUSE && value == prior {
        let borrowed = Owned::retain(api, value)?;
        memo.try_reserve(1).ok()?;
        memo.insert(value, Owned::retain(api, value));
        return Some(borrowed);
    }
    if depth >= MAX_DEPTH {
        return None;
    }
    memo.try_reserve(1).ok()?;
    memo.insert(value, None);
    let result = if let Some((pointer, keys)) = fast_cells.filter(|(pointer, _)| *pointer == value)
    {
        clone_cells(api, keys, pointer)?
    } else if matches!(kind, Kind::Dict) {
        let borrow_children = REUSE && matches!(api.kind(prior), Some(Kind::Dict));
        let copy = Owned::new(api, unsafe { (api.dict_copy)(value) })?;
        let (mut pos, mut key, mut child) = (0, null_mut(), null_mut());
        // Walk a private shallow copy. Updating its values preserves the key
        // set and keeps untouched children alive while allocations take place.
        while unsafe { (api.dict_next)(copy.as_ptr(), &mut pos, &mut key, &mut child) } != 0 {
            if !matches!(api.kind(key), Some(Kind::Str)) {
                return None;
            }
            let before = if borrow_children {
                unsafe { (api.dict_get)(prior, key) }
            } else {
                null_mut()
            };
            let cloned = copy_value::<REUSE>(api, child, before, depth + 1, memo, fast_cells)?;
            if cloned.as_ptr() != child
                && unsafe { (api.dict_set)(copy.as_ptr(), key, cloned.as_ptr()) } != 0
            {
                return None;
            }
        }
        copy
    } else {
        let len = unsafe { (api.list_size)(value) };
        let prior_len = if REUSE && matches!(api.kind(prior), Some(Kind::List)) {
            unsafe { (api.list_size)(prior) }
        } else {
            0
        };
        let copy = Owned::new(api, unsafe { (api.list_slice)(value, 0, len) })?;
        for index in 0..len {
            let child = unsafe { (api.list_get)(copy.as_ptr(), index) };
            let before = if index < prior_len {
                unsafe { (api.list_get)(prior, index) }
            } else {
                null_mut()
            };
            let cloned = copy_value::<REUSE>(api, child, before, depth + 1, memo, fast_cells)?;
            if cloned.as_ptr() != child
                && unsafe { (api.list_set)(copy.as_ptr(), index, cloned.into_ptr()) } != 0
            {
                return None;
            }
        }
        copy
    };
    memo.insert(value, Owned::retain(api, result.as_ptr()));
    Some(result)
}

/// Copy an exact dict/list/scalar graph into output[0]. Return 0 for the
/// Python deepcopy fallback, or 1 when the copy is complete.
///
/// # Safety
/// The caller holds the GIL and supplies a valid API table, a live object and
/// a private one-element exact list. The input graph is stable for this call.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_copy_json(
    api: *const PythonApi,
    value: Object,
    output: Object,
) -> i32 {
    let api = unsafe { &*api };
    let Some(copy) = copy_value::<false>(api, value, null_mut(), 0, &mut HashMap::new(), None)
    else {
        return 0;
    };
    // PyList_SetItem takes ownership of the new reference.
    i32::from(unsafe { (api.list_set)(output, 0, copy.into_ptr()) } == 0)
}

/// Detach changed paths while retaining identical branches of a proven owned row.
///
/// # Safety
/// The caller holds the GIL, supplies stable live objects and a private output
/// list as for `bedwars_l2_copy_json`. The prior row is verified plain JSON,
/// engine owned and immutable.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_copy_changed_json(
    api: *const PythonApi,
    value: Object,
    prior: Object,
    output: Object,
) -> i32 {
    let api = unsafe { &*api };
    let Some(copy) = copy_value::<true>(api, value, prior, 0, &mut HashMap::new(), None) else {
        return 0;
    };
    i32::from(unsafe { (api.list_set)(output, 0, copy.into_ptr()) } == 0)
}

fn clone_cells<'a>(api: &'a PythonApi, keys: &CellKeys, cells: Object) -> Option<Owned<'a>> {
    let len = unsafe { (api.list_size)(cells) };
    let output = Owned::new(api, unsafe { (api.list_slice)(cells, 0, len) })?;
    for index in 0..len {
        let cell = unsafe { (api.list_get)(output.as_ptr(), index) };
        let copy = Owned::new(api, unsafe { (api.dict_copy)(cell) })?;
        for key in [keys.ground, keys.wall] {
            let block = unsafe { (api.dict_get)(copy.as_ptr(), key) };
            if block.is_null() {
                return None;
            }
            if block != api.none {
                let block = Owned::new(api, unsafe { (api.dict_copy)(block) })?;
                if unsafe { (api.dict_set)(copy.as_ptr(), key, block.as_ptr()) } != 0 {
                    return None;
                }
            }
        }
        if unsafe { (api.list_set)(output.as_ptr(), index, copy.into_ptr()) } != 0 {
            return None;
        }
    }
    Some(output)
}

/// Detach an engine-authored projection. The visible cell, wall and ground
/// objects are distinct and contain only the fixed shape of the L2 protocol.
/// # Safety
/// The GIL is held, object/API pointers are valid, `value` is a live L2 frame
/// projection and `output` is a private one-element exact list.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_copy_projection(
    api: *const PythonApi,
    keys: *const CellKeys,
    value: Object,
    output: Object,
) -> i32 {
    let (api, keys) = unsafe { (&*api, &*keys) };
    let cells = unsafe { (api.dict_get)(value, keys.cells) };
    let Some(copy) = copy_value::<false>(
        api,
        value,
        null_mut(),
        0,
        &mut HashMap::new(),
        Some((cells, keys)),
    ) else {
        return 0;
    };
    i32::from(unsafe { (api.list_set)(output, 0, copy.into_ptr()) } == 0)
}

const CELL_LIMIT: i32 = 120;
const SIDE: usize = 2 * CELL_LIMIT as usize + 1;
const ROUTE_GRID_LEN: usize = (SIDE * SIDE + 7) / 8;
type RouteGrid = [u8; ROUTE_GRID_LEN];

fn grid_coordinate(api: &PythonApi, value: Object) -> Option<i32> {
    if !matches!(api.kind(value), Some(Kind::Int)) {
        return None;
    }
    let mut overflow = 0;
    let value = unsafe { (api.long_value)(value, &mut overflow) };
    (overflow == 0 && (-(CELL_LIMIT as i64)..=CELL_LIMIT as i64).contains(&value))
        .then_some(value as i32)
}

fn cell_list_length(api: &PythonApi, cells: Object) -> Option<isize> {
    if !matches!(api.kind(cells), Some(Kind::List)) {
        return None;
    }
    let length = unsafe { (api.list_size)(cells) };
    (0..=14_400).contains(&length).then_some(length)
}

fn read_cell(api: &PythonApi, keys: &CellKeys, cell: Object) -> Option<([i32; 2], [Object; 3])> {
    if !matches!(api.kind(cell), Some(Kind::Dict)) {
        return None;
    }
    let get = |key| unsafe { (api.dict_get)(cell, key) };
    let x = grid_coordinate(api, get(keys.x))?;
    let z = grid_coordinate(api, get(keys.z))?;
    let content = [get(keys.ground), get(keys.wall), get(keys.bed)];
    content
        .iter()
        .all(|value| !value.is_null())
        .then_some(([x, z], content))
}

fn write_cell_block(
    api: &PythonApi,
    keys: &CellKeys,
    block: Object,
    output: &mut Vec<u8>,
) -> Option<()> {
    if block == api.none {
        output.extend_from_slice(b"null");
        return Some(());
    }
    if !matches!(api.kind(block), Some(Kind::Dict)) {
        return None;
    }
    let material = unsafe { (api.dict_get)(block, keys.material) };
    let size = unsafe { (api.dict_size)(block) };
    if material == keys.original && size == 1 {
        output.extend_from_slice(br#"{"material":"original"}"#);
        return Some(());
    }
    if size != 2 || !matches!(api.kind(material), Some(Kind::Str)) {
        return None;
    }
    let name = unsafe { api.utf8(material) }?;
    if !matches!(name, b"wool" | b"wood" | b"end_stone") {
        return None;
    }
    let reference = unsafe { (api.dict_get)(block, keys.reference) };
    output.extend_from_slice(br#"{"material":""#);
    output.extend_from_slice(name);
    output.extend_from_slice(br#"","reference":"#);
    if reference == api.none {
        output.extend_from_slice(b"null");
    } else {
        if !matches!(api.kind(reference), Some(Kind::Str)) {
            return None;
        }
        let bytes = unsafe { api.utf8(reference) }?;
        if !bytes
            .iter()
            .all(|&c| (32..=126).contains(&c) && c != b'"' && c != b'\\')
        {
            return None;
        }
        output.push(b'"');
        output.extend_from_slice(bytes);
        output.push(b'"');
    }
    output.push(b'}');
    Some(())
}

fn encode_projection_cells(api: &PythonApi, keys: &CellKeys, cells: Object) -> Option<Vec<u8>> {
    let len = cell_list_length(api, cells)?;
    let mut output = Vec::with_capacity(64 * len as usize + 2);
    output.push(b'[');
    for index in 0..len {
        let cell = unsafe { (api.list_get)(cells, index) };
        let ([x, z], [ground, wall, bed]) = read_cell(api, keys, cell)?;
        if unsafe { (api.dict_size)(cell) } != 5 {
            return None;
        }
        let bed = if bed == api.none {
            "null"
        } else {
            if !matches!(api.kind(bed), Some(Kind::Str)) {
                return None;
            }
            let code = unsafe { (api.dict_get)(keys.bed_codes, bed) };
            match grid_coordinate(api, code)? {
                1 => r#""red""#,
                2 => r#""blue""#,
                3 => r#""green""#,
                4 => r#""yellow""#,
                _ => return None,
            }
        };
        if index != 0 {
            output.push(b',');
        }
        output.extend_from_slice(br#"{"bed":"#);
        output.extend_from_slice(bed.as_bytes());
        output.extend_from_slice(br#","ground":"#);
        write_cell_block(api, keys, ground, &mut output)?;
        output.extend_from_slice(br#","wall":"#);
        write_cell_block(api, keys, wall, &mut output)?;
        write!(&mut output, r#","x":{x},"z":{z}}}"#).ok()?;
    }
    output.push(b']');
    Some(output)
}

/// Encode visible cell records in canonical JSON field order.
/// # Safety
/// The GIL is held, all pointers are valid and `output` is a private
/// one-element exact list.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_encode_projection_cells(
    api: *const PythonApi,
    keys: *const CellKeys,
    cells: Object,
    output: Object,
) -> i32 {
    let (api, keys) = unsafe { (&*api, &*keys) };
    let Some(bytes) = encode_projection_cells(api, keys, cells) else {
        return 0;
    };
    let Some(value) = Owned::new(api, unsafe {
        (api.bytes_new)(bytes.as_ptr(), bytes.len() as isize)
    }) else {
        return 0;
    };
    i32::from(unsafe { (api.list_set)(output, 0, value.into_ptr()) } == 0)
}

fn cell_index([x, z]: [i32; 2]) -> Option<usize> {
    let range = -CELL_LIMIT..=CELL_LIMIT;
    if !range.contains(&x) || !range.contains(&z) {
        return None;
    }
    Some((x + CELL_LIMIT) as usize * SIDE + (z + CELL_LIMIT) as usize)
}

fn take_walkable(walkable: &mut RouteGrid, cell: [i32; 2]) -> bool {
    let Some(index) = cell_index(cell) else {
        return false;
    };
    let mask = 1 << (index % 8);
    let byte = &mut walkable[index / 8];
    let found = *byte & mask != 0;
    *byte &= !mask;
    found
}

fn route_step(mut walkable: RouteGrid, start: [i32; 2], [x, z]: [f64; 2]) -> Option<[i32; 2]> {
    if !take_walkable(&mut walkable, start) {
        return None;
    }
    let mut queue = vec![(start, start, 0)];
    let mut best = (f64::INFINITY, 0, start);
    let mut direction = start;
    let mut index = 0;
    while index < queue.len() {
        let ([cx, cz], first, depth) = queue[index];
        index += 1;
        let dx = f64::from(cx) + 0.5 - x;
        let dz = f64::from(cz) + 0.5 - z;
        let rank = (dx * dx + dz * dz, depth, [cx, cz]);
        if rank < best {
            best = rank;
            direction = first;
        }
        for neighbor in [[cx, cz - 1], [cx + 1, cz], [cx, cz + 1], [cx - 1, cz]] {
            if take_walkable(&mut walkable, neighbor) {
                queue.push((
                    neighbor,
                    if depth == 0 { neighbor } else { first },
                    depth + 1,
                ));
            }
        }
    }
    Some(direction)
}

fn walkable_from_cells(api: &PythonApi, keys: &CellKeys, cells: Object) -> Option<RouteGrid> {
    let len = cell_list_length(api, cells)?;
    let mut walkable = [0; ROUTE_GRID_LEN];
    for index in 0..len {
        let cell = unsafe { (api.list_get)(cells, index) };
        let (point, [ground, wall, bed]) = read_cell(api, keys, cell)?;
        let index = cell_index(point)?;
        let mask = 1 << (index % 8);
        let byte = &mut walkable[index / 8];
        if ground != api.none && wall == api.none && bed == api.none {
            *byte |= mask;
        } else {
            *byte &= !mask;
        }
    }
    Some(walkable)
}

/// Prepare the immutable topology used by a stock policy's exact visible view.
/// # Safety
/// The GIL is held and `output` is writable for one grid.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_prepare_visible_routes(
    api: *const PythonApi,
    keys: *const CellKeys,
    cells: Object,
    output: *mut RouteGrid,
) -> i32 {
    let (api, keys) = unsafe { (&*api, &*keys) };
    let Some(walkable) = walkable_from_cells(api, keys, cells) else {
        return 0;
    };
    unsafe { output.write(walkable) };
    1
}

/// Query a prepared grid with the same neighbor and tie order as the Python script.
/// # Safety
/// `grid` is readable for one grid, `output` is writable for one 2-D point,
/// and the target coordinates are bounded multiples of one half.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_route_on_grid(
    grid: *const RouteGrid,
    sx: i32,
    sz: i32,
    x: f64,
    z: f64,
    output: *mut [i32; 2],
) -> i32 {
    let Some(step) = route_step(unsafe { *grid }, [sx, sz], [x, z]) else {
        return 1;
    };
    unsafe { output.write(step) };
    2
}

/// Find the first visible route step with the same breadth-first and ranking
/// order as the Python script. Half-cell targets have exact squared distances.
/// # Safety
/// The GIL is held, all pointers are valid and `output` is writable for one
/// 2-D point. The two target coordinates are bounded multiples of one half.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_visible_route(
    api: *const PythonApi,
    keys: *const CellKeys,
    cells: Object,
    sx: i32,
    sz: i32,
    x: f64,
    z: f64,
    output: *mut [i32; 2],
) -> i32 {
    let (api, keys) = unsafe { (&*api, &*keys) };
    let Some(walkable) = walkable_from_cells(api, keys, cells) else {
        return 0;
    };
    unsafe { bedwars_l2_route_on_grid(&walkable, sx, sz, x, z, output) }
}

#[repr(C)]
pub struct TerrainKeys {
    instance_id: Object,
    kind: Object,
}

fn terrain_axis(text: &str) -> Option<i32> {
    let digits = text.strip_prefix('-').unwrap_or(text).as_bytes();
    if digits.first() == Some(&b'0') && text != "0" {
        return None;
    }
    if !digits.iter().all(u8::is_ascii_digit) {
        return None;
    }
    text.parse().ok()
}

fn terrain_cell(bytes: &[u8], [left, right, bottom, top]: [i32; 4]) -> Option<bool> {
    let mut parts = std::str::from_utf8(bytes).ok()?.split(',');
    let x = terrain_axis(parts.next()?)?;
    let ground = match parts.next()? {
        "-1" => true,
        "0" => false,
        _ => return None,
    };
    let z = terrain_axis(parts.next()?)?;
    (parts.next().is_none() && left <= x && x < right && bottom <= z && z < top)
        .then_some(ground)
}

fn terrain_id(bytes: &[u8], next_id: u64) -> bool {
    let [b'i', digits @ ..] = bytes else {
        return false;
    };
    if digits.len() != 16 {
        return false;
    }
    let mut value = 0;
    for digit in digits {
        let nibble = match digit {
            b'0'..=b'9' => digit - b'0',
            b'a'..=b'f' => digit - b'a' + 10,
            _ => return false,
        };
        value = (value << 4) | u64::from(nibble);
    }
    value < next_id
}

/// Collect valid original and placed blocks. Python handles declined inputs
/// to retain per-cell diagnostics and charges the original visits on success.
///
/// # Safety
/// The caller holds the GIL, supplies valid pointers, and has checked that
/// terrain is an exact dict tree of plain JSON. The output set and list are
/// fresh, exact built-in containers and originals is an exact dict.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_scan_terrain(
    api: *const PythonApi,
    keys: *const TerrainKeys,
    terrain: Object,
    originals: Object,
    bounds: *const [i32; 4],
    next_id: u64,
    ids: Object,
    placed: Object,
) -> i32 {
    let (api, keys, bounds) = unsafe { (&*api, &*keys, *bounds) };
    let mut original_count = 0;
    let mut placed_count = 0;
    let placed_size = unsafe { (api.list_size)(placed) };
    let (mut pos, mut key, mut block) = (0, null_mut(), null_mut());
    while unsafe { (api.dict_next)(terrain, &mut pos, &mut key, &mut block) } != 0 {
        let Some(ground) = (unsafe { api.utf8(key) }).and_then(|bytes| terrain_cell(bytes, bounds))
        else {
            return 0;
        };
        if !matches!(api.kind(block), Some(Kind::Dict)) || unsafe { (api.dict_size)(block) } != 2 {
            return 0;
        }
        let (id, material) = unsafe {
            ((api.dict_get)(block, keys.instance_id), (api.dict_get)(block, keys.kind))
        };
        if !matches!(api.kind(id), Some(Kind::Str))
            || !matches!(api.kind(material), Some(Kind::Str))
            || !unsafe { api.utf8(id) }.is_some_and(|bytes| terrain_id(bytes, next_id))
        {
            return 0;
        }
        match unsafe { api.utf8(material) } {
            Some(b"original") if ground && !unsafe { (api.dict_get)(originals, key) }.is_null() => {
                original_count += 1;
            }
            Some(b"wool" | b"wood" | b"end_stone") if placed_count < placed_size => {
                unsafe { (api.inc_ref)(key) };
                if unsafe { (api.list_set)(placed, placed_count, key) } != 0 {
                    return 0;
                }
                placed_count += 1;
            }
            _ => return 0,
        }
        if unsafe { (api.set_add)(ids, id) } != 0 {
            return 0;
        }
    }
    i32::from(original_count == unsafe { (api.dict_size)(originals) } && placed_count == placed_size)
}

#[repr(i32)]
enum Preflight {
    Fallback = 0,
    Oversize = 1,
    Encode = 2,
    Stream = 3,
}

struct ByteBounds {
    remaining: i64,
    fast_remaining: i64,
}

impl ByteBounds {
    fn visit(
        &mut self,
        api: &PythonApi,
        value: Object,
        parents: &mut Vec<Object>,
    ) -> Result<(), Preflight> {
        let kind = api.kind(value).ok_or(Preflight::Fallback)?;
        match kind {
            Kind::Dict | Kind::List => {
                let dict = matches!(kind, Kind::Dict);
                let size = if dict {
                    unsafe { (api.dict_size)(value) }
                } else {
                    unsafe { (api.list_size)(value) }
                } as i64;
                self.remaining -= 2;
                if self.remaining < size.saturating_mul(if dict { 2 } else { 1 }) {
                    return Err(Preflight::Oversize);
                }
                self.fast_remaining = self.fast_remaining.saturating_sub(
                    size.saturating_mul(if dict { 3 } else { 1 })
                        .saturating_add(2),
                );
                if parents.len() >= MAX_DEPTH || parents.contains(&value) {
                    return Err(Preflight::Fallback);
                }
                parents.push(value);
                if dict {
                    let (mut pos, mut key, mut child) = (0, null_mut(), null_mut());
                    while unsafe { (api.dict_next)(value, &mut pos, &mut key, &mut child) } != 0 {
                        if !matches!(api.kind(key), Some(Kind::Str)) {
                            return Err(Preflight::Fallback);
                        }
                        self.string(api, key)?;
                        self.visit(api, child, parents)?;
                    }
                } else {
                    for index in 0..size as isize {
                        let child = unsafe { (api.list_get)(value, index) };
                        self.visit(api, child, parents)?;
                    }
                }
                parents.pop();
            }
            Kind::Str => self.string(api, value)?,
            Kind::Int | Kind::Float | Kind::Singleton => {
                let upper = match kind {
                    Kind::Int => {
                        let mut overflow = 0;
                        let integer = unsafe { (api.long_value)(value, &mut overflow) };
                        if overflow != 0 {
                            return Err(Preflight::Fallback);
                        }
                        let bits = i64::from(64 - integer.unsigned_abs().leading_zeros());
                        bits * 30103 / 100000 + 2
                    }
                    Kind::Float => 32,
                    _ => 5,
                };
                self.remaining -= 1;
                self.fast_remaining = self.fast_remaining.saturating_sub(upper);
                if self.remaining < 0 {
                    return Err(Preflight::Oversize);
                }
            }
        }
        Ok(())
    }

    fn string(&mut self, api: &PythonApi, value: Object) -> Result<(), Preflight> {
        let len = unsafe { (api.str_len)(value) } as i64;
        self.remaining = self.remaining.saturating_sub(len.saturating_add(2));
        self.fast_remaining = self
            .fast_remaining
            .saturating_sub(len.saturating_mul(6).saturating_add(2));
        if self.remaining < 0 {
            return Err(Preflight::Oversize);
        }
        Ok(())
    }
}

/// Compute the same preflight bounds as Python. Actual encoding and errors
/// involving unusual values stay with the original encoder.
///
/// # Safety
/// The caller holds the GIL and supplies a valid API table and a live object.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_json_preflight(
    api: *const PythonApi,
    value: Object,
    limit: i64,
) -> i32 {
    if limit < 0 {
        return Preflight::Fallback as i32;
    }
    let api = unsafe { &*api };
    let mut bounds = ByteBounds {
        remaining: limit,
        fast_remaining: 2 * 1024 * 1024,
    };
    match bounds.visit(api, value, &mut Vec::new()) {
        Err(result) => result as i32,
        Ok(()) if bounds.fast_remaining >= 0 => Preflight::Encode as i32,
        Ok(()) => Preflight::Stream as i32,
    }
}

fn json_string_size(api: &PythonApi, value: Object) -> Option<usize> {
    // CPython can retain a second copy of non-ASCII text as a UTF-8 cache.
    // Let Python handle unusually large strings without growing that cache.
    if unsafe { (api.str_len)(value) } > 32768 {
        return None;
    }
    let utf8 = unsafe { api.utf8(value) }?;
    let escaping: usize = utf8
        .iter()
        .map(|byte| match byte {
            b'"' | b'\\' | 8 | 9 | 10 | 12 | 13 => 1,
            0..=31 => 5,
            _ => 0,
        })
        .sum();
    utf8.len().checked_add(escaping)?.checked_add(2)
}

fn json_utf8_size<const BOUNDED: bool>(
    api: &PythonApi,
    value: Object,
    depth: usize,
    limit: usize,
) -> Option<usize> {
    let size = match api.kind(value)? {
        Kind::Dict if depth < MAX_DEPTH => {
            let len = unsafe { (api.dict_size)(value) } as usize;
            let mut size = len.checked_add(len.saturating_sub(1))?.checked_add(2)?;
            if BOUNDED && size > limit {
                return None;
            }
            let (mut pos, mut key, mut child) = (0, null_mut(), null_mut());
            while unsafe { (api.dict_next)(value, &mut pos, &mut key, &mut child) } != 0 {
                if !matches!(api.kind(key), Some(Kind::Str)) {
                    return None;
                }
                size = size.checked_add(json_string_size(api, key)?)?;
                if BOUNDED && size > limit {
                    return None;
                }
                size = size.checked_add(json_utf8_size::<BOUNDED>(
                    api, child, depth + 1, limit.saturating_sub(size),
                )?)?;
            }
            Some(size)
        }
        Kind::List if depth < MAX_DEPTH => {
            let len = unsafe { (api.list_size)(value) };
            let mut size = (len as usize).saturating_sub(1).checked_add(2)?;
            if BOUNDED && size > limit {
                return None;
            }
            for index in 0..len {
                let child = unsafe { (api.list_get)(value, index) };
                size = size.checked_add(json_utf8_size::<BOUNDED>(
                    api, child, depth + 1, limit.saturating_sub(size),
                )?)?;
            }
            Some(size)
        }
        Kind::Str => json_string_size(api, value),
        Kind::Int => {
            let mut overflow = 0;
            let integer = unsafe { (api.long_value)(value, &mut overflow) };
            let digits = integer.unsigned_abs().checked_ilog10().unwrap_or(0) as usize + 1;
            (overflow == 0).then_some(digits + usize::from(integer < 0))
        }
        Kind::Float => {
            if !unsafe { (api.float_value)(value) }.is_finite() {
                return None;
            }
            // The stdlib JSON encoder formats finite floats using the same
            // CPython repr, including decimal points on integer-valued floats.
            let repr = unsafe { (api.object_repr)(value) };
            let Some(repr) = Owned::new(api, repr) else {
                unsafe { (api.clear_error)() };
                return None;
            };
            Some(unsafe { (api.str_len)(repr.as_ptr()) } as usize)
        }
        Kind::Singleton => {
            if value == api.none {
                Some(4)
            } else {
                let mut overflow = 0;
                let is_true = unsafe { (api.long_value)(value, &mut overflow) } == 1;
                Some(if is_true { 4 } else { 5 })
            }
        }
        Kind::Dict | Kind::List => None,
    }?;
    (!BOUNDED || size <= limit).then_some(size)
}

/// Count compact JSON bytes with non-ASCII text written as UTF-8.
/// The length is independent of object-key order for exact string keys.
///
/// # Safety
/// The caller holds the GIL and supplies a valid API table and a live object.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_json_utf8_size(
    api: *const PythonApi,
    value: Object,
) -> isize {
    json_utf8_size::<false>(unsafe { &*api }, value, 0, 0)
        .and_then(|size| isize::try_from(size).ok())
        .unwrap_or(-1)
}

/// Return the size of exact compact JSON only when it fits the limit.
/// Oversize and unsupported objects both defer to the original validation.
///
/// # Safety
/// The caller holds the GIL and supplies a valid API table and a live object.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_json_utf8_size_bounded(
    api: *const PythonApi,
    value: Object,
    limit: usize,
) -> isize {
    json_utf8_size::<true>(unsafe { &*api }, value, 0, limit)
        .and_then(|size| isize::try_from(size).ok())
        .unwrap_or(-1)
}

/// Return changed rows of two owned JSON objects with a shared key set or
/// new keys. Removing a key declines so the caller can rebuild the encoding.
///
/// # Safety
/// The GIL is held and the caller has proved that both objects and their
/// string keys have exact built-in types. Output is a fresh built-in dict.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_json_object_changes(
    api: *const PythonApi,
    current: Object,
    previous: Object,
    output: Object,
) -> i32 {
    let api = unsafe { &*api };
    let (count, old_count) = unsafe { ((api.dict_size)(current), (api.dict_size)(previous)) };
    if count < old_count {
        return 0;
    }
    let mut added = 0;
    let (mut position, mut key, mut row) = (0, null_mut(), null_mut());
    while unsafe { (api.dict_next)(current, &mut position, &mut key, &mut row) } != 0 {
        let old_row = unsafe { (api.dict_get)(previous, key) };
        added += isize::from(old_row.is_null());
        if added > count - old_count {
            return 0;
        }
        if old_row != row && unsafe { (api.dict_set)(output, key, row) } != 0 {
            return 0;
        }
    }
    1
}


#[repr(C)]
pub struct VisibleObjectKeys {
    kind: Object,
    item: Object,
    position: Object,
    quantity: Object,
    reference: Object,
    velocity: Object,
    x: Object,
    z: Object,
}

fn write_safe_ascii(api: &PythonApi, value: Object, out: &mut Vec<u8>) -> Option<()> {
    if !matches!(api.kind(value), Some(Kind::Str)) {
        return None;
    }
    let bytes = unsafe { api.utf8(value) }?;
    if !bytes.iter().all(|byte| matches!(byte, 32..=126) && *byte != b'"' && *byte != b'\\') {
        return None;
    }
    out.push(b'"');
    out.extend_from_slice(bytes);
    out.push(b'"');
    Some(())
}

fn write_visible_number(api: &PythonApi, value: Object, out: &mut Vec<u8>) -> Option<()> {
    match api.kind(value)? {
        Kind::Int => {
            let mut overflow = 0;
            let number = unsafe { (api.long_value)(value, &mut overflow) };
            if overflow != 0 {
                return None;
            }
            write!(out, "{number}").ok()
        }
        Kind::Float => {
            let number = unsafe { (api.float_value)(value) };
            if !number.is_finite() {
                return None;
            }
            let twice = number * 2.0;
            if twice.abs() <= 2_000.0 && twice == twice.trunc() {
                if number.is_sign_negative() {
                    out.push(b'-');
                }
                let half_units = twice.abs() as u32;
                let whole = half_units / 2;
                let fraction = (half_units % 2) * 5;
                write!(out, "{whole}.{fraction}").ok()
            } else {
                let text = Owned::new(api, unsafe { (api.object_repr)(value) })?;
                out.extend_from_slice(unsafe { api.utf8(text.as_ptr()) }?);
                Some(())
            }
        }
        _ => None,
    }
}

fn write_visible_point(
    api: &PythonApi,
    keys: &VisibleObjectKeys,
    point: Object,
    out: &mut Vec<u8>,
) -> Option<()> {
    if !matches!(api.kind(point), Some(Kind::Dict)) || unsafe { (api.dict_size)(point) } != 2 {
        return None;
    }
    let (x, z) = unsafe { ((api.dict_get)(point, keys.x), (api.dict_get)(point, keys.z)) };
    out.extend_from_slice(br#"{"x":"#);
    write_visible_number(api, x, out)?;
    out.extend_from_slice(br#","z":"#);
    write_visible_number(api, z, out)?;
    out.push(b'}');
    Some(())
}

fn encode_visible_objects(api: &PythonApi, keys: &VisibleObjectKeys, rows: Object) -> Option<Vec<u8>> {
    if !matches!(api.kind(rows), Some(Kind::List)) {
        return None;
    }
    let len = unsafe { (api.list_size)(rows) };
    let mut out = Vec::with_capacity(96 * len as usize + 2);
    out.push(b'[');
    for index in 0..len {
        let row = unsafe { (api.list_get)(rows, index) };
        if !matches!(api.kind(row), Some(Kind::Dict)) {
            return None;
        }
        let get = |key| unsafe { (api.dict_get)(row, key) };
        let kind = get(keys.kind);
        if !matches!(api.kind(kind), Some(Kind::Str)) {
            return None;
        }
        let name = unsafe { api.utf8(kind) }?;
        let fields = unsafe { (api.dict_size)(row) };
        if index != 0 {
            out.push(b',');
        }
        match (name, fields) {
            (b"ground_item", 5) => {
                out.extend_from_slice(br#"{"item":"#);
                write_safe_ascii(api, get(keys.item), &mut out)?;
                out.extend_from_slice(br#","kind":"ground_item""#);
            }
            (b"arrow", 4) => out.extend_from_slice(br#"{"kind":"arrow""#),
            (b"tnt", 3) => out.extend_from_slice(br#"{"kind":"tnt""#),
            _ => return None,
        }
        out.extend_from_slice(br#","position":"#);
        write_visible_point(api, keys, get(keys.position), &mut out)?;
        if name == b"ground_item" {
            out.extend_from_slice(br#","quantity":"#);
            write_visible_number(api, get(keys.quantity), &mut out)?;
        }
        out.extend_from_slice(br#","reference":"#);
        write_safe_ascii(api, get(keys.reference), &mut out)?;
        if name == b"arrow" {
            out.extend_from_slice(br#","velocity":"#);
            write_visible_point(api, keys, get(keys.velocity), &mut out)?;
        }
        out.push(b'}');
    }
    out.push(b']');
    Some(out)
}

/// Encode exact private projection objects in canonical JSON field order.
///
/// # Safety
/// The GIL is held, all pointers are valid, and output is a one-element list.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_encode_visible_objects(
    api: *const PythonApi,
    keys: *const VisibleObjectKeys,
    rows: Object,
    output: Object,
) -> i32 {
    let (api, keys) = unsafe { (&*api, &*keys) };
    let Some(bytes) = encode_visible_objects(api, keys, rows) else {
        return 0;
    };
    let Some(value) = Owned::new(api, unsafe {
        (api.bytes_new)(bytes.as_ptr(), bytes.len() as isize)
    }) else {
        return 0;
    };
    i32::from(unsafe { (api.list_set)(output, 0, value.into_ptr()) } == 0)
}

#[repr(C)]
pub struct PickupKeys {
    kind: Object,
    life: Object,
    spatial: Object,
    ready: Object,
    expires: Object,
    x: Object,
    y: Object,
    z: Object,
}

fn pickup_number(api: &PythonApi, value: Object) -> Option<f64> {
    match api.kind(value)? {
        Kind::Int => pickup_integer(api, value).map(|value| value as f64),
        Kind::Float => {
            let value = unsafe { (api.float_value)(value) };
            value.is_finite().then_some(value)
        }
        _ => None,
    }
}

fn pickup_tick(api: &PythonApi, value: Object) -> Option<i64> {
    if !matches!(api.kind(value), Some(Kind::Int)) {
        return None;
    }
    pickup_integer(api, value)
}

fn pickup_integer(api: &PythonApi, value: Object) -> Option<i64> {
    let mut overflow = 0;
    let value = unsafe { (api.long_value)(value, &mut overflow) };
    (overflow == 0 && (-MAX_SAFE_INTEGER..=MAX_SAFE_INTEGER).contains(&value)).then_some(value)
}

fn pickup_field(api: &PythonApi, row: Object, key: Object) -> Option<Object> {
    if !matches!(api.kind(row), Some(Kind::Dict)) {
        return None;
    }
    NonNull::new(unsafe { (api.dict_get)(row, key) }).map(NonNull::as_ptr)
}

fn pickup_pairs(
    api: &PythonApi,
    keys: &PickupKeys,
    tick: i64,
    players: Object,
    roster: Object,
    entities: Object,
    geometry: &[f64; 5],
    output: *mut u16,
) -> Option<usize> {
    if !matches!(api.kind(players), Some(Kind::Dict))
        || !matches!(api.kind(roster), Some(Kind::List))
        || !matches!(api.kind(entities), Some(Kind::List))
    {
        return None;
    }
    let (rows, cols) = unsafe { ((api.list_size)(roster), (api.list_size)(entities)) };
    let pairs = (rows as usize).saturating_mul(cols as usize);
    if pairs > 65_536 {
        return None;
    }
    let [half_x, half_z, margin, low_y, high_y] = *geometry;
    if half_x <= 0.0 || half_z <= 0.0 || margin < 0.0 || !geometry.iter().all(|v| v.is_finite()) {
        return None;
    }
    let mut items = Vec::with_capacity(cols as usize);
    for col in 0..cols {
        let entity = unsafe { (api.list_get)(entities, col) };
        let ready = pickup_tick(api, pickup_field(api, entity, keys.ready)?)?;
        let expires = pickup_tick(api, unsafe { (api.dict_get)(entity, keys.expires) })?;
        if tick < ready || tick >= expires {
            continue;
        }
        let position = unsafe { (api.dict_get)(entity, keys.spatial) };
        let y = pickup_number(api, pickup_field(api, position, keys.y)?)?;
        if low_y <= y && y <= high_y {
            let x = pickup_number(api, unsafe { (api.dict_get)(position, keys.x) })?;
            let z = pickup_number(api, unsafe { (api.dict_get)(position, keys.z) })?;
            items.push((col, x, z));
        }
    }
    if items.is_empty() {
        return Some(0);
    }

    let mut length = 0;
    for row in 0..rows {
        let pid = unsafe { (api.list_get)(roster, row) };
        let player = unsafe { (api.dict_get)(players, pid) };
        let life = pickup_field(api, player, keys.life)?;
        let kind = pickup_field(api, life, keys.kind)?;
        if !matches!(api.kind(kind), Some(Kind::Str)) {
            return None;
        }
        if unsafe { api.utf8(kind) }? != b"alive" {
            continue;
        }
        let position = unsafe { (api.dict_get)(life, keys.spatial) };
        let x = pickup_number(api, pickup_field(api, position, keys.x)?)?;
        let z = pickup_number(api, unsafe { (api.dict_get)(position, keys.z) })?;
        let (min_x, max_x) = (x - half_x, x + half_x);
        let (min_z, max_z) = (z - half_z, z + half_z);
        if min_x >= max_x || min_z >= max_z {
            return None;
        }
        let (min_x, max_x) = (min_x - margin, max_x + margin);
        let (min_z, max_z) = (min_z - margin, max_z + margin);
        if ![min_x, max_x, min_z, max_z].iter().all(|v| v.is_finite()) {
            return None;
        }
        for &(col, x, z) in &items {
            if min_x <= x && x <= max_x && min_z <= z && z <= max_z {
                unsafe { output.add(length).write((row * cols + col) as u16) };
                length += 1;
            }
        }
    }
    Some(length)
}

/// Compute candidate pickup pairs from validated, ordered engine-owned rows.
/// Results preserve the original roster and entity offsets.
/// # Safety
/// The GIL is held and all input objects and pointers are valid. Output is
/// writable for one u16 per Cartesian pair and disjoint from all inputs.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_pickup_rows(
    api: *const PythonApi,
    keys: *const PickupKeys,
    tick: i64,
    players: Object,
    roster: Object,
    entities: Object,
    geometry: *const [f64; 5],
    output: *mut u16,
) -> isize {
    let (api, keys, geometry) = unsafe { (&*api, &*keys, &*geometry) };
    pickup_pairs(api, keys, tick, players, roster, entities, geometry, output)
        .map_or(-1, |count| count as isize)
}

use std::sync::Arc;

// These maps use immutable objects' addresses as keys. Mix the aligned
// addresses instead of running the general-purpose string hasher over each row.
#[derive(Default)]
struct SnapshotIdentityHasher(u64);

impl Hasher for SnapshotIdentityHasher {
    fn write(&mut self, bytes: &[u8]) {
        for &byte in bytes {
            self.write_u64(u64::from(byte));
        }
    }

    fn write_usize(&mut self, value: usize) {
        self.write_u64(value as u64);
    }

    fn write_u64(&mut self, value: u64) {
        self.0 = (self.0.rotate_left(5) ^ value).wrapping_mul(0x517cc1b727220a95);
    }

    fn finish(&self) -> u64 {
        self.0
    }
}

type SnapshotIdentityMap<Key, Value> = HashMap<Key, Value, BuildHasherDefault<SnapshotIdentityHasher>>;
type SnapshotFieldCache = SnapshotIdentityMap<usize, Arc<SnapshotField>>;
type SnapshotRows = SnapshotIdentityMap<(usize, usize), Arc<[u8]>>;

struct SnapshotField {
    bytes: Arc<Vec<u8>>,
    rows: Arc<SnapshotRows>,
    last_key: Option<Arc<[u8]>>,
}

#[derive(Default)]
pub struct SnapshotEncoder {
    fields: SnapshotFieldCache,
    source: usize,
    size: usize,
}

#[derive(Clone, Copy)]
enum SnapshotPath {
    Root,
    World,
    State,
    Execution,
    Requests,
    Outcomes,
    References,
    ReferenceTeams,
    Projection,
    Collection,
    Ledger,
    Leaf,
}

impl SnapshotPath {
    fn child(self, name: &[u8]) -> Self {
        use SnapshotPath::*;
        match (self, name) {
            (Root, b"world") => World,
            (Root, b"public_references") => References,
            (World, b"state") => State,
            (State, b"execution") => Execution,
            (State, b"players" | b"entities" | b"terrain") => Collection,
            (Execution, b"request_records") => Requests,
            (Execution, b"action_outcomes") => Outcomes,
            (Execution, b"round_history" | b"seen_messages") => Ledger,
            (Execution, b"pending_tasks") => Collection,
            (References, b"teams") => ReferenceTeams,
            (Projection, b"visible_cells" | b"visible_objects") => Collection,
            (Requests | Outcomes, _) => Collection,
            _ => Leaf,
        }
    }

    fn expanded(self) -> bool {
        !matches!(self, Self::Collection | Self::Ledger | Self::Leaf)
    }
}

struct SnapshotJson {
    bytes: Vec<u8>,
    limit: usize,
}

impl SnapshotJson {
    fn new(limit: usize) -> Self {
        Self {
            bytes: Vec::new(),
            limit,
        }
    }

    fn append(&mut self, bytes: &[u8]) -> Option<()> {
        if bytes.len() > self.limit - self.bytes.len() {
            return None;
        }
        self.bytes.extend_from_slice(bytes);
        Some(())
    }

    fn string(&mut self, value: &[u8]) -> Option<()> {
        self.append(b"\"")?;
        let mut start = 0;
        const HEX: &[u8; 16] = b"0123456789abcdef";
        for (index, &byte) in value.iter().enumerate() {
            let escape: &[u8] = match byte {
                b'"' => b"\\\"",
                b'\\' => b"\\\\",
                8 => b"\\b",
                9 => b"\\t",
                10 => b"\\n",
                12 => b"\\f",
                13 => b"\\r",
                0..=31 => {
                    self.append(&value[start..index])?;
                    self.append(&[
                        b'\\',
                        b'u',
                        b'0',
                        b'0',
                        HEX[usize::from(byte >> 4)],
                        HEX[usize::from(byte & 15)],
                    ])?;
                    start = index + 1;
                    continue;
                }
                _ => continue,
            };
            self.append(&value[start..index])?;
            self.append(escape)?;
            start = index + 1;
        }
        self.append(&value[start..])?;
        self.append(b"\"")
    }

    fn integer(&mut self, number: i64) -> Option<()> {
        let mut value = number.unsigned_abs();
        let mut digits = [0u8; 20];
        let mut start = digits.len();
        loop {
            start -= 1;
            digits[start] = b'0' + (value % 10) as u8;
            value /= 10;
            if value == 0 {
                break;
            }
        }
        if number < 0 {
            start -= 1;
            digits[start] = b'-';
        }
        self.append(&digits[start..])
    }

    fn float(&mut self, api: &PythonApi, value: Object) -> Option<()> {
        let number = unsafe { (api.float_value)(value) };
        if !number.is_finite() {
            return None;
        }
        // Reuse CPython's representation for exponent formatting and rounding.
        let repr = Owned::new(api, unsafe { (api.object_repr)(value) })?;
        self.append(unsafe { api.utf8(repr.as_ptr()) }?)
    }

    fn value(&mut self, api: &PythonApi, value: Object, depth: usize) -> Option<()> {
        if depth >= MAX_DEPTH {
            return None;
        }
        match api.kind(value)? {
            Kind::Dict => {
                self.append(b"{")?;
                for (index, (name, _, child)) in snapshot_entries(api, value, self.limit)?
                    .into_iter()
                    .enumerate()
                {
                    if index > 0 {
                        self.append(b",")?;
                    }
                    self.string(name)?;
                    self.append(b":")?;
                    self.value(api, child, depth + 1)?;
                }
                self.append(b"}")
            }
            Kind::List => {
                let count = unsafe { (api.list_size)(value) };
                if count as usize > self.limit {
                    return None;
                }
                self.append(b"[")?;
                for index in 0..count {
                    if index > 0 {
                        self.append(b",")?;
                    }
                    let child = unsafe { (api.list_get)(value, index) };
                    self.value(api, child, depth + 1)?;
                }
                self.append(b"]")
            }
            Kind::Str => self.string(snapshot_string(api, value)?),
            Kind::Int => {
                let mut overflow = 0;
                let number = unsafe { (api.long_value)(value, &mut overflow) };
                if overflow != 0 {
                    return None;
                }
                self.integer(number)
            }
            Kind::Float => self.float(api, value),
            Kind::Singleton if value == api.none => self.append(b"null"),
            Kind::Singleton => {
                let mut overflow = 0;
                let truthy = unsafe { (api.long_value)(value, &mut overflow) };
                self.append(if truthy == 1 { b"true" } else { b"false" })
            }
        }
    }
}

fn snapshot_string(api: &PythonApi, value: Object) -> Option<&[u8]> {
    if unsafe { (api.str_len)(value) } > 32_768 {
        return None;
    }
    unsafe { api.utf8(value) }
}

type SnapshotEntry<'a> = (&'a [u8], Object, Object);

fn snapshot_entries(
    api: &PythonApi,
    value: Object,
    limit: usize,
) -> Option<Vec<SnapshotEntry<'_>>> {
    let count = unsafe { (api.dict_size)(value) } as usize;
    if count > limit / 4 {
        return None;
    }
    let mut result = Vec::with_capacity(count);
    let (mut pos, mut key, mut child) = (0, null_mut(), null_mut());
    while unsafe { (api.dict_next)(value, &mut pos, &mut key, &mut child) } != 0 {
        if !matches!(api.kind(key), Some(Kind::Str)) {
            return None;
        }
        result.push((snapshot_string(api, key)?, key, child));
    }
    // Lexical comparison of valid UTF-8 gives Python's code point order.
    result.sort_unstable_by(|left, right| left.0.cmp(right.0));
    Some(result)
}

fn snapshot_row(
    api: &PythonApi,
    old: Option<&SnapshotField>,
    key: Option<(&[u8], Object)>,
    value: Object,
    rows: &mut SnapshotRows,
    out: &mut SnapshotJson,
) -> Option<()> {
    let identity = (key.map_or(0, |(_, key)| key as usize), value as usize);
    let bytes = if let Some(prior) = old.and_then(|previous| previous.rows.get(&identity)) {
        prior.clone()
    } else {
        let mut row = SnapshotJson::new(out.limit - out.bytes.len());
        if let Some((name, _)) = key {
            row.string(name)?;
            row.append(b":")?;
        }
        row.value(api, value, 0)?;
        Arc::from(row.bytes)
    };
    out.append(&bytes)?;
    rows.insert(identity, bytes);
    Some(())
}

fn snapshot_append_ledger(
    api: &PythonApi,
    value: Object,
    prior: Object,
    old: &SnapshotField,
    limit: usize,
) -> Option<SnapshotField> {
    let last_key = old.last_key.as_ref()?;
    if !matches!(api.kind(prior), Some(Kind::Dict)) {
        return None;
    }
    let count = unsafe { (api.dict_size)(value) };
    let previous_count = unsafe { (api.dict_size)(prior) };
    if count < previous_count || count as usize > limit / 4 {
        return None;
    }

    // Prove every previous key and value retains its place by walking
    // insertion order. PyDict_Next positions themselves are opaque.
    let (mut before_pos, mut after_pos) = (0, 0);
    let (mut before_key, mut before_value) = (null_mut(), null_mut());
    let (mut after_key, mut after_value) = (null_mut(), null_mut());
    while unsafe { (api.dict_next)(prior, &mut before_pos, &mut before_key, &mut before_value) }
        != 0
    {
        if unsafe { (api.dict_next)(value, &mut after_pos, &mut after_key, &mut after_value) } == 0
            || after_key != before_key
            || after_value != before_value
        {
            return None;
        }
    }
    if count == previous_count {
        if old.bytes.len() > limit {
            return None;
        }
        return Some(SnapshotField {
            bytes: old.bytes.clone(),
            rows: old.rows.clone(),
            last_key: old.last_key.clone(),
        });
    }

    let mut additions = Vec::with_capacity((count - previous_count) as usize);
    while unsafe { (api.dict_next)(value, &mut after_pos, &mut after_key, &mut after_value) } != 0 {
        if !matches!(api.kind(after_key), Some(Kind::Str)) {
            return None;
        }
        let name = snapshot_string(api, after_key)?;
        if name <= last_key.as_ref() {
            return None;
        }
        additions.push((name, after_value));
    }
    additions.sort_unstable_by(|left, right| left.0.cmp(right.0));

    let mut out = SnapshotJson::new(limit);
    out.append(&old.bytes[..old.bytes.len() - 1])?;
    for (name, child) in &additions {
        out.append(b",")?;
        out.string(name)?;
        out.append(b":")?;
        out.value(api, *child, 0)?;
    }
    out.append(b"}")?;
    Some(SnapshotField {
        bytes: Arc::new(out.bytes),
        // Previous row keys and values are all still present. The suffix
        // can be encoded on demand if a later update modifies it.
        rows: old.rows.clone(),
        last_key: Some(Arc::from(additions.last()?.0)),
    })
}

fn snapshot_leaf(
    api: &PythonApi,
    old: Option<&SnapshotField>,
    kind: SnapshotPath,
    value: Object,
    prior: Object,
    limit: usize,
) -> Option<SnapshotField> {
    let mut out = SnapshotJson::new(limit);
    let mut rows = SnapshotRows::default();
    let mut last_key = None;
    match (kind, api.kind(value)?) {
        (SnapshotPath::Ledger | SnapshotPath::Collection, Kind::Dict)
            if unsafe { (api.dict_size)(value) } >= 8 =>
        {
            if matches!(kind, SnapshotPath::Ledger) {
                if let Some(fast) =
                    old.and_then(|old| snapshot_append_ledger(api, value, prior, old, limit))
                {
                    return Some(fast);
                }
            }
            let entries = snapshot_entries(api, value, limit)?;
            if matches!(kind, SnapshotPath::Ledger) {
                last_key = entries.last().map(|entry| Arc::from(entry.0));
            }
            rows.reserve(entries.len());
            out.append(b"{")?;
            for (index, (name, key, child)) in entries.into_iter().enumerate() {
                if index > 0 {
                    out.append(b",")?;
                }
                snapshot_row(api, old, Some((name, key)), child, &mut rows, &mut out)?;
            }
            out.append(b"}")?;
        }
        (SnapshotPath::Collection, Kind::List) if unsafe { (api.list_size)(value) } >= 16 => {
            let count = unsafe { (api.list_size)(value) };
            if count as usize > limit {
                return None;
            }
            rows.reserve(count as usize);
            out.append(b"[")?;
            for index in 0..count {
                if index > 0 {
                    out.append(b",")?;
                }
                let child = unsafe { (api.list_get)(value, index) };
                snapshot_row(api, old, None, child, &mut rows, &mut out)?;
            }
            out.append(b"]")?;
        }
        _ => out.value(api, value, 0)?,
    }
    Some(SnapshotField {
        bytes: Arc::new(out.bytes),
        rows: Arc::new(rows),
        last_key,
    })
}

fn snapshot_object(
    api: &PythonApi,
    value: Object,
    prior: Object,
    path: SnapshotPath,
    previous: &SnapshotFieldCache,
    next: &mut SnapshotFieldCache,
    out: &mut SnapshotJson,
) -> Option<()> {
    if !matches!(api.kind(value), Some(Kind::Dict)) {
        return out.value(api, value, 0);
    }
    let prior_is_dict = matches!(api.kind(prior), Some(Kind::Dict));
    out.append(b"{")?;
    for (index, (name, key, child)) in snapshot_entries(api, value, out.limit)?
        .into_iter()
        .enumerate()
    {
        if index > 0 {
            out.append(b",")?;
        }
        out.string(name)?;
        out.append(b":")?;
        let child_path = path.child(name);
        let old_child = if prior_is_dict {
            unsafe { (api.dict_get)(prior, key) }
        } else {
            null_mut()
        };
        if child_path.expanded() {
            snapshot_object(api, child, old_child, child_path, previous, next, out)?;
        } else {
            use std::collections::hash_map::Entry;
            let identity = child as usize;
            let field = match next.entry(identity) {
                Entry::Occupied(entry) => entry.into_mut(),
                Entry::Vacant(entry) => entry.insert(if let Some(field) = previous.get(&identity) {
                    field.clone()
                } else {
                    let old = previous.get(&(old_child as usize)).map(Arc::as_ref);
                    Arc::new(snapshot_leaf(
                        api,
                        old,
                        child_path,
                        child,
                        old_child,
                        out.limit - out.bytes.len(),
                    )?)
                }),
            };
            out.append(&field.bytes)?;
        }
    }
    out.append(b"}")
}

/// Allocate an empty cache of canonical snapshot fields.
#[no_mangle]
pub extern "C" fn bedwars_l2_new_snapshot_encoder() -> *mut SnapshotEncoder {
    Box::into_raw(Box::<SnapshotEncoder>::default())
}

/// Free a cache previously allocated by bedwars_l2_new_snapshot_encoder.
///
/// # Safety
/// The pointer is live and is never used or dropped after this call.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_drop_snapshot_encoder(value: *mut SnapshotEncoder) {
    drop(unsafe { Box::from_raw(value) });
}

/// Render canonical snapshot JSON, reusing parts of engine-owned immutable containers.
///
/// # Safety
/// The GIL is held, all pointers are valid and output is a one-element list.
/// The caller keeps prior snapshots alive, and prior matches the last successful
/// call on this encoder. The supplied snapshot trees cannot be mutated later.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_encode_snapshot(
    api: *const PythonApi,
    encoder: *mut SnapshotEncoder,
    value: Object,
    prior: Object,
    limit: usize,
    output: Object,
) -> i32 {
    let (api, encoder) = unsafe { (&*api, &mut *encoder) };
    // Python interruptions can occur after this call succeeds but before
    // the wrapper retains the new raw root. In that case the previous
    // raw root no longer identifies these proofs.
    let empty = SnapshotFieldCache::default();
    let (prior, fields) = if prior as usize == encoder.source {
        (prior, &encoder.fields)
    } else {
        (null_mut(), &empty)
    };
    let mut next = SnapshotFieldCache::with_capacity_and_hasher(fields.len(), Default::default());
    let mut json = SnapshotJson {
        bytes: Vec::with_capacity(encoder.size.min(limit)),
        limit,
    };
    if snapshot_object(
        api,
        value,
        prior,
        SnapshotPath::Root,
        fields,
        &mut next,
        &mut json,
    )
    .is_none()
    {
        return 0;
    }
    let Some(bytes) = Owned::new(api, unsafe {
        (api.bytes_new)(json.bytes.as_ptr(), json.bytes.len() as isize)
    }) else {
        return 0;
    };
    if unsafe { (api.list_set)(output, 0, bytes.into_ptr()) } != 0 {
        return 0;
    }
    encoder.fields = next;
    encoder.source = value as usize;
    encoder.size = json.bytes.len();
    1
}

/// Render the canonical byte strings of one immutable projection batch.
///
/// # Safety
/// The GIL is held, pointers are valid, output has one list slot per player,
/// and the caller retains the last successful raw projection batch.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_encode_projections(
    api: *const PythonApi,
    encoder: *mut SnapshotEncoder,
    projections: Object,
    prior: Object,
    limit: usize,
    output: Object,
) -> i32 {
    let (api, encoder) = unsafe { (&*api, &mut *encoder) };
    if !matches!(api.kind(projections), Some(Kind::Dict)) {
        return 0;
    }
    let count = unsafe { (api.dict_size)(projections) };
    if count > 64 || count != unsafe { (api.list_size)(output) } {
        return 0;
    }
    let empty = SnapshotFieldCache::default();
    let (prior, fields) =
        if prior as usize == encoder.source && matches!(api.kind(prior), Some(Kind::Dict)) {
            (prior, &encoder.fields)
        } else {
            (null_mut(), &empty)
        };
    let mut next = SnapshotFieldCache::with_capacity_and_hasher(fields.len(), Default::default());
    let mut pos = 0;
    let (mut key, mut projection) = (null_mut(), null_mut());
    let mut index = 0;
    let mut json = SnapshotJson::new(limit);
    while unsafe { (api.dict_next)(projections, &mut pos, &mut key, &mut projection) } != 0 {
        if !matches!(api.kind(key), Some(Kind::Str)) {
            return 0;
        }
        let old = if prior.is_null() {
            null_mut()
        } else {
            unsafe { (api.dict_get)(prior, key) }
        };
        json.bytes.clear();
        if snapshot_object(
            api, projection, old, SnapshotPath::Projection, fields, &mut next, &mut json,
        )
        .is_none()
        {
            return 0;
        }
        let Some(bytes) = Owned::new(api, unsafe {
            (api.bytes_new)(json.bytes.as_ptr(), json.bytes.len() as isize)
        }) else {
            return 0;
        };
        if unsafe { (api.list_set)(output, index, bytes.into_ptr()) } != 0 {
            return 0;
        }
        index += 1;
    }
    encoder.fields = next;
    encoder.source = projections as usize;
    1
}

fn request_size_difference(
    api: &PythonApi,
    value: Object,
    prior: Object,
    depth: usize,
    limit: usize,
) -> Option<isize> {
    if value == prior {
        return Some(0);
    }
    let measure = |item: Object| {
        if item.is_null() {
            Some(0)
        } else {
            isize::try_from(json_utf8_size::<true>(api, item, depth, limit)?).ok()
        }
    };
    if depth >= MAX_DEPTH
        || !matches!(api.kind(value), Some(Kind::Dict))
        || !matches!(api.kind(prior), Some(Kind::Dict))
    {
        return measure(value)?.checked_sub(measure(prior)?);
    }
    let len = unsafe { (api.dict_size)(value) };
    let old_len = unsafe { (api.dict_size)(prior) };
    // Every JSON object entry needs at least a quoted key and a separator.
    if len as usize > limit / 3 {
        return None;
    }
    let punctuation = |count: isize| count.checked_add(count.saturating_sub(1).max(0));
    let mut delta = punctuation(len)?.checked_sub(punctuation(old_len)?)?;
    let mut matched = 0;
    let (mut pos, mut key, mut child) = (0, null_mut(), null_mut());
    while unsafe { (api.dict_next)(value, &mut pos, &mut key, &mut child) } != 0 {
        if !matches!(api.kind(key), Some(Kind::Str)) {
            return None;
        }
        let old = unsafe { (api.dict_get)(prior, key) };
        if old.is_null() {
            delta = delta.checked_add(isize::try_from(json_string_size(api, key)?).ok()?)?;
        } else {
            matched += 1;
        }
        delta = delta.checked_add(request_size_difference(api, child, old, depth + 1, limit)?)?;
        // If so much changed data was visited, the ordinary streamed
        // check is the bounded fallback, including later key removals.
        if delta > 0 && delta as usize > limit {
            return None;
        }
    }
    if matched != old_len {
        pos = 0;
        while unsafe { (api.dict_next)(prior, &mut pos, &mut key, &mut child) } != 0 {
            if unsafe { (api.dict_get)(value, key) }.is_null() {
                delta = delta.checked_sub(isize::try_from(json_string_size(api, key)?).ok()?)?;
                let old = json_utf8_size::<true>(api, child, depth + 1, limit)?;
                delta = delta.checked_sub(isize::try_from(old).ok()?)?;
            }
        }
    }
    Some(delta)
}

/// Measure plain request history by subtracting the prior encoding's replaced
/// fields. An unsupported graph or an over-budget result returns -1.
///
/// # Safety
/// The GIL is held and the pointers are live. Prior is validated, immutable
/// engine JSON with the exact canonical UTF-8 size supplied by the caller.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_request_history_size(
    api: *const PythonApi,
    value: Object,
    prior: Object,
    old_size: isize,
    limit: usize,
) -> isize {
    let api = unsafe { &*api };
    request_size_difference(api, value, prior, 0, limit.max(old_size.max(0) as usize))
        .and_then(|delta| old_size.checked_add(delta))
        .filter(|size| *size >= 0 && (*size as usize) <= limit)
        .unwrap_or(-1)
}

#[repr(C)]
pub struct RouteMemoEntry {
    // The corresponding Python anchor list owns this cell reference.
    cell: Object,
    code: u32,
}

fn cached_walkable(
    api: &PythonApi,
    keys: &CellKeys,
    cells: Object,
    anchors: Object,
    memo: &mut [RouteMemoEntry],
) -> Option<RouteGrid> {
    let count = cell_list_length(api, cells)?;
    let mut walkable = [0; ROUTE_GRID_LEN];
    let shift = usize::BITS - memo.len().trailing_zeros();
    let multiplier = (0x9E37_79B9_7F4A_7C15_u64 >> (64 - usize::BITS)) as usize;
    for index in 0..count {
        let cell = unsafe { (api.list_get)(cells, index) };
        let slot = ((cell as usize) >> 4).wrapping_mul(multiplier) >> shift;
        let entry = &mut memo[slot];
        let code = if cell == entry.cell && !cell.is_null() {
            entry.code
        } else {
            let (point, [ground, wall, bed]) = read_cell(api, keys, cell)?;
            let code = ((cell_index(point)? as u32) << 1)
                | u32::from(ground != api.none && wall == api.none && bed == api.none);
            // Keep the cell alive for as long as its address is cached.
            let anchored = Owned::retain(api, cell)?.into_ptr();
            entry.cell = null_mut();
            if unsafe { (api.list_set)(anchors, slot as isize, anchored) } != 0 {
                return None;
            }
            entry.cell = cell;
            entry.code = code;
            code
        };
        let index = (code >> 1) as usize;
        let byte = &mut walkable[index / 8];
        let mask = 1 << (index % 8);
        if code & 1 != 0 {
            *byte |= mask;
        } else {
            *byte &= !mask;
        }
    }
    Some(walkable)
}

/// Build a walkable grid using the Runner's immutable cell projection rows.
///
/// # Safety
/// The GIL is held and all pointers are valid. Each non-null memo cell is
/// owned by the corresponding slot in the private Python anchor list. The
/// cell rows and cache remain private and unchanged between calls.
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_prepare_cached_routes(
    api: *const PythonApi,
    keys: *const CellKeys,
    cells: Object,
    anchors: Object,
    memo: *mut RouteMemoEntry,
    count: usize,
    output: *mut RouteGrid,
) -> i32 {
    if !count.is_power_of_two() || !(2..=32_768).contains(&count) {
        return 0;
    }
    let (api, keys) = unsafe { (&*api, &*keys) };
    let entries = unsafe { std::slice::from_raw_parts_mut(memo, count) };
    let Some(grid) = cached_walkable(api, keys, cells, anchors, entries) else {
        return 0;
    };
    unsafe { output.write(grid) };
    1
}

fn same_initial_bindings(api: &PythonApi, current: Object, expected: Object) -> bool {
    let (mut index, mut key, mut value) = (0, null_mut(), null_mut());
    while unsafe { (api.dict_next)(expected, &mut index, &mut key, &mut value) } != 0 {
        if unsafe { (api.dict_get)(current, key) } != value {
            return false;
        }
    }
    true
}

/// Check current stock class and helper identities and the detached session.
///
/// # Safety
/// The GIL is held; owners, namespaces, module, helpers and session defaults
/// are exact private Python containers. Class owners are live Python types,
/// and type_dict is CPython's PyType_GetDict (returning a new reference).
#[no_mangle]
pub unsafe extern "C" fn bedwars_l2_check_stock_namespace(
    api: *const PythonApi,
    type_dict: unsafe extern "C" fn(Object) -> Object,
    owners: Object,
    expected: Object,
    module: Object,
    helpers: Object,
    session: Object,
    defaults: Object,
) -> i32 {
    let api = unsafe { &*api };
    for index in 0..3 {
        let owner = unsafe { (api.list_get)(owners, index) };
        let baseline = unsafe { (api.list_get)(expected, index) };
        let Some(current) = Owned::new(api, unsafe { type_dict(owner) }) else {
            return 0;
        };
        if unsafe { (api.dict_size)(current.as_ptr()) } != unsafe { (api.dict_size)(baseline) }
            || !same_initial_bindings(api, current.as_ptr(), baseline)
        {
            return 0;
        }
    }
    if !same_initial_bindings(api, module, helpers)
        || !matches!(api.kind(session), Some(Kind::Dict))
        || unsafe { (api.dict_size)(session) } != unsafe { (api.dict_size)(defaults) }
        || !plain_state_json(api, session, null_mut(), 0)
    {
        return 0;
    }
    let (mut index, mut key, mut value) = (0, null_mut(), null_mut());
    while unsafe { (api.dict_next)(defaults, &mut index, &mut key, &mut value) } != 0 {
        if unsafe { (api.dict_get)(session, key) }.is_null() {
            return 0;
        }
    }
    1
}
