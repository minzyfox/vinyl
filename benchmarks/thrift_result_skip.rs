// The Rust twin of benchmarks/thrift_result_skip.vx, for docs/FRICTION.md I1: the same skip of
// FileMetaData, with the same checks, written once with a sticky error and once with a `Result`
// from every read. The error is 40 bytes, the shape of Vinyl's ParseError. It reads the footer of
// the file it is given, checks that both ways agree on every cut of the first 4096 bytes and on
// the whole metadata, and prints the median of 20 runs of each, interleaved.
//
//   arch -arm64 rustc -C opt-level=3 --edition 2021 benchmarks/thrift_result_skip.rs -o /tmp/trs
//   arch -arm64 /tmp/trs /tmp/wide.parquet
use std::time::Instant;

const T_STOP: u8 = 0;
const T_TRUE: u8 = 1;
const T_FALSE: u8 = 2;
const T_I8: u8 = 3;
const T_I16: u8 = 4;
const T_I32: u8 = 5;
const T_I64: u8 = 6;
const T_DOUBLE: u8 = 7;
const T_BINARY: u8 = 8;
const T_LIST: u8 = 9;
const T_SET: u8 = 10;
const T_MAP: u8 = 11;
const T_STRUCT: u8 = 12;
const MAX_DEPTH: u32 = 64;
const MAX_SIZE: u64 = 0x7FFF_FFFF;

// The shape of Vinyl's ParseError: a kind, an offset, two optional i32s and a reason, 40 bytes.
#[derive(Clone, Copy, Debug, PartialEq)]
#[allow(dead_code)]
struct ParseError {
    kind: u32,
    offset: u64,
    column: Option<i32>,
    page: Option<i32>,
    // A thin pointer to a static message, as Vinyl's `*const i8`.
    reason: *const u8,
}

const MALFORMED: u32 = 5;
const BAD_LENGTH: u32 = 4;
const TRUNCATED: u32 = 2;

fn err(kind: u32, offset: u64, reason: &'static str) -> ParseError {
    ParseError { kind, offset, column: None, page: None, reason: reason.as_ptr() }
}

fn is_value_kind(k: u8) -> bool {
    (T_TRUE..=T_STRUCT).contains(&k)
}

// The bytes and the reads they allow, with the outcome as a code, as Vinyl's `_status` reads.
#[derive(Clone, Copy)]
struct Bytes<'a> {
    data: &'a [u8],
    pos: usize,
    base: u64,
}

impl<'a> Bytes<'a> {
    fn offset(&self) -> u64 {
        self.base + self.pos as u64
    }
    fn remaining(&self) -> u64 {
        (self.data.len() - self.pos) as u64
    }
    #[inline]
    fn u8(&mut self) -> Option<u8> {
        let b = *self.data.get(self.pos)?;
        self.pos += 1;
        Some(b)
    }
    // An unsigned LEB128 of at most `max` bytes. Err: the error, the position unchanged.
    #[inline(never)]
    fn uleb(&mut self, max: usize) -> Result<u64, ParseError> {
        let at = self.offset();
        let mut v: u64 = 0;
        let mut i = 0;
        loop {
            if i == max {
                return Err(err(MALFORMED, at, "a varint is longer than its type allows"));
            }
            let Some(&b) = self.data.get(self.pos + i) else {
                return Err(err(TRUNCATED, at, "the input ends"));
            };
            if i == 9 && b > 1 {
                return Err(err(MALFORMED, at, "a varint does not fit in 64 bits"));
            }
            v |= ((b & 0x7F) as u64) << (7 * i);
            i += 1;
            if b < 128 {
                self.pos += i;
                return Ok(v);
            }
        }
    }
    fn skip(&mut self, n: u64) -> Option<()> {
        if n > self.remaining() {
            return None;
        }
        self.pos += n as usize;
        Some(())
    }
}

// --- The sticky way: reads return plain values, and the first error is kept. ---

struct Sticky<'a> {
    b: Bytes<'a>,
    last_id: i32,
    depth: u32,
    error: Option<ParseError>,
}

