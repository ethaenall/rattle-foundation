// Calls the library in this folder. The first argument says what to do.
extern "C" {
    fn explode() -> u32;
    fn byte_at(data: *const u8, len: usize, index: usize) -> u8;
}

struct Noisy;
impl Drop for Noisy {
    fn drop(&mut self) {
        println!("a Rust destructor ran");
    }
}

fn main() {
    let _noisy = Noisy;
    let data = [1u8, 2, 3];
    println!("before");
    match std::env::args().nth(1).as_deref() {
        Some("panic") => println!("explode gave {}", unsafe { explode() }),
        Some("outside") => {
            let _ = unsafe { byte_at(data.as_ptr(), data.len(), 7) };
            println!("byte_at came back")
        },
        _ => println!("nothing to do"),
    }
    println!("after");
}
