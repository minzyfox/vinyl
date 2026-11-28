// The Rust version of probes/result_hot_loop.vx, for F13 in docs/FRICTION.md: the same 20
// million byte reads through a recursive method that returns the value, Result<u64, i32>,
// Result<u64, BigError> (40 bytes, the shape of Vinyl's ParseError) or
// Result<u64, Box<BigError>>. Run it with
//
//   rustc -C opt-level=3 --edition 2021 probes/result_hot_loop.rs -o /tmp/result_hot_loop
//   /tmp/result_hot_loop
use std::hint::black_box;
use std::time::Instant;

#[allow(dead_code)]
struct BigError {
    kind: i32,
    offset: u64,
    column: Option<i32>,
    page: Option<i32>,
    reason: *const i8,
}

struct Cursor<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> Cursor<'a> {
    fn plain(&mut self, depth: u32) -> u64 {
        if self.pos >= self.data.len() {
            return 0;
        }
        let b = self.data[self.pos];
        self.pos += 1;
        if b == 250 && depth < 4 {
            return 1 + self.plain(depth + 1);
        }
        b as u64
    }

    fn small(&mut self, depth: u32) -> Result<u64, i32> {
        if self.pos >= self.data.len() {
            return Err(1);
        }
        let b = self.data[self.pos];
        self.pos += 1;
        if b == 250 && depth < 4 {
            return Ok(1 + self.small(depth + 1)?);
        }
        Ok(b as u64)
    }

    fn big(&mut self, depth: u32) -> Result<u64, BigError> {
        if self.pos >= self.data.len() {
            return Err(BigError { kind: 2, offset: self.pos as u64, column: None, page: None, reason: b"end\0".as_ptr() as *const i8 });
        }
        let b = self.data[self.pos];
        self.pos += 1;
        if b == 250 && depth < 4 {
            return Ok(1 + self.big(depth + 1)?);
        }
        Ok(b as u64)
    }

    fn boxed(&mut self, depth: u32) -> Result<u64, Box<BigError>> {
        if self.pos >= self.data.len() {
            return Err(Box::new(BigError { kind: 2, offset: self.pos as u64, column: None, page: None, reason: b"end\0".as_ptr() as *const i8 }));
        }
        let b = self.data[self.pos];
        self.pos += 1;
        if b == 250 && depth < 4 {
            return Ok(1 + self.boxed(depth + 1)?);
        }
        Ok(b as u64)
    }
}

fn main() {
    const N: usize = 20_000_000;
    let data: Vec<u8> = (0..N).map(|i| (i % 251) as u8).collect();
    let data = black_box(&data[..]);
    println!("size_of Result<u64, BigError> = {}", std::mem::size_of::<Result<u64, BigError>>());

    let mut c = Cursor { data, pos: 0 };
    let t = Instant::now();
    let mut s1 = 0u64;
    while c.pos < c.data.len() { s1 += c.plain(0); }
    let m1 = t.elapsed().as_millis();

    let mut c = Cursor { data, pos: 0 };
    let t = Instant::now();
    let r2: Result<u64, i32> = (|| { let mut s = 0u64; while c.pos < c.data.len() { s += c.small(0)?; } Ok(s) })();
    let m2 = t.elapsed().as_millis();

    let mut c = Cursor { data, pos: 0 };
    let t = Instant::now();
    let r3: Result<u64, BigError> = (|| { let mut s = 0u64; while c.pos < c.data.len() { s += c.big(0)?; } Ok(s) })();
    let m3 = t.elapsed().as_millis();

    let mut c = Cursor { data, pos: 0 };
    let t = Instant::now();
    let r4: Result<u64, Box<BigError>> = (|| { let mut s = 0u64; while c.pos < c.data.len() { s += c.boxed(0)?; } Ok(s) })();
    let m4 = t.elapsed().as_millis();

    let (s2, s3, s4) = (r2.ok().unwrap(), r3.ok().unwrap(), r4.ok().unwrap());
    println!("value                        {m1} ms");
    println!("Result<u64, i32>             {m2} ms");
    println!("Result<u64, BigError>        {m3} ms");
    println!("Result<u64, Box<BigError>>   {m4} ms");
    println!("{}", if s1 == s2 && s2 == s3 && s3 == s4 { "sums agree" } else { "SUMS DIFFER" });
}