impl<'a> Sticky<'a> {
    fn fail(&mut self, e: ParseError) {
        if self.error.is_none() {
            self.error = Some(e);
        }
        self.b.pos = self.b.data.len();
    }
    fn byte(&mut self) -> u8 {
        match self.b.u8() {
            Some(v) => v,
            None => {
                let at = self.b.offset();
                self.fail(err(TRUNCATED, at, "the input ends"));
                0
            }
        }
    }
    fn uleb(&mut self, max: usize) -> u64 {
        match self.b.uleb(max) {
            Ok(v) => v,
            Err(e) => {
                self.fail(e);
                0
            }
        }
    }
    fn varint_u32(&mut self) -> u32 {
        let at = self.b.offset();
        let v = self.uleb(5);
        if v > 0xFFFF_FFFF {
            self.fail(err(MALFORMED, at, "a varint does not fit in 32 bits"));
            return 0;
        }
        v as u32
    }
    fn i16(&mut self) -> i16 {
        let at = self.b.offset();
        let v = self.uleb(3);
        if v > 0xFFFF {
            self.fail(err(MALFORMED, at, "an i16 varint does not fit in 16 bits"));
            return 0;
        }
        let z = v as i32;
        ((z >> 1) ^ -(z & 1)) as i16
    }
    fn enter(&mut self, at: u64) {
        if self.depth >= MAX_DEPTH {
            self.fail(err(MALFORMED, at, "the metadata nests deeper than 64 levels"));
            return;
        }
        self.depth += 1;
    }
    fn leave(&mut self) {
        if self.depth > 0 {
            self.depth -= 1;
        }
    }
    // The next field: (kind, id); a stop after an error.
    fn field(&mut self) -> (u8, i32) {
        let at = self.b.offset();
        let b = self.byte();
        if b == 0 {
            return (T_STOP, 0);
        }
        let kind = b & 0x0F;
        let delta = (b >> 4) as i32;
        if !is_value_kind(kind) {
            self.fail(err(MALFORMED, at, "a field has an unknown wire type"));
            return (T_STOP, 0);
        }
        let id = if delta == 0 { self.i16() as i32 } else { self.last_id + delta };
        if !(1..=32767).contains(&id) {
            self.fail(err(MALFORMED, at, "a field id is outside 1 to 32767"));
            return (T_STOP, 0);
        }
        self.last_id = id;
        (kind, id)
    }
    fn skip_value(&mut self, kind: u8) {
        match kind {
            T_TRUE | T_FALSE => {
                let at = self.b.offset();
                if self.byte() > 2 {
                    self.fail(err(MALFORMED, at, "a bool element is not 0, 1 or 2"));
                }
            }
            T_I8 => {
                self.byte();
            }
            T_I16 => {
                self.i16();
            }
            T_I32 => {
                self.varint_u32();
            }
            T_I64 => {
                self.uleb(10);
            }
            T_DOUBLE => {
                if self.b.skip(8).is_none() {
                    let at = self.b.offset();
                    self.fail(err(TRUNCATED, at, "the input ends"));
                }
            }
            T_BINARY => {
                let at = self.b.offset();
                let len = self.varint_u32() as u64;
                if len > self.b.remaining() {
                    self.fail(err(BAD_LENGTH, at, "a binary length exceeds the input"));
                } else {
                    self.b.skip(len);
                }
            }
            T_LIST | T_SET => {
                let at = self.b.offset();
                let b = self.byte();
                let elem = b & 0x0F;
                let short = (b >> 4) as u32;
                let size = if short == 15 { self.varint_u32() } else { short };
                if !is_value_kind(elem) {
                    self.fail(err(MALFORMED, at, "a list has an unknown element type"));
                } else if size as u64 > MAX_SIZE {
                    self.fail(err(BAD_LENGTH, at, "a list has more than 2^31 - 1 elements"));
                } else if size as u64 > self.b.remaining() {
                    self.fail(err(BAD_LENGTH, at, "a list has more elements than bytes left"));
                }
                if self.error.is_some() {
                    return;
                }
                self.enter(at);
                let mut i = 0;
                while i < size && self.error.is_none() {
                    self.skip_value(elem);
                    i += 1;
                }
                self.leave();
            }
            T_MAP => {
                let at = self.b.offset();
                let size = self.varint_u32();
                if size == 0 {
                    return;
                }
                let b = self.byte();
                let (key, value) = (b >> 4, b & 0x0F);
                if !is_value_kind(key) || !is_value_kind(value) {
                    self.fail(err(MALFORMED, at, "a map has an unknown key or value type"));
                } else if size as u64 > MAX_SIZE {
                    self.fail(err(BAD_LENGTH, at, "a map has more than 2^31 - 1 pairs"));
                } else if size as u64 * 2 > self.b.remaining() {
                    self.fail(err(BAD_LENGTH, at, "a map has more pairs than bytes left"));
                }
                if self.error.is_some() {
                    return;
                }
                self.enter(at);
                let mut i = 0;
                while i < size && self.error.is_none() {
                    self.skip_value(key);
                    self.skip_value(value);
                    i += 1;
                }
                self.leave();
            }
            T_STRUCT => {
                let at = self.b.offset();
                self.enter(at);
                let saved = self.last_id;
                self.last_id = 0;
                loop {
                    let (k, _id) = self.field();
                    if k == T_STOP {
                        break;
                    }
                    if k != T_TRUE && k != T_FALSE {
                        self.skip_value(k);
                    }
                }
                self.leave();
                self.last_id = saved;
            }
            _ => {
                let at = self.b.offset();
                self.fail(err(MALFORMED, at, "a value has an unknown wire type"));
            }
        }
    }
}

// --- The Result way: every read returns a Result, and `?` passes the first error up. ---

struct Checked<'a> {
    b: Bytes<'a>,
    last_id: i32,
    depth: u32,
}

impl<'a> Checked<'a> {
    fn byte(&mut self) -> Result<u8, ParseError> {
        let at = self.b.offset();
        self.b.u8().ok_or_else(|| err(TRUNCATED, at, "the input ends"))
    }
    fn varint_u32(&mut self) -> Result<u32, ParseError> {
        let at = self.b.offset();
        let v = self.b.uleb(5)?;
        if v > 0xFFFF_FFFF {
            return Err(err(MALFORMED, at, "a varint does not fit in 32 bits"));
        }
        Ok(v as u32)
    }
    fn i16(&mut self) -> Result<i16, ParseError> {
        let at = self.b.offset();
        let v = self.b.uleb(3)?;
        if v > 0xFFFF {
            return Err(err(MALFORMED, at, "an i16 varint does not fit in 16 bits"));
        }
        let z = v as i32;
        Ok(((z >> 1) ^ -(z & 1)) as i16)
    }
    fn enter(&mut self, at: u64) -> Result<(), ParseError> {
        if self.depth >= MAX_DEPTH {
            return Err(err(MALFORMED, at, "the metadata nests deeper than 64 levels"));
        }
        self.depth += 1;
        Ok(())
    }
    fn leave(&mut self) {
        if self.depth > 0 {
            self.depth -= 1;
        }
    }
    fn field(&mut self) -> Result<(u8, i32), ParseError> {
        let at = self.b.offset();
        let b = self.byte()?;
        if b == 0 {
            return Ok((T_STOP, 0));
        }
        let kind = b & 0x0F;
        let delta = (b >> 4) as i32;
        if !is_value_kind(kind) {
            return Err(err(MALFORMED, at, "a field has an unknown wire type"));
        }
        let id = if delta == 0 { self.i16()? as i32 } else { self.last_id + delta };
        if !(1..=32767).contains(&id) {
            return Err(err(MALFORMED, at, "a field id is outside 1 to 32767"));
        }
        self.last_id = id;
        Ok((kind, id))
    }
    fn skip_value(&mut self, kind: u8) -> Result<(), ParseError> {
        match kind {
            T_TRUE | T_FALSE => {
                let at = self.b.offset();
                if self.byte()? > 2 {
                    return Err(err(MALFORMED, at, "a bool element is not 0, 1 or 2"));
                }
            }
            T_I8 => {
                self.byte()?;
            }
            T_I16 => {
                self.i16()?;
            }
            T_I32 => {
                self.varint_u32()?;
            }
            T_I64 => {
                self.b.uleb(10)?;
            }
            T_DOUBLE => {
                let at = self.b.offset();
                self.b.skip(8).ok_or_else(|| err(TRUNCATED, at, "the input ends"))?;
            }
            T_BINARY => {
                let at = self.b.offset();
                let len = self.varint_u32()? as u64;
                if len > self.b.remaining() {
                    return Err(err(BAD_LENGTH, at, "a binary length exceeds the input"));
                }
                self.b.skip(len);
            }
            T_LIST | T_SET => {
                let at = self.b.offset();
                let b = self.byte()?;
                let elem = b & 0x0F;
                let short = (b >> 4) as u32;
                let size = if short == 15 { self.varint_u32()? } else { short };
                if !is_value_kind(elem) {
                    return Err(err(MALFORMED, at, "a list has an unknown element type"));
                }
                if size as u64 > MAX_SIZE {
                    return Err(err(BAD_LENGTH, at, "a list has more than 2^31 - 1 elements"));
                }
                if size as u64 > self.b.remaining() {
                    return Err(err(BAD_LENGTH, at, "a list has more elements than bytes left"));
                }
                self.enter(at)?;
                for _ in 0..size {
                    self.skip_value(elem)?;
                }
                self.leave();
            }
            T_MAP => {
                let at = self.b.offset();
                let size = self.varint_u32()?;
                if size == 0 {
                    return Ok(());
                }
                let b = self.byte()?;
                let (key, value) = (b >> 4, b & 0x0F);
                if !is_value_kind(key) || !is_value_kind(value) {
                    return Err(err(MALFORMED, at, "a map has an unknown key or value type"));
                }
                if size as u64 > MAX_SIZE {
                    return Err(err(BAD_LENGTH, at, "a map has more than 2^31 - 1 pairs"));
                }
                if size as u64 * 2 > self.b.remaining() {
                    return Err(err(BAD_LENGTH, at, "a map has more pairs than bytes left"));
                }
                self.enter(at)?;
                for _ in 0..size {
                    self.skip_value(key)?;
                    self.skip_value(value)?;
                }
                self.leave();
            }
            T_STRUCT => {
                let at = self.b.offset();
                self.enter(at)?;
                let saved = self.last_id;
                self.last_id = 0;
                loop {
                    let (k, _id) = self.field()?;
                    if k == T_STOP {
                        break;
                    }
                    if k != T_TRUE && k != T_FALSE {
                        self.skip_value(k)?;
                    }
                }
                self.leave();
                self.last_id = saved;
            }
            _ => {
                return Err(err(MALFORMED, self.b.offset(), "a value has an unknown wire type"));
            }
        }
        Ok(())
    }
}

fn sticky(data: &[u8], base: u64) -> (Result<(), ParseError>, u64) {
    let mut r = Sticky { b: Bytes { data, pos: 0, base }, last_id: 0, depth: 0, error: None };
    r.skip_value(T_STRUCT);
    let left = r.b.remaining();
    (match r.error { Some(e) => Err(e), None => Ok(()) }, left)
}

fn checked(data: &[u8], base: u64) -> (Result<(), ParseError>, u64) {
    let mut r = Checked { b: Bytes { data, pos: 0, base }, last_id: 0, depth: 0 };
    let out = r.skip_value(T_STRUCT);
    (out, r.b.remaining())
}

fn median(mut v: Vec<u128>) -> u128 {
    v.sort();
    v[v.len() / 2]
}

fn main() {
    let path = std::env::args().nth(1).expect("give the path of a Parquet file");
    let file = std::fs::read(&path).expect("read the file");
    let n = file.len();
    assert!(n >= 12 && &file[n - 4..] == b"PAR1", "not a Parquet file");
    let len = u32::from_le_bytes(file[n - 8..n - 4].try_into().unwrap()) as usize;
    let start = n - 8 - len;
    let meta = &file[start..n - 8];
    let base = start as u64;
    println!("size_of ParseError = {}", std::mem::size_of::<ParseError>());

    // Both ways agree on every cut of the first 4096 bytes and on the whole metadata.
    for cut in (0..4096.min(meta.len())).chain(std::iter::once(meta.len())) {
        let a = sticky(&meta[..cut], base).0;
        let b = checked(&meta[..cut], base).0;
        let same = match (a, b) {
            (Ok(()), Ok(())) => true,
            (Err(x), Err(y)) => x.kind == y.kind && x.offset == y.offset,
            _ => false,
        };
        assert!(same, "the two ways disagree at cut {cut}");
    }
    let (a, left_a) = sticky(meta, base);
    let (b, left_b) = checked(meta, base);
    assert!(a.is_ok() && b.is_ok() && left_a == 0 && left_b == 0, "a skip of the whole metadata fails");

    let mut ts = Vec::new();
    let mut tc = Vec::new();
    for _ in 0..20 {
        let t = Instant::now();
        let r = sticky(std::hint::black_box(meta), base);
        ts.push(t.elapsed().as_micros());
        let _ = std::hint::black_box(r);
        let t = Instant::now();
        let r = checked(std::hint::black_box(meta), base);
        tc.push(t.elapsed().as_micros());
        let _ = std::hint::black_box(r);
    }
    let (s, c) = (median(ts), median(tc));
    println!("footer {} bytes, medians of 20", meta.len());
    println!("sticky   {} us ({} MB/s)", s, meta.len() as u128 / s.max(1));
    println!("result   {} us ({} MB/s)", c, meta.len() as u128 / c.max(1));
}
